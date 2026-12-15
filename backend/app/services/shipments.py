"""Shipment rules: creation, status changes, the 6-stage timeline and priority."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.core.pagination import Page, apply_keyset, encode_cursor
from app.models import (
    TIMELINE_ORDER,
    CompanyCounter,
    EventSource,
    MilestoneStatus,
    PartyRole,
    Shipment,
    ShipmentMilestone,
    ShipmentMilestoneEvent,
    ShipmentParty,
    ShipmentStatus,
    ShipmentStatusEvent,
    TimelineStage,
)
from app.schemas.shipments import (
    CreateShipmentRequest,
    MilestoneOut,
    ShipmentOut,
    ShipmentSummary,
    TimelineOut,
    UpdateShipmentRequest,
)
from app.services import activity, audit

STAGE_LABELS = {
    TimelineStage.REQUEST_CREATED: "Request created",
    TimelineStage.EXPORTER_MATCHED: "Exporter matched",
    TimelineStage.ORDER_CONFIRMED: "Order confirmed",
    TimelineStage.DOCUMENTS_REVIEW: "Documents review",
    TimelineStage.CNF_CLEARANCE: "C&F clearance",
    TimelineStage.SHIPMENT_DELIVERY: "Shipment delivery",
}

STATUS_LABELS = {
    ShipmentStatus.PLANNED: "planned",
    ShipmentStatus.BOOKED: "booked",
    ShipmentStatus.IN_TRANSIT: "in transit",
    ShipmentStatus.ARRIVED: "arrived",
    ShipmentStatus.CLEARANCE_IN_PROGRESS: "in clearance",
    ShipmentStatus.DELIVERED: "delivered",
    ShipmentStatus.CANCELLED: "cancelled",
}

# Stages an importer may record themselves. Until import requests and orders exist on Tradexa
# (Phase 9), the first three happen outside the platform, so the importer records them.
# Documents review is driven by verification (Phases 4-6) and C&F clearance by the C&F workflow:
# AI checks passing never completes clearance.
IMPORTER_EDITABLE_STAGES = frozenset(
    {
        TimelineStage.REQUEST_CREATED,
        TimelineStage.EXPORTER_MATCHED,
        TimelineStage.ORDER_CONFIRMED,
        TimelineStage.SHIPMENT_DELIVERY,
    }
)

# Statuses that mean the shipment is still an active import.
ACTIVE_STATUSES = frozenset(
    {
        ShipmentStatus.PLANNED,
        ShipmentStatus.BOOKED,
        ShipmentStatus.IN_TRANSIT,
        ShipmentStatus.ARRIVED,
        ShipmentStatus.CLEARANCE_IN_PROGRESS,
    }
)
TERMINAL_STATUSES = frozenset({ShipmentStatus.DELIVERED, ShipmentStatus.CANCELLED})

# Movement statuses an importer may record by hand, in order. Customs clearance is not one of them.
_MOVEMENT_ORDER = [
    ShipmentStatus.PLANNED,
    ShipmentStatus.BOOKED,
    ShipmentStatus.IN_TRANSIT,
    ShipmentStatus.ARRIVED,
    ShipmentStatus.CLEARANCE_IN_PROGRESS,
    ShipmentStatus.DELIVERED,
]
IMPORTER_SETTABLE_STATUSES = frozenset(
    {
        ShipmentStatus.BOOKED,
        ShipmentStatus.IN_TRANSIT,
        ShipmentStatus.ARRIVED,
        ShipmentStatus.DELIVERED,
        ShipmentStatus.CANCELLED,
    }
)


def now() -> datetime:
    return datetime.now(UTC)


# ---------- reading ----------


def get_owned(
    db: Session, principal: Principal, shipment_id: uuid.UUID, *, for_update: bool = False
) -> Shipment:
    stmt = select(Shipment).where(Shipment.id == shipment_id, Shipment.company_id == principal.company_id)
    if for_update:
        stmt = stmt.with_for_update()
    shipment = db.scalar(stmt.options(selectinload(Shipment.parties), selectinload(Shipment.milestones)))
    if shipment is None:
        raise not_found("Shipment")
    return shipment


def current_stage(milestones: list[ShipmentMilestone]) -> TimelineStage | None:
    for milestone in sorted(milestones, key=lambda m: m.position):
        if milestone.status not in (MilestoneStatus.COMPLETED, MilestoneStatus.NOT_APPLICABLE):
            return milestone.stage
    return None


def timeline_out(shipment: Shipment) -> TimelineOut:
    stages = [
        MilestoneOut(
            id=m.id,
            stage=m.stage,
            position=m.position,
            status=m.status,
            completed_at=m.completed_at,
            note=m.note,
            responsible_party=m.responsible_party,
            updated_at=m.updated_at,
            editable_by_importer=m.stage in IMPORTER_EDITABLE_STAGES,
        )
        for m in sorted(shipment.milestones, key=lambda m: m.position)
    ]
    return TimelineOut(
        shipment_id=shipment.id, current_stage=current_stage(shipment.milestones), stages=stages
    )


def shipment_out(shipment: Shipment) -> ShipmentOut:
    summary = ShipmentSummary.model_validate(shipment).model_dump()
    return ShipmentOut(
        **summary,
        product_description=shipment.product_description,
        hs_code=shipment.hs_code,
        origin_country=shipment.origin_country,
        port_of_loading=shipment.port_of_loading,
        incoterms=shipment.incoterms,
        estimated_departure=shipment.estimated_departure,
        actual_departure=shipment.actual_departure,
        actual_arrival=shipment.actual_arrival,
        priority_set_at=shipment.priority_set_at,
        parties=list(shipment.parties),
        timeline=timeline_out(shipment),
    )


def list_shipments(
    db: Session,
    principal: Principal,
    *,
    q: str | None,
    status: list[ShipmentStatus] | None,
    priority: bool | None,
    include_archived: bool,
    cursor: str | None,
    limit: int,
) -> Page[ShipmentSummary]:
    stmt = select(Shipment).where(Shipment.company_id == principal.company_id)
    if not include_archived:
        stmt = stmt.where(Shipment.archived_at.is_(None))
    if status:
        stmt = stmt.where(Shipment.status.in_(status))
    if priority is not None:
        stmt = stmt.where(Shipment.is_priority.is_(priority))
    if q:
        pattern = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        stmt = stmt.where(
            or_(
                Shipment.reference.ilike(pattern),
                Shipment.title.ilike(pattern),
                Shipment.hs_code.ilike(pattern),
                Shipment.destination.ilike(pattern),
            )
        )
    rows = db.scalars(apply_keyset(stmt, Shipment.created_at, Shipment.id, cursor, limit)).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = encode_cursor(rows[-1].created_at, rows[-1].id) if has_more and rows else None
    return Page[ShipmentSummary](
        items=[ShipmentSummary.model_validate(r) for r in rows], next_cursor=next_cursor
    )


# ---------- writing ----------


def next_reference(db: Session, company_id: uuid.UUID, prefix: str = "SHP") -> str:
    counter = db.scalar(
        select(CompanyCounter)
        .where(CompanyCounter.company_id == company_id, CompanyCounter.name == prefix)
        .with_for_update()
    )
    if counter is None:
        counter = CompanyCounter(company_id=company_id, name=prefix, value=0)
        db.add(counter)
    counter.value += 1
    db.flush()
    return f"{prefix}-{now().year}-{counter.value:05d}"


def create_shipment(
    db: Session, principal: Principal, body: CreateShipmentRequest, meta: RequestMeta
) -> Shipment:
    data = body.model_dump(exclude={"parties"})
    shipment = Shipment(
        company_id=principal.company_id,
        reference=next_reference(db, principal.company_id),
        created_by_user_id=principal.user.id,
        status=ShipmentStatus.PLANNED,
        **data,
    )
    db.add(shipment)
    db.flush()
    for position, stage in enumerate(TIMELINE_ORDER, start=1):
        db.add(ShipmentMilestone(shipment_id=shipment.id, stage=stage, position=position))
    has_importer_party = any(p.role == PartyRole.IMPORTER for p in body.parties)
    for party in body.parties:
        db.add(ShipmentParty(shipment_id=shipment.id, **party.model_dump()))
    if not has_importer_party and principal.company.name:
        db.add(
            ShipmentParty(
                shipment_id=shipment.id,
                role=PartyRole.IMPORTER,
                name=principal.company.name,
                linked_company_id=principal.company_id,
            )
        )
    db.add(
        ShipmentStatusEvent(
            shipment_id=shipment.id,
            from_status=None,
            to_status=ShipmentStatus.PLANNED,
            source=EventSource.USER,
            actor_user_id=principal.user.id,
        )
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="shipment.created",
        description=f"Shipment {shipment.reference} created: {shipment.title}",
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
    )
    audit.record(
        db,
        "shipment.created",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
    )
    db.commit()
    return get_owned(db, principal, shipment.id)


def _ensure_editable(shipment: Shipment) -> None:
    if shipment.archived_at is not None:
        raise AppError(409, "shipment_archived", "This shipment is archived and cannot be changed.")


def update_shipment(
    db: Session, principal: Principal, shipment_id: uuid.UUID, body: UpdateShipmentRequest, meta: RequestMeta
) -> Shipment:
    shipment = get_owned(db, principal, shipment_id, for_update=True)
    _ensure_editable(shipment)
    changes = body.model_dump(exclude_unset=True)
    if "title" in changes and changes["title"] is None:
        raise AppError(422, "validation_error", "Title cannot be empty.")
    for field, value in changes.items():
        setattr(shipment, field, value if value != "" else None)
    if changes:
        activity.record(
            db,
            company_id=principal.company_id,
            event_type="shipment.updated",
            description=f"Shipment {shipment.reference} details updated",
            principal=principal,
            shipment_id=shipment.id,
            target_type="shipment",
            target_id=shipment.id,
            details={"fields": sorted(changes)},
        )
        audit.record(
            db,
            "shipment.updated",
            meta=meta,
            actor_user_id=principal.user.id,
            company_id=principal.company_id,
            target_type="shipment",
            target_id=shipment.id,
            details={"fields": sorted(changes)},
        )
    db.commit()
    if {"hs_code", "port_of_discharge"} & set(changes):
        from app.services import verification

        verification.reverify(db, shipment.id, "shipment_changed", principal.user.id)
    return get_owned(db, principal, shipment.id)


def _set_milestone(
    db: Session,
    milestone: ShipmentMilestone,
    status: MilestoneStatus,
    *,
    note: str | None,
    source: EventSource,
    actor_user_id: uuid.UUID | None,
    occurred_at: datetime,
) -> None:
    previous = milestone.status
    milestone.status = status
    milestone.completed_at = occurred_at if status == MilestoneStatus.COMPLETED else None
    if note is not None:
        milestone.note = note or None
    milestone.updated_by_user_id = actor_user_id
    db.add(
        ShipmentMilestoneEvent(
            milestone_id=milestone.id,
            from_status=previous,
            to_status=status,
            note=note,
            source=source,
            actor_user_id=actor_user_id,
            occurred_at=occurred_at,
        )
    )


def change_status(
    db: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    new_status: ShipmentStatus,
    note: str | None,
    occurred_at: datetime | None,
    meta: RequestMeta,
) -> Shipment:
    """Record a movement status the importer has observed (manual tracking until carrier integrations)."""
    shipment = get_owned(db, principal, shipment_id, for_update=True)
    _ensure_editable(shipment)
    current = shipment.status
    if new_status not in IMPORTER_SETTABLE_STATUSES:
        raise AppError(
            403,
            "status_not_settable",
            "Customs clearance status is recorded by the clearance workflow, not set by hand.",
        )
    if current in TERMINAL_STATUSES:
        raise AppError(409, "invalid_transition", f"The shipment is already {STATUS_LABELS[current]}.")
    if new_status == current:
        raise AppError(409, "invalid_transition", f"The shipment is already {STATUS_LABELS[current]}.")
    if new_status != ShipmentStatus.CANCELLED and _MOVEMENT_ORDER.index(new_status) < _MOVEMENT_ORDER.index(
        current
    ):
        raise AppError(409, "invalid_transition", "A shipment cannot move back to an earlier status.")
    when = occurred_at or now()
    if when > now():
        raise AppError(422, "validation_error", "The event time cannot be in the future.")

    if new_status == ShipmentStatus.DELIVERED:
        from app.services import clearance as clearance_service

        clearance_service.ensure_can_deliver(db, shipment)
    shipment.status = new_status
    if new_status == ShipmentStatus.IN_TRANSIT and shipment.actual_departure is None:
        shipment.actual_departure = when.date()
    if new_status == ShipmentStatus.ARRIVED and shipment.actual_arrival is None:
        shipment.actual_arrival = when.date()
    db.add(
        ShipmentStatusEvent(
            shipment_id=shipment.id,
            from_status=current,
            to_status=new_status,
            note=note,
            source=EventSource.USER,
            actor_user_id=principal.user.id,
            occurred_at=when,
        )
    )
    if new_status == ShipmentStatus.ARRIVED:
        from app.services import clearance as clearance_service

        clearance_service.on_shipment_arrived(db, shipment)
    if new_status == ShipmentStatus.DELIVERED:
        # The importer is confirming receipt of their own goods, which is the delivery stage itself.
        delivery = next(m for m in shipment.milestones if m.stage == TimelineStage.SHIPMENT_DELIVERY)
        if delivery.status != MilestoneStatus.COMPLETED:
            _set_milestone(
                db,
                delivery,
                MilestoneStatus.COMPLETED,
                note=note,
                source=EventSource.USER,
                actor_user_id=principal.user.id,
                occurred_at=when,
            )
    if new_status == ShipmentStatus.CANCELLED and shipment.is_priority:
        shipment.is_priority = False
        shipment.priority_set_at = None
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="shipment.status_changed",
        description=f"Shipment {shipment.reference} marked {STATUS_LABELS[new_status]}",
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
        occurred_at=when,
        details={"from": current.value, "to": new_status.value},
    )
    audit.record(
        db,
        "shipment.status_changed",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
        details={"from": current.value, "to": new_status.value},
    )
    db.commit()
    return get_owned(db, principal, shipment.id)


def update_milestone(
    db: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    stage: TimelineStage,
    status: MilestoneStatus,
    note: str | None,
    responsible_party: str | None,
    meta: RequestMeta,
) -> Shipment:
    shipment = get_owned(db, principal, shipment_id, for_update=True)
    _ensure_editable(shipment)
    if stage not in IMPORTER_EDITABLE_STAGES:
        raise AppError(
            403,
            "stage_not_editable",
            f"{STAGE_LABELS[stage]} is updated by the "
            + ("document verification" if stage == TimelineStage.DOCUMENTS_REVIEW else "C&F clearance")
            + " workflow, not by hand.",
        )
    milestone = next(m for m in shipment.milestones if m.stage == stage)
    if milestone.status == status and responsible_party is None and note is None:
        raise AppError(409, "no_change", "Nothing to change.")
    needs_note = status in (MilestoneStatus.BLOCKED, MilestoneStatus.NOT_APPLICABLE) or (
        milestone.status == MilestoneStatus.COMPLETED and status != MilestoneStatus.COMPLETED
    )
    if needs_note and not (note and note.strip()):
        raise AppError(422, "note_required", "Add a short note explaining this change.")
    if (
        stage == TimelineStage.SHIPMENT_DELIVERY
        and status == MilestoneStatus.COMPLETED
        and (shipment.status != ShipmentStatus.DELIVERED)
    ):
        raise AppError(409, "use_status", "Mark the shipment as delivered to complete the delivery stage.")

    if milestone.status != status:
        _set_milestone(
            db,
            milestone,
            status,
            note=note,
            source=EventSource.USER,
            actor_user_id=principal.user.id,
            occurred_at=now(),
        )
    elif note is not None:
        milestone.note = note or None
    if responsible_party is not None:
        milestone.responsible_party = responsible_party or None
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="timeline.stage_updated",
        description=(
            f"{STAGE_LABELS[stage]} set to {status.value.replace('_', ' ').lower()} for {shipment.reference}"
        ),
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
        details={"stage": stage.value, "status": status.value},
    )
    audit.record(
        db,
        "shipment.milestone_updated",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
        details={"stage": stage.value, "status": status.value},
    )
    db.commit()
    return get_owned(db, principal, shipment.id)


def set_priority(
    db: Session, principal: Principal, shipment_id: uuid.UUID, priority: bool, meta: RequestMeta
) -> Shipment:
    shipment = get_owned(db, principal, shipment_id, for_update=True)
    _ensure_editable(shipment)
    if priority and shipment.status in TERMINAL_STATUSES:
        raise AppError(409, "not_active", "Only active shipments can be marked as priority.")
    if shipment.is_priority == priority:
        return shipment
    shipment.is_priority = priority
    shipment.priority_set_at = now() if priority else None
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="shipment.priority_set" if priority else "shipment.priority_removed",
        description=(
            f"Shipment {shipment.reference} {'marked as priority' if priority else 'no longer priority'}"
        ),
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
    )
    audit.record(
        db,
        "shipment.priority_changed",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
        details={"priority": priority},
    )
    db.commit()
    return get_owned(db, principal, shipment.id)


def archive(db: Session, principal: Principal, shipment_id: uuid.UUID, meta: RequestMeta) -> None:
    shipment = get_owned(db, principal, shipment_id, for_update=True)
    if shipment.archived_at is not None:
        return
    shipment.archived_at = now()
    shipment.is_priority = False
    shipment.priority_set_at = None
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="shipment.archived",
        description=f"Shipment {shipment.reference} archived",
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
    )
    audit.record(
        db,
        "shipment.archived",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
    )
    db.commit()


def priority_shipment(db: Session, principal: Principal) -> Shipment | None:
    """The most recently prioritised active shipment, or None. Never picks one the importer did not mark."""
    shipment_id = db.scalar(
        select(Shipment.id)
        .where(
            Shipment.company_id == principal.company_id,
            Shipment.is_priority.is_(True),
            Shipment.archived_at.is_(None),
            Shipment.status.in_(ACTIVE_STATUSES),
        )
        .order_by(Shipment.priority_set_at.desc())
        .limit(1)
    )
    return get_owned(db, principal, shipment_id) if shipment_id else None
