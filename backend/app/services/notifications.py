"""In-app notifications for the importer's team.

Only events that need someone's attention notify (see the ``notify=`` callers of
``activity.record``). Each active member of the company gets their own copy, except the person
who caused the event. Notifications carry the event's short description, never document content.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.core.errors import not_found
from app.core.pagination import Page, apply_keyset, encode_cursor
from app.models import ActivityEvent, CompanyMember, MembershipStatus, Notification
from app.schemas.notifications import NotificationOut

# Where the frontend opens each kind of notification.
_PAGE_BY_PREFIX = {
    "verification": "Documents",
    "document": "Documents",
    "review": "Documents",
    "clearance": "Clearance",
    "order": "Orders",
    "import_request": "Requests",
    "message": "Messages",
}


def fan_out(db: Session, event: ActivityEvent, *, level: str, title: str) -> int:
    members = db.scalars(
        select(CompanyMember.user_id).where(
            CompanyMember.company_id == event.company_id,
            CompanyMember.status == MembershipStatus.ACTIVE,
        )
    ).all()
    count = 0
    for user_id in members:
        if user_id == event.actor_user_id:
            continue
        db.add(
            Notification(
                user_id=user_id,
                company_id=event.company_id,
                event_id=event.id,
                kind=event.event_type,
                level=level,
                title=title[:120],
                body=event.description,
                shipment_id=event.shipment_id,
                target_type=event.target_type,
                target_id=event.target_id,
            )
        )
        count += 1
    return count


def _out(n: Notification) -> NotificationOut:
    return NotificationOut(
        id=n.id,
        kind=n.kind,
        level=n.level,
        title=n.title,
        body=n.body,
        shipment_id=n.shipment_id,
        target_type=n.target_type,
        target_id=n.target_id,
        page=_PAGE_BY_PREFIX.get(n.kind.split(".")[0], "Shipments"),
        read=n.read_at is not None,
        created_at=n.created_at,
    )


def _mine(principal: Principal):
    return (Notification.user_id == principal.user.id, Notification.company_id == principal.company_id)


def list_notifications(
    db: Session, principal: Principal, *, unread_only: bool, limit: int, cursor: str | None
) -> Page[NotificationOut]:
    stmt = select(Notification).where(*_mine(principal))
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = db.scalars(apply_keyset(stmt, Notification.created_at, Notification.id, cursor, limit)).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return Page[NotificationOut](
        items=[_out(n) for n in rows],
        next_cursor=encode_cursor(rows[-1].created_at, rows[-1].id) if more and rows else None,
    )


def unread_count(db: Session, principal: Principal) -> int:
    return db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(*_mine(principal), Notification.read_at.is_(None))
    )


def mark_read(db: Session, principal: Principal, notification_id: uuid.UUID) -> NotificationOut:
    n = db.scalar(select(Notification).where(Notification.id == notification_id, *_mine(principal)))
    if n is None:
        raise not_found("Notification")
    if n.read_at is None:
        n.read_at = datetime.now(UTC)
        db.commit()
    return _out(n)


def mark_all_read(db: Session, principal: Principal) -> int:
    result = db.execute(
        update(Notification)
        .where(*_mine(principal), Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    db.commit()
    return result.rowcount
