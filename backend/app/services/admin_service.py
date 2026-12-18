"""Verification queue actions for administrators."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import User, VerificationStatus
from app.models.enums import STAFF_ROLES
from app.services import audit_service, email_service


async def _target(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    if user.role in STAFF_ROLES:
        raise AppError(409, "INVALID_STATUS", "Staff accounts are not reviewed.")
    return user


async def approve(db: AsyncSession, admin: User, user_id: uuid.UUID, ip: str | None) -> User:
    user = await _target(db, user_id)
    if user.verification_status is not VerificationStatus.PENDING_VERIFICATION:
        raise AppError(
            409, "INVALID_STATUS", "Only applications pending verification can be approved."
        )
    user.verification_status = VerificationStatus.APPROVED
    audit_service.record(
        db,
        "admin.user_approved",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        details={"from": "PENDING_VERIFICATION", "to": "APPROVED"},
    )
    email_service.queue(
        db,
        user.email,
        "Your Tradexa Business Account Has Been Verified!",
        "approved.html",
        name=user.first_name,
    )
    return user


async def reject(
    db: AsyncSession, admin: User, user_id: uuid.UUID, reason: str, ip: str | None
) -> User:
    user = await _target(db, user_id)
    previous = VerificationStatus(user.verification_status)
    if previous not in (VerificationStatus.PENDING_VERIFICATION, VerificationStatus.APPROVED):
        raise AppError(
            409, "INVALID_STATUS", "Only pending or approved applications can be rejected."
        )
    user.verification_status = VerificationStatus.REJECTED
    from app.services.auth_service import revoke_all_sessions

    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db,
        "admin.user_rejected",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        details={"from": previous.value, "to": "REJECTED", "reason": reason},
    )
    email_service.queue(
        db,
        user.email,
        "Update on your Tradexa business application",
        "rejected.html",
        name=user.first_name,
        reason=reason,
    )
    return user
