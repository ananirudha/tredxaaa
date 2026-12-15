import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.models import ActivityEvent


def record(
    db: Session,
    *,
    company_id: uuid.UUID,
    event_type: str,
    description: str,
    principal: Principal | None = None,
    actor_label: str | None = None,
    shipment_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | None = None,
    occurred_at: datetime | None = None,
    details: dict[str, Any] | None = None,
) -> ActivityEvent:
    """Add a business event to the importer's activity feed. Callers commit."""
    if principal is not None:
        label = principal.user.full_name or principal.user.email
        actor_id = principal.user.id
    else:
        label = actor_label or "Tradexa"
        actor_id = None
    event = ActivityEvent(
        company_id=company_id,
        event_type=event_type,
        description=description[:300],
        shipment_id=shipment_id,
        actor_user_id=actor_id,
        actor_label=label[:200],
        target_type=target_type,
        target_id=target_id,
        details=details or {},
    )
    if occurred_at is not None:
        event.occurred_at = occurred_at
    db.add(event)
    return event
