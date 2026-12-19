"""Administrator account actions: suspend, reactivate, deactivate.

Each needs a reason, locks the account row, writes an audit row and revokes sessions where
access is removed. Administrators can't act on themselves or on other staff accounts, so the
last active administrator can never be locked out.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    AssignmentStatus,
    CnfAssignment,
    ImportRequest,
    Role,
    User,
)
from app.models.enums import STAFF_ROLES
from app.services import audit_service, notification_service
from app.services.auth_service import revoke_all_sessions


async def other_active_admins(db: AsyncSession, user_id: uuid.UUID) -> int:
    return (
        await db.scalar(
            select(func.count()).where(
                User.role == Role.ADMINISTRATOR,
                User.account_status == AccountStatus.ACTIVE,
                User.id != user_id,
            )
        )
        or 0
    )


async def _target(db: AsyncSession, admin: User, user_id: uuid.UUID) -> User:
    if user_id == admin.id:
        raise AppError(403, "FORBIDDEN", "You can't change your own account status here.")
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    if user.role in STAFF_ROLES:
        raise AppError(
            403, "FORBIDDEN", "Administrator and Developer accounts can't be changed here."
        )
    return user


async def active_agent_assignments(
    db: AsyncSession, agent_id: uuid.UUID
) -> list[tuple[CnfAssignment, str]]:
    rows = await db.execute(
        select(CnfAssignment, ImportRequest.reference)
        .join(ImportRequest, ImportRequest.id == CnfAssignment.import_request_id)
        .where(
            CnfAssignment.agent_id == agent_id,
            CnfAssignment.status.in_(
                [AssignmentStatus.AWAITING_ACCEPTANCE, AssignmentStatus.ACCEPTED]
            ),
        )
    )
    return [(a, ref) for a, ref in rows]


async def suspend(
    db: AsyncSession, admin: User, user_id: uuid.UUID, reason: str, ip: str | None
) -> User:
    user = await _target(db, admin, user_id)
    if user.account_status is AccountStatus.SUSPENDED:
        raise AppError(409, "ALREADY_SUSPENDED", "This account is already suspended.")
    if user.account_status is AccountStatus.DEACTIVATED:
        raise AppError(409, "ACCOUNT_DEACTIVATED", "This account is deactivated.")
    user.account_status = AccountStatus.SUSPENDED
    suspended_at = now_utc()
    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db,
        "admin.user_suspended",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="user",
        entity_id=user.id,
        details={"reason": reason},
    )
    if user.role is Role.CNF_AGENT:
        for assignment, reference in await active_agent_assignments(db, user.id):
            await notification_service.notify(
                db,
                [assignment.importer_id],
                "agent_suspended",
                f"{assignment.agent_company}'s account is suspended",
                f"Your C&F agent for {reference} can't work on it while their account is "
                "suspended. Contact Tradexa support if you need to change agents.",
                link={"page": "Clearance", "id": str(assignment.id)},
                entity_type="assignment",
                entity_id=assignment.id,
                event_key=f"suspended:{suspended_at.isoformat()}",
            )
    return user


async def reactivate(
    db: AsyncSession, admin: User, user_id: uuid.UUID, reason: str, ip: str | None
) -> User:
    user = await _target(db, admin, user_id)
    if user.account_status is AccountStatus.ACTIVE:
        raise AppError(409, "ALREADY_ACTIVE", "This account is already active.")
    previous = user.account_status
    user.account_status = AccountStatus.ACTIVE
    user.failed_login_count = 0
    user.locked_until = None
    audit_service.record(
        db,
        "admin.user_reactivated",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="user",
        entity_id=user.id,
        details={"reason": reason, "from": previous.value},
    )
    return user


async def deactivate(
    db: AsyncSession, admin: User, user_id: uuid.UUID, reason: str, ip: str | None
) -> User:
    user = await _target(db, admin, user_id)
    if user.account_status is AccountStatus.DEACTIVATED:
        raise AppError(409, "ACCOUNT_DEACTIVATED", "This account is already deactivated.")
    previous = user.account_status
    user.account_status = AccountStatus.DEACTIVATED
    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db,
        "admin.user_deactivated",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="user",
        entity_id=user.id,
        details={"reason": reason, "from": previous.value},
    )
    return user
