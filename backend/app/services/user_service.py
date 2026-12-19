"""Profile, email change, profile photo and account deactivation."""

import secrets

import structlog
from fastapi import UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import verify_password
from app.db import after_commit, on_rollback
from app.models import (
    AccountStatus,
    ApplicationStatus,
    BusinessApplication,
    OtpPurpose,
    User,
    VerificationStatus,
)
from app.schemas.common import role_from_display
from app.schemas.user import AdminListQuery, ProfileUpdateIn
from app.services import audit_service, otp_service
from app.services.storage import StorageError, StorageNotFound, get_storage

log = structlog.get_logger(__name__)

# Magic numbers: the server trusts file contents, not the client's Content-Type.
_PHOTO_TYPES: tuple[tuple[str, str], ...] = (
    ("jpg", "image/jpeg"),
    ("png", "image/png"),
    ("webp", "image/webp"),
)
PHOTO_MEDIA_TYPES = dict(_PHOTO_TYPES)
_CHUNK = 64 * 1024


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    return await db.scalar(select(User).where(User.email == email))


# ---- profile -----------------------------------------------------------------


def update_profile(db: AsyncSession, user: User, data: ProfileUpdateIn, ip: str | None) -> None:
    if data.role is not None:
        raise AppError(
            403,
            "ROLE_CHANGE_FORBIDDEN",
            "Your account type can't be changed from your profile.",
            {"role": "Your account type can't be changed from your profile."},
        )
    if data.email is not None and data.email.strip().lower() != user.email:
        message = "Use the change-email flow to update your email address."
        raise AppError(400, "EMAIL_CHANGE_REQUIRES_VERIFICATION", message, {"email": message})

    changed: list[str] = []
    fields = data.model_fields_set

    if data.name is not None:
        first, _, last = " ".join(data.name.split()).partition(" ")
        if not first:
            raise AppError(
                400, "VALIDATION_ERROR", "Enter your name.", {"name": "Enter your name."}
            )
        user.first_name, user.last_name = first[:100], last[:100]
        changed.append("name")
    if data.first_name is not None:
        user.first_name = data.first_name
        changed.append("first_name")
    if "last_name" in fields and data.last_name is not None:
        user.last_name = data.last_name.strip()
        changed.append("last_name")
    if "phone" in fields:
        user.phone = data.phone
        changed.append("phone")
    if "company" in fields:
        user.company_name = (data.company or "").strip() or None
        changed.append("company")

    if changed:
        audit_service.record(
            db,
            "user.profile_updated",
            actor_id=user.id,
            target_user_id=user.id,
            ip=ip,
            details={"fields": changed},
        )


# ---- email change ------------------------------------------------------------


async def start_email_change(
    db: AsyncSession, user: User, new_email: str, password: str | None, ip: str | None
) -> None:
    if user.password_hash and not verify_password(password or "", user.password_hash):
        message = "The password is incorrect."
        raise AppError(400, "INVALID_PASSWORD", message, {"password": message})
    if new_email == user.email:
        message = "This is already your email address."
        raise AppError(400, "EMAIL_UNCHANGED", message, {"new_email": message})
    if await get_by_email(db, new_email) is not None:
        message = "An account with this email already exists."
        raise AppError(409, "EMAIL_TAKEN", message, {"new_email": message})
    await otp_service.issue(db, new_email, OtpPurpose.EMAIL_CHANGE, user_id=user.id)
    audit_service.record(
        db, "user.email_change_requested", actor_id=user.id, target_user_id=user.id, ip=ip
    )


async def confirm_email_change(
    db: AsyncSession, user: User, new_email: str, code: str, ip: str | None
) -> None:
    await otp_service.verify(db, new_email, OtpPurpose.EMAIL_CHANGE, code, user_id=user.id)
    if await get_by_email(db, new_email) is not None:
        message = "An account with this email already exists."
        raise AppError(409, "EMAIL_TAKEN", message, {"new_email": message})
    old = user.email
    user.email = new_email
    user.google_sub = None  # a Google link was tied to the old address
    audit_service.record(
        db,
        "user.email_changed",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        details={"old_domain": old.split("@")[-1], "new_domain": new_email.split("@")[-1]},
    )


# ---- photo -------------------------------------------------------------------


def _detect_photo_type(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


PHOTO_PREFIX = "photos/"


async def read_photo(user: User) -> tuple[bytes, str] | None:
    """The photo's bytes and media type, or None. Older rows hold a bare file name."""
    if not user.photo_path:
        return None
    media_type = PHOTO_MEDIA_TYPES.get(user.photo_path.rsplit(".", 1)[-1])
    if media_type is None:
        return None
    try:
        data = await get_storage().get(user.photo_path)
    except (StorageNotFound, StorageError):
        return None
    return data, media_type


async def save_photo(db: AsyncSession, user: User, upload: UploadFile, ip: str | None) -> None:
    limit = get_settings().MAX_PHOTO_BYTES
    head = await upload.read(16)
    kind = _detect_photo_type(head)
    if kind is None:
        message = "Choose a JPG, PNG or WebP image."
        raise AppError(415, "UNSUPPORTED_PHOTO_TYPE", message, {"file": message})

    data = bytearray(head)
    while chunk := await upload.read(_CHUNK):
        data += chunk
        if len(data) > limit:
            message = "The profile photo must be smaller than 1 MB."
            raise AppError(413, "PHOTO_TOO_LARGE", message, {"file": message})

    storage = get_storage()
    key = f"{PHOTO_PREFIX}{secrets.token_hex(16)}.{kind}"
    await storage.put(key, bytes(data), PHOTO_MEDIA_TYPES[kind])

    old = user.photo_path
    user.photo_path = key
    audit_service.record(db, "user.photo_updated", actor_id=user.id, target_user_id=user.id, ip=ip)

    async def remove_new() -> None:
        await storage.delete(key)

    async def remove_old() -> None:
        if old:
            await storage.delete(old)

    on_rollback(db, remove_new)
    after_commit(db, remove_old)


# ---- deactivation ------------------------------------------------------------


async def deactivate(db: AsyncSession, user: User, password: str | None, ip: str | None) -> None:
    from app.services.auth_service import revoke_all_sessions

    if user.password_hash and not verify_password(password or "", user.password_hash):
        message = "The password is incorrect."
        raise AppError(400, "INVALID_PASSWORD", message, {"password": message})
    from app.models import Role
    from app.services.account_service import other_active_admins

    if user.role is Role.ADMINISTRATOR and not await other_active_admins(db, user.id):
        raise AppError(
            409,
            "LAST_ADMINISTRATOR",
            "You are the only active administrator. Make someone else an administrator first.",
        )
    user.account_status = AccountStatus.DEACTIVATED
    await revoke_all_sessions(db, user.id)
    audit_service.record(db, "user.deactivated", actor_id=user.id, target_user_id=user.id, ip=ip)


# ---- admin -------------------------------------------------------------------


AdminRow = tuple[User, ApplicationStatus | None, str | None]


async def list_users(db: AsyncSession, query: AdminListQuery) -> tuple[list[AdminRow], int]:
    """Users with their application status and reference, in one query (no N+1)."""
    stmt = select(User)
    if query.status:
        stmt = stmt.where(User.verification_status == VerificationStatus(query.status))
    if query.role:
        stmt = stmt.where(User.role == role_from_display(query.role))
    if query.q:
        pattern = f"%{query.q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')}%"
        stmt = stmt.where(
            or_(
                User.email.ilike(pattern),
                User.first_name.ilike(pattern),
                User.last_name.ilike(pattern),
                User.company_name.ilike(pattern),
            )
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.add_columns(BusinessApplication.status, BusinessApplication.reference)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .order_by(User.created_at.asc(), User.id)
        .offset((query.page - 1) * query.size)
        .limit(query.size)
    )
    return [(user, status, reference) for user, status, reference in rows], total
