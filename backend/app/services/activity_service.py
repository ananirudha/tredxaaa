"""Recent trade activity for the Overview pages. Rows are added in the same transaction as
the action they describe, so an activity never appears for something that was rolled back."""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import now_utc
from app.models import TradeActivity, User
from app.schemas.exporter import ActivityOut

KIND_TONES: dict[str, str] = {
    "trade_request_sent": "blue",
    "trade_request_received": "purple",
    "trade_request_accepted": "green",
    "trade_request_rejected": "red",
    "trade_request_cancelled": "red",
    "order_confirmed": "green",
    "document_uploaded": "blue",
    "ai_check_completed": "green",
    "ai_discrepancy": "amber",
    "document_shared": "blue",
    "document_received": "purple",
    "document_downloaded": "blue",
    "document_share_revoked": "red",
    "shipment_dispatched": "blue",
    "shipment_arrived": "green",
    "product_added": "green",
    "product_updated": "blue",
    "renewal_submitted": "blue",
    "renewal_decided": "green",
}


def record(
    db: AsyncSession,
    user_ids: list[uuid.UUID],
    kind: str,
    title: str,
    description: str = "",
    *,
    reference: str | None = None,
    status: str | None = None,
    link: dict[str, Any] | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
) -> None:
    now = now_utc()
    for user_id in dict.fromkeys(user_ids):
        db.add(
            TradeActivity(
                user_id=user_id,
                kind=kind,
                title=title[:200],
                description=description[:500],
                reference=reference[:64] if reference else None,
                status=status[:40] if status else None,
                link=link,
                entity_type=entity_type,
                entity_id=str(entity_id)[:64] if entity_id is not None else None,
                created_at=now,
            )
        )


async def recent(db: AsyncSession, user: User, limit: int = 20) -> list[ActivityOut]:
    rows = await db.scalars(
        select(TradeActivity)
        .where(TradeActivity.user_id == user.id)
        .order_by(TradeActivity.created_at.desc(), TradeActivity.id)
        .limit(max(1, min(limit, 100)))
    )
    return [
        ActivityOut(
            id=row.id,
            kind=row.kind,
            tone=KIND_TONES.get(row.kind, "blue"),
            title=row.title,
            description=row.description,
            reference=row.reference,
            status=row.status,
            link=row.link,
            created_at=row.created_at,
        )
        for row in rows
    ]
