import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.core.deps import DbSession, Principal, require
from app.core.pagination import Page, apply_keyset, clamp_limit, encode_cursor
from app.core.permissions import Permission
from app.models import ActivityEvent, Shipment
from app.schemas.shipments import ActivityOut, ShipmentOut
from app.services import shipments as shipment_service

router = APIRouter(tags=["activity"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]


@router.get("/activity", response_model=Page[ActivityOut])
def list_activity(
    principal: Reader,
    db: DbSession,
    shipment_id: uuid.UUID | None = None,
    event_type: list[str] | None = Query(default=None),
    cursor: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=100),
) -> Page[ActivityOut]:
    """Recent trade activity for your company, newest first."""
    size = clamp_limit(limit)
    stmt = (
        select(ActivityEvent, Shipment.reference)
        .outerjoin(Shipment, Shipment.id == ActivityEvent.shipment_id)
        .where(ActivityEvent.company_id == principal.company_id)
    )
    if shipment_id:
        stmt = stmt.where(ActivityEvent.shipment_id == shipment_id)
    if event_type:
        stmt = stmt.where(ActivityEvent.event_type.in_(event_type))
    rows = db.execute(apply_keyset(stmt, ActivityEvent.occurred_at, ActivityEvent.id, cursor, size)).all()
    has_more = len(rows) > size
    rows = rows[:size]
    items = []
    for event, reference in rows:
        item = ActivityOut.model_validate(event)
        item.shipment_reference = reference
        items.append(item)
    next_cursor = encode_cursor(rows[-1][0].occurred_at, rows[-1][0].id) if has_more and rows else None
    return Page[ActivityOut](items=items, next_cursor=next_cursor)


@router.get("/dashboard/priority-shipment", response_model=ShipmentOut | None)
def priority_shipment(principal: Reader, db: DbSession) -> ShipmentOut | None:
    """The shipment the importer most recently marked as priority, or null when none is marked."""
    shipment = shipment_service.priority_shipment(db, principal)
    return shipment_service.shipment_out(shipment) if shipment else None
