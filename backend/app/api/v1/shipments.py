import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select

from app.core.deps import DbSession, Meta, Principal, require
from app.core.pagination import Page, clamp_limit
from app.core.permissions import Permission
from app.models import (
    ShipmentMilestone,
    ShipmentMilestoneEvent,
    ShipmentStatus,
    ShipmentStatusEvent,
    TimelineStage,
)
from app.schemas.auth import MessageResponse
from app.schemas.shipments import (
    ChangeStatusRequest,
    CreateShipmentRequest,
    MilestoneEventOut,
    ShipmentOut,
    ShipmentSummary,
    StatusEventOut,
    TimelineOut,
    UpdateMilestoneRequest,
    UpdateShipmentRequest,
)
from app.services import shipments as service

router = APIRouter(prefix="/shipments", tags=["shipments"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]


@router.get("", response_model=Page[ShipmentSummary])
def list_shipments(
    principal: Reader,
    db: DbSession,
    q: str | None = Query(
        default=None, max_length=100, description="Search reference, title, HS code or destination"
    ),
    status_filter: list[ShipmentStatus] | None = Query(default=None, alias="status"),
    priority: bool | None = None,
    include_archived: bool = False,
    cursor: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=100),
) -> Page[ShipmentSummary]:
    return service.list_shipments(
        db,
        principal,
        q=q,
        status=status_filter,
        priority=priority,
        include_archived=include_archived,
        cursor=cursor,
        limit=clamp_limit(limit),
    )


@router.post("", response_model=ShipmentOut, status_code=status.HTTP_201_CREATED)
def create_shipment(body: CreateShipmentRequest, principal: Writer, db: DbSession, meta: Meta) -> ShipmentOut:
    """Create a shipment. All six timeline stages start as PENDING."""
    return service.shipment_out(service.create_shipment(db, principal, body, meta))


@router.get("/{shipment_id}", response_model=ShipmentOut)
def get_shipment(shipment_id: uuid.UUID, principal: Reader, db: DbSession) -> ShipmentOut:
    return service.shipment_out(service.get_owned(db, principal, shipment_id))


@router.patch("/{shipment_id}", response_model=ShipmentOut)
def update_shipment(
    shipment_id: uuid.UUID, body: UpdateShipmentRequest, principal: Writer, db: DbSession, meta: Meta
) -> ShipmentOut:
    return service.shipment_out(service.update_shipment(db, principal, shipment_id, body, meta))


@router.delete("/{shipment_id}", response_model=MessageResponse)
def archive_shipment(shipment_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta) -> MessageResponse:
    """Archive (soft-delete) a shipment. Its history is kept."""
    service.archive(db, principal, shipment_id, meta)
    return MessageResponse(message="Shipment archived.")


@router.post("/{shipment_id}/status", response_model=ShipmentOut)
def change_status(
    shipment_id: uuid.UUID, body: ChangeStatusRequest, principal: Writer, db: DbSession, meta: Meta
) -> ShipmentOut:
    """Record a movement status (booked, in transit, arrived, delivered, cancelled)."""
    shipment = service.change_status(
        db, principal, shipment_id, body.status, body.note, body.occurred_at, meta
    )
    return service.shipment_out(shipment)


@router.get("/{shipment_id}/status-history", response_model=list[StatusEventOut])
def status_history(shipment_id: uuid.UUID, principal: Reader, db: DbSession) -> list[StatusEventOut]:
    shipment = service.get_owned(db, principal, shipment_id)
    events = db.scalars(
        select(ShipmentStatusEvent)
        .where(ShipmentStatusEvent.shipment_id == shipment.id)
        .order_by(ShipmentStatusEvent.occurred_at.desc(), ShipmentStatusEvent.recorded_at.desc())
    ).all()
    return [StatusEventOut.model_validate(e) for e in events]


@router.put("/{shipment_id}/priority", response_model=ShipmentOut)
def mark_priority(shipment_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta) -> ShipmentOut:
    return service.shipment_out(service.set_priority(db, principal, shipment_id, True, meta))


@router.delete("/{shipment_id}/priority", response_model=ShipmentOut)
def remove_priority(shipment_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta) -> ShipmentOut:
    return service.shipment_out(service.set_priority(db, principal, shipment_id, False, meta))


@router.get("/{shipment_id}/timeline", response_model=TimelineOut)
def get_timeline(shipment_id: uuid.UUID, principal: Reader, db: DbSession) -> TimelineOut:
    return service.timeline_out(service.get_owned(db, principal, shipment_id))


@router.patch("/{shipment_id}/timeline/{stage}", response_model=TimelineOut)
def update_stage(
    shipment_id: uuid.UUID,
    stage: TimelineStage,
    body: UpdateMilestoneRequest,
    principal: Writer,
    db: DbSession,
    meta: Meta,
) -> TimelineOut:
    """Update a stage the importer records. Documents review and C&F clearance are workflow-driven."""
    shipment = service.update_milestone(
        db, principal, shipment_id, stage, body.status, body.note, body.responsible_party, meta
    )
    return service.timeline_out(shipment)


@router.get("/{shipment_id}/milestones/history", response_model=list[MilestoneEventOut])
def milestone_history(shipment_id: uuid.UUID, principal: Reader, db: DbSession) -> list[MilestoneEventOut]:
    shipment = service.get_owned(db, principal, shipment_id)
    rows = db.execute(
        select(ShipmentMilestoneEvent, ShipmentMilestone.stage)
        .join(ShipmentMilestone, ShipmentMilestone.id == ShipmentMilestoneEvent.milestone_id)
        .where(ShipmentMilestone.shipment_id == shipment.id)
        .order_by(ShipmentMilestoneEvent.occurred_at.desc())
    ).all()
    return [
        MilestoneEventOut(
            id=e.id,
            stage=stage,
            from_status=e.from_status,
            to_status=e.to_status,
            note=e.note,
            source=e.source,
            occurred_at=e.occurred_at,
        )
        for e, stage in rows
    ]
