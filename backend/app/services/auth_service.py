"""Registration, login, sessions (refresh tokens) and password flows."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import (
    TokenError,
    create_access_token,
    create_email_verification_token,
    email_from_verification_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    now_utc,
    verify_password,
)
from app.models import (
    AccountStatus,
    AuditOutcome,
    OtpPurpose,
    RefreshToken,
    Role,
    User,
    VerificationStatus,
)
from app.models.enums import STAFF_ROLES
from app.schemas.auth import LoginIn, RegisterIn
from app.schemas.common import role_from_display
from app.services import audit_service, email_service, otp_service, user_service

log = structlog.get_logger(__name__)

INVALID_CREDENTIALS = "The email or password is incorrect."
REJECTED_MESSAGE = "Your application was rejected. Please contact Tradexa support."
NOT_VERIFIED_MESSAGE = (
    "Please verify your email address first. We've sent a new verification code to your email."
)


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None
    user_agent: str | None


@dataclass(frozen=True)
class Session:
    """A login result that carries tokens. `refresh_token` goes in the cookie only."""

    user: User
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    persistent: bool


@dataclass(frozen=True)
class OtpRequired:
    email: str


LoginResult = Session | OtpRequired


# ---- sessions ------------------------------------------------------------


async def start_session(
    db: AsyncSession,
    user: User,
    *,
    remember_me: bool,
    client: ClientInfo,
    family_id: uuid.UUID | None = None,
) -> Session:
    settings = get_settings()
    now = now_utc()
    days = settings.REFRESH_TOKEN_DAYS if remember_me else settings.REFRESH_TOKEN_SHORT_DAYS
    raw = new_refresh_token()
    expires_at = now + timedelta(days=days)
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(raw),
            family_id=family_id or uuid.uuid4(),
            persistent=remember_me,
            expires_at=expires_at,
            created_at=now,
            user_agent=(client.user_agent or "")[:512] or None,
            ip=audit_service._valid_ip(client.ip),
        )
    )
    access, expires_in = create_access_token(
        user.id, user.role.value, VerificationStatus(user.verification_status).value
    )
    return Session(
        user=user,
        access_token=access,
        expires_in=expires_in,
        refresh_token=raw,
        refresh_expires_at=expires_at,
        persistent=remember_me,
    )


async def revoke_all_sessions(
    db: AsyncSession, user_id: uuid.UUID, *, except_hash: str | None = None
) -> None:
    stmt = (
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now_utc())
    )
    if except_hash:
        stmt = stmt.where(RefreshToken.token_hash != except_hash)
    await db.execute(stmt)


def _refresh_invalid(*, persist: bool = False) -> AppError:
    return AppError(
        401,
        "INVALID_REFRESH_TOKEN",
        "Your session has expired. Please log in again.",
        persist=persist,
    )


async def refresh(db: AsyncSession, raw: str | None, client: ClientInfo) -> Session:
    """Rotate a refresh token. Presenting an already-rotated token revokes its family."""
    if not raw:
        raise _refresh_invalid()
    token = await db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(raw))
        .with_for_update()
    )
    if token is None:
        raise _refresh_invalid()

    now = now_utc()
    if token.revoked_at is not None:
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        audit_service.record(
            db,
            "auth.refresh_token_reuse",
            target_user_id=token.user_id,
            ip=client.ip,
            details={"family_id": str(token.family_id)},
        )
        log.warning("refresh_token_reuse_detected", user_id=str(token.user_id))
        raise _refresh_invalid(persist=True)
    if token.expires_at <= now:
        raise _refresh_invalid()

    user = await db.get(User, token.user_id)
    if user is None or not user.is_active:
        raise _refresh_invalid()

    token.revoked_at = now
    return await start_session(
        db, user, remember_me=token.persistent, client=client, family_id=token.family_id
    )


async def logout(db: AsyncSession, raw: str | None, client: ClientInfo) -> None:
    if not raw:
        return
    token = await db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw))
    )
    if token is None or token.revoked_at is not None:
        return
    token.revoked_at = now_utc()
    audit_service.record(
        db, "auth.logout", actor_id=token.user_id, target_user_id=token.user_id, ip=client.ip
    )


async def logout_all(db: AsyncSession, user: User, client: ClientInfo) -> None:
    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db, "auth.logout_all", actor_id=user.id, target_user_id=user.id, ip=client.ip
    )


async def list_sessions(db: AsyncSession, user: User) -> list[RefreshToken]:
    """The newest unrevoked, unexpired token of each session family (one per device)."""
    rows = await db.scalars(
        select(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now_utc(),
        )
        .order_by(RefreshToken.created_at.desc())
    )
    seen: set[uuid.UUID] = set()
    sessions = []
    for token in rows:
        if token.family_id not in seen:
            seen.add(token.family_id)
            sessions.append(token)
    return sessions


async def first_login_times(db: AsyncSession, family_ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
    from sqlalchemy import func

    if not family_ids:
        return {}
    rows = await db.execute(
        select(RefreshToken.family_id, func.min(RefreshToken.created_at))
        .where(RefreshToken.family_id.in_(family_ids))
        .group_by(RefreshToken.family_id)
    )
    return {family: started for family, started in rows}


async def revoke_session(
    db: AsyncSession, user: User, family_id: uuid.UUID, client: ClientInfo
) -> None:
    """Sign out one device. Another user's family id behaves as if it did not exist."""
    result = await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user.id,
            RefreshToken.family_id == family_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=now_utc())
    )
    if not getattr(result, "rowcount", 0):
        raise AppError(404, "NOT_FOUND", "Session not found.")
    audit_service.record(
        db,
        "auth.session_revoked",
        actor_id=user.id,
        target_user_id=user.id,
        ip=client.ip,
        entity_type="session",
        entity_id=family_id,
    )


# ---- registration ----------------------------------------------------------


async def send_registration_otp(db: AsyncSession, email: str) -> None:
    """Send a code proving the requester controls `email` (subject to the cooldown).

    Sent even when an account exists: only the mailbox owner sees the code, and
    POST /register reports EMAIL_TAKEN anyway.
    """
    await otp_service.issue(db, email, OtpPurpose.EMAIL_VERIFY)


async def verify_registration_otp(db: AsyncSession, email: str, code: str) -> str:
    await otp_service.verify(db, email, OtpPurpose.EMAIL_VERIFY, code)
    return create_email_verification_token(email)


async def register(db: AsyncSession, data: RegisterIn, client: ClientInfo) -> Session:
    if await user_service.get_by_email(db, data.email) is not None:
        raise _email_taken()

    verified = False
    if data.email_verification_token:
        try:
            verified = email_from_verification_token(data.email_verification_token) == data.email
        except TokenError:
            verified = False

    now = now_utc()
    user = User(
        email=data.email,
        password_hash=hash_password(data.password),
        first_name=data.first_name,
        last_name=data.last_name,
        role=role_from_display(data.account_type),
        verification_status=(
            VerificationStatus.PENDING_VERIFICATION
            if verified
            else VerificationStatus.EMAIL_UNVERIFIED
        ),
        email_verified_at=now if verified else None,
        last_login_at=now,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        raise _email_taken() from None

    if not verified:
        await otp_service.issue(db, user.email, OtpPurpose.EMAIL_VERIFY, user_id=user.id)

    audit_service.record(
        db,
        "user.registered",
        actor_id=user.id,
        target_user_id=user.id,
        ip=client.ip,
        details={"role": user.role.value, "email_verified": verified},
    )
    return await start_session(db, user, remember_me=False, client=client)


def _email_taken() -> AppError:
    message = "An account with this email already exists. Log in instead."
    return AppError(409, "EMAIL_TAKEN", message, {"email": message})


# ---- login -------------------------------------------------------------------


async def _apply_status_rules(
    db: AsyncSession, user: User, *, remember_me: bool, client: ClientInfo, method: str
) -> LoginResult:
    """What happens after the credentials are known to be good."""
    status = VerificationStatus(user.verification_status)
    if user.role not in STAFF_ROLES:
        if status is VerificationStatus.REJECTED:
            raise AppError(403, "ACCOUNT_REJECTED", REJECTED_MESSAGE, persist=True)
        if status is VerificationStatus.EMAIL_UNVERIFIED:
            await otp_service.issue(db, user.email, OtpPurpose.EMAIL_VERIFY, user_id=user.id)
            raise AppError(403, "EMAIL_NOT_VERIFIED", NOT_VERIFIED_MESSAGE, persist=True)
        if status is VerificationStatus.APPROVED:
            await otp_service.issue(db, user.email, OtpPurpose.APPROVAL_LOGIN, user_id=user.id)
            audit_service.record(db, "auth.approval_otp_sent", target_user_id=user.id, ip=client.ip)
            return OtpRequired(email=user.email)

    user.last_login_at = now_utc()
    audit_service.record(
        db,
        "auth.login",
        actor_id=user.id,
        target_user_id=user.id,
        ip=client.ip,
        details={"method": method, "remember_me": remember_me},
    )
    return await start_session(db, user, remember_me=remember_me, client=client)


def _account_blocked(user: User) -> AppError:
    from app.core.deps import DEACTIVATED_MESSAGE, SUSPENDED_MESSAGE

    if user.account_status is AccountStatus.SUSPENDED:
        return AppError(403, "ACCOUNT_SUSPENDED", SUSPENDED_MESSAGE, persist=True)
    return AppError(403, "ACCOUNT_DEACTIVATED", DEACTIVATED_MESSAGE, persist=True)


def _record_login_failure(
    db: AsyncSession, user: User | None, client: ClientInfo, reason: str
) -> None:
    # No email in the row: an unknown address is recorded without revealing what was typed.
    audit_service.record(
        db,
        "auth.login_failed",
        target_user_id=user.id if user else None,
        ip=client.ip,
        outcome=AuditOutcome.FAILURE,
        entity_type="user" if user else None,
        entity_id=user.id if user else None,
        details={"reason": reason, "method": "password"},
    )


async def login(db: AsyncSession, data: LoginIn, client: ClientInfo) -> LoginResult:
    settings = get_settings()
    now = now_utc()
    user = await db.scalar(select(User).where(User.email == data.email).with_for_update())

    if user is not None and user.locked_until is not None and user.locked_until > now:
        minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise AppError(
            423,
            "ACCOUNT_LOCKED",
            f"Too many failed attempts. Try again in {minutes} "
            f"minute{'s' if minutes != 1 else ''}.",
        )

    password_ok = verify_password(data.password, user.password_hash if user else None)
    if user is not None and password_ok and not user.is_active:
        # Only after a correct password, so the message never reveals that an email exists.
        _record_login_failure(db, user, client, "account_" + user.account_status.value.lower())
        raise _account_blocked(user)
    if user is None or not password_ok or not user.is_active:
        _record_login_failure(db, user, client, "invalid_credentials")
        if user is not None and user.is_active:
            user.failed_login_count += 1
            if user.failed_login_count >= settings.LOGIN_MAX_FAILURES:
                user.failed_login_count = 0
                user.locked_until = now + timedelta(minutes=settings.LOGIN_LOCK_MINUTES)
                audit_service.record(
                    db, "auth.account_locked", target_user_id=user.id, ip=client.ip
                )
        raise AppError(401, "INVALID_CREDENTIALS", INVALID_CREDENTIALS, persist=True)

    user.failed_login_count = 0
    user.locked_until = None
    return await _apply_status_rules(
        db, user, remember_me=data.remember_me, client=client, method="password"
    )


async def verify_login_otp(
    db: AsyncSession, email: str, code: str, remember_me: bool, client: ClientInfo
) -> Session:
    """Second step for APPROVED accounts: a valid code makes the account VERIFIED."""
    user = await user_service.get_by_email(db, email)
    if (
        user is None
        or not user.is_active
        or user.verification_status is not VerificationStatus.APPROVED
    ):
        raise AppError(
            400, "OTP_INVALID", otp_service.INVALID_CODE, {"code": otp_service.INVALID_CODE}
        )
    await otp_service.verify(db, email, OtpPurpose.APPROVAL_LOGIN, code, user_id=user.id)

    user.verification_status = VerificationStatus.VERIFIED
    user.last_login_at = now_utc()
    audit_service.record(
        db,
        "user.verified",
        actor_id=user.id,
        target_user_id=user.id,
        ip=client.ip,
        details={"via": "approval_login_otp"},
    )
    return await start_session(db, user, remember_me=remember_me, client=client)


# ---- Google ------------------------------------------------------------------


async def google_login(
    db: AsyncSession, claims: dict[str, Any], *, remember_me: bool, client: ClientInfo
) -> LoginResult:
    """`claims` are from a Google ID token already verified by google_auth.verify()."""
    sub = str(claims["sub"])
    email = str(claims["email"]).lower()
    now = now_utc()

    user = await db.scalar(select(User).where(User.google_sub == sub))
    if user is None:
        user = await user_service.get_by_email(db, email)
        if user is not None:
            if user.google_sub and user.google_sub != sub:
                raise AppError(
                    409,
                    "GOOGLE_ACCOUNT_MISMATCH",
                    "This email is linked to a different Google account.",
                )
            user.google_sub = sub
            if user.email_verified_at is None:
                user.email_verified_at = now
            if user.verification_status is VerificationStatus.EMAIL_UNVERIFIED:
                user.verification_status = VerificationStatus.PENDING_VERIFICATION
            audit_service.record(db, "user.google_linked", target_user_id=user.id, ip=client.ip)

    if user is None:
        first, last = _google_names(claims, email)
        user = User(
            email=email,
            password_hash=None,
            first_name=first,
            last_name=last,
            role=Role.IMPORTER,
            verification_status=VerificationStatus.PENDING_VERIFICATION,
            email_verified_at=now,
            google_sub=sub,
        )
        db.add(user)
        try:
            await db.flush()
        except IntegrityError:
            raise _email_taken() from None
        audit_service.record(
            db,
            "user.registered",
            actor_id=user.id,
            target_user_id=user.id,
            ip=client.ip,
            details={"role": user.role.value, "method": "google"},
        )

    if not user.is_active:
        raise _account_blocked(user)
    return await _apply_status_rules(
        db, user, remember_me=remember_me, client=client, method="google"
    )


def _google_names(claims: dict[str, Any], email: str) -> tuple[str, str]:
    first = str(claims.get("given_name") or "").strip()
    last = str(claims.get("family_name") or "").strip()
    if not first:
        full = str(claims.get("name") or "").strip()
        first, _, last = full.partition(" ") if full else (email.split("@")[0], "", "")
    return first[:100] or "Tradexa", last[:100]


# ---- passwords -------------------------------------------------------------


FORGOT_MESSAGE = "We've sent a 6-digit reset code to your email. It expires in 10 minutes."
ACCOUNT_NOT_FOUND = "No account is registered with this email address."


async def forgot_password(db: AsyncSession, email: str, client: ClientInfo) -> None:
    # Only registered, active accounts can reset a password. Registration already reports
    # EMAIL_TAKEN, so a neutral answer here would not hide which emails exist; the
    # per-email and per-IP rate limits on this endpoint still slow down probing.
    user = await user_service.get_by_email(db, email)
    if user is None or not user.is_active:
        raise AppError(404, "ACCOUNT_NOT_FOUND", ACCOUNT_NOT_FOUND, {"email": ACCOUNT_NOT_FOUND})
    if await otp_service.issue(db, email, OtpPurpose.PASSWORD_RESET, user_id=user.id):
        audit_service.record(
            db, "auth.password_reset_requested", target_user_id=user.id, ip=client.ip
        )


async def reset_password(
    db: AsyncSession, email: str, code: str, new_password: str, client: ClientInfo
) -> None:
    user = await user_service.get_by_email(db, email)
    if user is None or not user.is_active:
        raise AppError(
            400, "OTP_INVALID", otp_service.INVALID_CODE, {"code": otp_service.INVALID_CODE}
        )
    await otp_service.verify(db, email, OtpPurpose.PASSWORD_RESET, code, user_id=user.id)

    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.failed_login_count = 0
    user.locked_until = None
    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db, "auth.password_reset", actor_id=user.id, target_user_id=user.id, ip=client.ip
    )
    _password_changed_mail(db, user)


async def change_password(
    db: AsyncSession,
    user: User,
    current_password: str,
    new_password: str,
    *,
    current_refresh: str | None,
    client: ClientInfo,
) -> None:
    if not verify_password(current_password, user.password_hash):
        message = "The current password is incorrect."
        raise AppError(400, "INVALID_CURRENT_PASSWORD", message, {"current_password": message})
    if verify_password(new_password, user.password_hash):
        message = "The new password must be different from your current password."
        raise AppError(400, "PASSWORD_REUSED", message, {"new_password": message})

    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    await revoke_all_sessions(
        db, user.id, except_hash=hash_refresh_token(current_refresh) if current_refresh else None
    )
    audit_service.record(
        db, "auth.password_changed", actor_id=user.id, target_user_id=user.id, ip=client.ip
    )
    _password_changed_mail(db, user)


def _password_changed_mail(db: AsyncSession, user: User) -> None:
    email_service.queue(
        db,
        user.email,
        "Your Tradexa password was changed",
        "password_reset.html",
        name=user.first_name,
    )
