"""In-app notifications, created in the same transaction as the event they describe.

Duplicates are impossible: (recipient, kind, entity_id, event_key) is unique and inserts use
ON CONFLICT DO NOTHING. Emails follow each user's preferences and are sent after commit.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import AccountStatus, Notification, NotificationPreference, Role, User
from app.services import email_service


@dataclass(frozen=True)
class Kind:
    label: str
    audience: str  # "admin" or "user"
    email_default: bool
    # False when another email already covers the event (application decisions).
    configurable: bool = True


KINDS: dict[str, Kind] = {
    # administrators
    "application_submitted": Kind("Application submitted", "admin", True),
    "application_resubmitted": Kind("Application resubmitted", "admin", True),
    "complaint_opened": Kind("Complaint or dispute opened", "admin", True),
    "review_reported": Kind("Review reported", "admin", True),
    "payment_failed_repeatedly": Kind("Payment failed 3 times", "admin", True),
    "ai_service_failing": Kind("AI service failing", "admin", True),
    "trade_flag": Kind("Trade needs attention", "admin", False),
    "licence_expiring": Kind("Licences expiring", "admin", False),
    "renewal_submitted": Kind("Renewal or re-verification submitted", "admin", True),
    "human_check_submitted": Kind("Human check requested", "admin", True),
    "human_check_returned": Kind("Corrected file returned for human check", "admin", True),
    # business users
    "application_decision": Kind("Application decision", "user", False, configurable=False),
    "application_changes_requested": Kind(
        "Additional documents requested", "user", False, configurable=False
    ),
    "exporter_link_requested": Kind("Importer linked you to a request", "user", True),
    "exporter_link_answered": Kind("Exporter confirmed or declined", "user", False),
    "assignment_authorized": Kind("New C&F assignment", "user", True),
    "assignment_answered": Kind("Agent accepted or declined", "user", True),
    "assignment_cancelled": Kind("Assignment cancelled", "user", True),
    "document_updated": Kind("New document version", "user", False),
    "boe_finalized": Kind("Bill of Entry finalized", "user", True),
    "clearance_update": Kind("Customs clearance update", "user", False),
    "assignment_completed": Kind("Clearance completed", "user", True),
    "complaint_update": Kind("Complaint update", "user", True),
    "human_review_update": Kind("Human review update", "user", False),
    "shipment_update": Kind("Shipment update", "user", False),
    "new_message": Kind("New message", "user", False),
    "agent_suspended": Kind("Your C&F agent's account was suspended", "user", True),
    "trade_request_received": Kind("New trade request received", "user", True),
    "trade_request_answered": Kind("Trade request accepted or rejected", "user", True),
    "trade_request_update": Kind("Trade request withdrawn", "user", False),
    "order_confirmed": Kind("New order confirmed", "user", True),
    "document_shared": Kind("Document shared with you", "user", False),
    "document_share_revoked": Kind("Document share revoked", "user", False),
    "document_review": Kind(
        "C&F document review (correction or information requests)", "user", True
    ),
    "boe_draft_ready": Kind("AI Bill of Entry draft ready", "user", False),
    "ai_check_completed": Kind("AI Check completed or discrepancy found", "user", False),
    "renewal_reminder": Kind("Document renewal reminder", "user", True),
    "renewal_decision": Kind("Renewal approved or rejected", "user", True),
    "human_check_assigned": Kind("Human check assigned to you", "user", True),
    "human_check_update": Kind("Human check assignment update", "user", True),
    "human_check_completed": Kind("Human check completed", "user", True),
    "reverification_requested": Kind(
        "Business re-verification requested", "user", True, configurable=False
    ),
}


def kinds_for(role: Role) -> dict[str, Kind]:
    audience = "admin" if role is Role.ADMINISTRATOR else "user"
    return {k: v for k, v in KINDS.items() if v.audience == audience}


async def notify(
    db: AsyncSession,
    recipient_ids: list[uuid.UUID],
    kind: str,
    title: str,
    body: str = "",
    *,
    link: dict[str, Any] | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    event_key: str = "",
) -> int:
    """Create one notification per recipient; returns how many were new."""
    if kind not in KINDS:  # pragma: no cover - programming error
        raise ValueError(f"unknown notification kind {kind}")
    recipients = list(dict.fromkeys(recipient_ids))
    if not recipients:
        return 0
    entity = str(entity_id) if entity_id is not None else ""
    inserted = await db.execute(
        insert(Notification)
        .values(
            [
                {
                    "id": uuid.uuid4(),
                    "recipient_id": r,
                    "kind": kind,
                    "title": title[:200],
                    "body": body[:1000],
                    "link": link,
                    "entity_type": entity_type,
                    "entity_id": entity[:64],
                    "event_key": event_key[:100],
                    "created_at": now_utc(),
                }
                for r in recipients
            ]
        )
        .on_conflict_do_nothing(constraint="uq_notifications_recipient_event")
        .returning(Notification.recipient_id)
    )
    new_recipients = list(inserted.scalars())
    await _queue_emails(db, new_recipients, kind, title, body)
    return len(new_recipients)


async def active_admin_ids(db: AsyncSession) -> list[uuid.UUID]:
    rows = await db.scalars(
        select(User.id).where(
            User.role == Role.ADMINISTRATOR, User.account_status == AccountStatus.ACTIVE
        )
    )
    return list(rows)


async def notify_admins(db: AsyncSession, kind: str, title: str, body: str = "", **kw: Any) -> int:
    return await notify(db, await active_admin_ids(db), kind, title, body, **kw)


async def _queue_emails(
    db: AsyncSession, recipients: list[uuid.UUID], kind: str, title: str, body: str
) -> None:
    spec = KINDS[kind]
    if not recipients or not spec.configurable:
        return
    prefs = dict(
        (
            await db.execute(
                select(NotificationPreference.user_id, NotificationPreference.email).where(
                    NotificationPreference.user_id.in_(recipients),
                    NotificationPreference.kind == kind,
                )
            )
        ).all()
    )
    wanted = [r for r in recipients if prefs.get(r, spec.email_default)]
    if not wanted:
        return
    users = await db.execute(
        select(User.email, User.first_name).where(
            User.id.in_(wanted), User.account_status == AccountStatus.ACTIVE
        )
    )
    app_url = get_settings().frontend_origins[0] if get_settings().frontend_origins else ""
    for email, first_name in users:
        email_service.queue(
            db,
            email,
            title,
            "notification.html",
            name=first_name,
            title=title,
            body=body,
            app_url=app_url,
        )


# ---- inbox -------------------------------------------------------------------------------


async def list_for(
    db: AsyncSession, user: User, *, unread: bool | None, page: int, size: int
) -> tuple[list[Notification], int]:
    stmt = select(Notification).where(Notification.recipient_id == user.id)
    if unread is True:
        stmt = stmt.where(Notification.read_at.is_(None))
    elif unread is False:
        stmt = stmt.where(Notification.read_at.is_not(None))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.scalars(
        stmt.order_by(Notification.created_at.desc(), Notification.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return list(rows), total


async def unread_count(db: AsyncSession, user: User) -> int:
    return (
        await db.scalar(
            select(func.count()).where(
                Notification.recipient_id == user.id, Notification.read_at.is_(None)
            )
        )
        or 0
    )


async def mark_read(db: AsyncSession, user: User, notification_id: uuid.UUID) -> Notification:
    # Scoped to the caller: someone else's id is simply "not found".
    notification = await db.scalar(
        select(Notification).where(
            Notification.id == notification_id, Notification.recipient_id == user.id
        )
    )
    if notification is None:
        raise AppError(404, "NOT_FOUND", "Notification not found.")
    if notification.read_at is None:
        notification.read_at = now_utc()
    return notification


async def mark_all_read(db: AsyncSession, user: User) -> int:
    result = await db.execute(
        update(Notification)
        .where(Notification.recipient_id == user.id, Notification.read_at.is_(None))
        .values(read_at=now_utc())
    )
    return int(getattr(result, "rowcount", 0) or 0)


# ---- preferences -------------------------------------------------------------------------


async def preferences(db: AsyncSession, user: User) -> dict[str, bool]:
    stored = dict(
        (
            await db.execute(
                select(NotificationPreference.kind, NotificationPreference.email).where(
                    NotificationPreference.user_id == user.id
                )
            )
        ).all()
    )
    return {
        kind: stored.get(kind, spec.email_default)
        for kind, spec in kinds_for(user.role).items()
        if spec.configurable
    }


async def set_preferences(db: AsyncSession, user: User, values: dict[str, bool]) -> dict[str, bool]:
    allowed = {k for k, v in kinds_for(user.role).items() if v.configurable}
    unknown = sorted(set(values) - allowed)
    if unknown:
        message = f"Unknown notification type: {', '.join(unknown)}."
        raise AppError(422, "VALIDATION_ERROR", message, {"email": message})
    for kind, email in values.items():
        await db.execute(
            insert(NotificationPreference)
            .values(user_id=user.id, kind=kind, email=email)
            .on_conflict_do_update(index_elements=["user_id", "kind"], set_={"email": email})
        )
    from app.services import audit_service

    audit_service.record(
        db,
        "user.notification_preferences_updated",
        actor_id=user.id,
        target_user_id=user.id,
        entity_type="user",
        entity_id=user.id,
        details={"email": values},
    )
    return await preferences(db, user)
