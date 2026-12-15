"""Customs clearance cases for the importer's shipments.

A case follows the six steps a C&F agent works through in Bangladesh, in order. C&F agents are not
on Tradexa yet, so the importer's team records each step as their agent reports it, and every
change is kept as an event. Only the release order completes the C&F clearance timeline stage, and
only a user allowed to release (the account owner) can record it. AI document checks never do.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.core.permissions import Permission
from app.models import (
    CLEARANCE_STEP_ORDER,
    ClearanceCase,
    ClearanceStatus,
    ClearanceStep,
    ClearanceStepEvent,
    ClearanceStepKey,
    ClearanceStepStatus,
    EventSource,
    FindingSeverity,
    MilestoneStatus,
    PartyRole,
    Shipment,
    ShipmentParty,
    ShipmentStatus,
    ShipmentStatusEvent,
    TimelineStage,
)
from app.schemas.clearance import (
    ClearanceCandidate,
    ClearanceDocuments,
    ClearanceOut,
    ClearanceShipment,
    CreateClearance,
    StepOut,
    UpdateClearance,
    UpdateStep,
)
from app.services import activity, audit
from app.services import shipments as shipment_service

STEP_LABELS = {
    ClearanceStepKey.DOCUMENTS_REVIEWED: "Review complete document set",
    ClearanceStepKey.BILL_OF_ENTRY_SUBMITTED: "Submit Bill of Entry",
    ClearanceStepKey.ASSESSMENT_RECEIVED: "Customs assessment received",
    ClearanceStepKey.DUTY_PAID: "Duty & tax payment",
    ClearanceStepKey.PHYSICAL_INSPECTION: "Physical inspection",
    ClearanceStepKey.RELEASE_ORDER_ISSUED: "Release order issued",
}
# Customs may not order an inspection; no other step can be skipped.
SKIPPABLE = frozenset({ClearanceStepKey.PHYSICAL_INSPECTION})
DONE = (ClearanceStepStatus.COMPLETED, ClearanceStepStatus.NOT_APPLICABLE)
ARRIVED = (ShipmentStatus.ARRIVED, ShipmentStatus.CLEARANCE_IN_PROGRESS)


def now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return datetime.now(ZoneInfo(get_settings().business_timezone)).date()


def _record(db, principal, meta, action, case: ClearanceCase, description, details=None, notify=None):
    audit.record(
        db,
        f"clearance.{action}",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="clearance",
        target_id=case.id,
        details=details,
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type=f"clearance.{action}",
        description=description,
        principal=principal,
        shipment_id=case.shipment_id,
        target_type="clearance",
        target_id=case.id,
        details=details,
        notify=notify,
    )


# ---------- reading ----------


def _query():
    return select(ClearanceCase).options(selectinload(ClearanceCase.steps))


def _owned(db: Session, principal: Principal, case_id: uuid.UUID, for_update=False) -> ClearanceCase:
    stmt = _query().where(ClearanceCase.id == case_id, ClearanceCase.company_id == principal.company_id)
    case = db.scalar(stmt.with_for_update(of=ClearanceCase) if for_update else stmt)
    if case is None:
        raise not_found("Clearance")
    return case


def active_case_for(db: Session, shipment_id: uuid.UUID) -> ClearanceCase | None:
    return db.scalar(
        _query().where(
            ClearanceCase.shipment_id == shipment_id, ClearanceCase.status != ClearanceStatus.CANCELLED
        )
    )


def _documents(db: Session, shipment: Shipment) -> ClearanceDocuments:
    from app.services import documents as document_service
    from app.services import verification as verification_service

    readiness = document_service.compute_readiness(db, shipment)
    run = verification_service.latest_run(db, shipment.id)
    mismatches = (
        sum(1 for f in run.findings if f.severity == FindingSeverity.MISMATCH and not f.acknowledged)
        if run
        else 0
    )
    stage = next(m for m in shipment.milestones if m.stage == TimelineStage.DOCUMENTS_REVIEW)
    return ClearanceDocuments(
        readiness_percent=readiness.readiness_percent,
        needed=readiness.needed,
        ready=readiness.ready,
        missing=readiness.missing,
        open_mismatches=mismatches,
        documents_review=stage.status,
    )


def case_out(db: Session, principal: Principal, case: ClearanceCase, *, with_documents=True) -> ClearanceOut:
    from app.services.documents import _user_names

    shipment = shipment_service.get_owned(db, principal, case.shipment_id)
    names = _user_names(db, {s.updated_by_user_id for s in case.steps})
    steps = sorted(case.steps, key=lambda s: s.position)
    applicable = [s for s in steps if s.status != ClearanceStepStatus.NOT_APPLICABLE]
    next_step = next((s.key for s in steps if s.status not in DONE), None)
    return ClearanceOut(
        id=case.id,
        reference=case.reference,
        status=case.status,
        agent_name=case.agent_name,
        agent_contact_name=case.agent_contact_name,
        agent_email=case.agent_email,
        agent_phone=case.agent_phone,
        agent_license_number=case.agent_license_number,
        customs_station=case.customs_station,
        bill_of_entry_number=case.bill_of_entry_number,
        bill_of_entry_date=case.bill_of_entry_date,
        assessed_duty=None
        if case.assessed_duty_minor is None
        else (Decimal(case.assessed_duty_minor) / 100).quantize(Decimal("0.01")),
        duty_payment_reference=case.duty_payment_reference,
        duty_paid_on=case.duty_paid_on,
        release_order_number=case.release_order_number,
        released_on=case.released_on,
        notes=case.notes,
        cancel_reason=case.cancel_reason,
        opened_at=case.opened_at,
        closed_at=case.closed_at,
        steps=[
            StepOut(
                key=s.key,
                label=STEP_LABELS[s.key],
                position=s.position,
                status=s.status,
                note=s.note,
                completed_on=s.completed_on,
                updated_by_name=names.get(s.updated_by_user_id) if s.updated_by_user_id else None,
                updated_at=s.updated_at if s.updated_by_user_id else None,
            )
            for s in steps
        ],
        completed_steps=sum(1 for s in applicable if s.status == ClearanceStepStatus.COMPLETED),
        applicable_steps=len(applicable),
        next_step=next_step if case.status == ClearanceStatus.IN_PROGRESS else None,
        blocked=any(s.status == ClearanceStepStatus.BLOCKED for s in steps),
        can_release=principal.has(Permission.CLEARANCE_RELEASE),
        shipment=ClearanceShipment(
            id=shipment.id,
            reference=shipment.reference,
            title=shipment.title,
            hs_code=shipment.hs_code,
            port_of_discharge=shipment.port_of_discharge,
            status=shipment.status,
            estimated_arrival=shipment.estimated_arrival,
            actual_arrival=shipment.actual_arrival,
        ),
        documents=_documents(db, shipment) if with_documents else None,
    )


def list_cases(db: Session, principal: Principal, status: ClearanceStatus | None) -> list[ClearanceOut]:
    stmt = _query().where(ClearanceCase.company_id == principal.company_id)
    if status:
        stmt = stmt.where(ClearanceCase.status == status)
    cases = db.scalars(stmt.order_by(ClearanceCase.opened_at.desc()).limit(200)).all()
    return [case_out(db, principal, c, with_documents=False) for c in cases]


def get_case(db: Session, principal: Principal, case_id: uuid.UUID) -> ClearanceOut:
    return case_out(db, principal, _owned(db, principal, case_id))


def candidates(db: Session, principal: Principal) -> list[ClearanceCandidate]:
    """Active shipments that have no clearance in progress or released."""
    taken = select(ClearanceCase.shipment_id).where(
        ClearanceCase.company_id == principal.company_id, ClearanceCase.status != ClearanceStatus.CANCELLED
    )
    shipments = db.scalars(
        select(Shipment)
        .options(selectinload(Shipment.parties))
        .where(
            Shipment.company_id == principal.company_id,
            Shipment.archived_at.is_(None),
            Shipment.status.in_(shipment_service.ACTIVE_STATUSES),
            Shipment.id.not_in(taken),
        )
        .order_by(Shipment.created_at.desc())
        .limit(200)
    ).all()
    return [
        ClearanceCandidate(
            id=s.id,
            reference=s.reference,
            title=s.title,
            status=s.status,
            port_of_discharge=s.port_of_discharge,
            agent_name=next((p.name for p in s.parties if p.role == PartyRole.CNF_AGENT), None),
        )
        for s in shipments
    ]


# ---------- shared effects ----------


def _milestone(shipment: Shipment):
    return next(m for m in shipment.milestones if m.stage == TimelineStage.CNF_CLEARANCE)


def _set_clearance_stage(db, principal, shipment, status: MilestoneStatus, note: str, agent: str | None):
    milestone = _milestone(shipment)
    if agent is not None:
        milestone.responsible_party = agent
    if milestone.status == status:
        return
    shipment_service._set_milestone(
        db,
        milestone,
        status,
        note=note,
        source=EventSource.USER,
        actor_user_id=principal.user.id,
        occurred_at=now(),
    )


def _sync_stage(db, principal, case: ClearanceCase, shipment: Shipment) -> None:
    """Keep the C&F clearance timeline stage in step with an open case (blocked or in progress)."""
    blocked = next((s for s in case.steps if s.status == ClearanceStepStatus.BLOCKED), None)
    if blocked:
        _set_clearance_stage(
            db,
            principal,
            shipment,
            MilestoneStatus.BLOCKED,
            f"{STEP_LABELS[blocked.key]}: {blocked.note}",
            None,
        )
    else:
        _set_clearance_stage(
            db,
            principal,
            shipment,
            MilestoneStatus.IN_PROGRESS,
            f"Clearance {case.reference} in progress",
            None,
        )


def _start_customs(db: Session, shipment: Shipment, actor_id: uuid.UUID | None, note: str) -> bool:
    """Move an arrived shipment into clearance once its Bill of Entry is lodged."""
    if shipment.status != ShipmentStatus.ARRIVED:
        return False
    shipment.status = ShipmentStatus.CLEARANCE_IN_PROGRESS
    db.add(
        ShipmentStatusEvent(
            shipment_id=shipment.id,
            from_status=ShipmentStatus.ARRIVED,
            to_status=ShipmentStatus.CLEARANCE_IN_PROGRESS,
            note=note,
            source=EventSource.USER if actor_id else EventSource.SYSTEM,
            actor_user_id=actor_id,
            occurred_at=now(),
        )
    )
    return True


def on_shipment_arrived(db: Session, shipment: Shipment) -> None:
    """Called when the importer marks a shipment arrived: a lodged Bill of Entry starts customs."""
    case = active_case_for(db, shipment.id)
    if case is None or case.status != ClearanceStatus.IN_PROGRESS:
        return
    boe = next(s for s in case.steps if s.key == ClearanceStepKey.BILL_OF_ENTRY_SUBMITTED)
    if boe.status == ClearanceStepStatus.COMPLETED:
        _start_customs(db, shipment, None, f"Bill of Entry {case.bill_of_entry_number} already lodged")


def ensure_can_deliver(db: Session, shipment: Shipment) -> None:
    case = active_case_for(db, shipment.id)
    if case is not None and case.status == ClearanceStatus.IN_PROGRESS:
        raise AppError(
            409,
            "clearance_open",
            f"Record the release order for clearance {case.reference} before marking the shipment delivered.",
        )


def _upsert_agent_party(shipment: Shipment, case: ClearanceCase) -> None:
    party = next((p for p in shipment.parties if p.role == PartyRole.CNF_AGENT), None)
    if party is None:
        party = ShipmentParty(role=PartyRole.CNF_AGENT, name=case.agent_name)
        shipment.parties.append(party)
    party.name = case.agent_name
    party.contact_email = case.agent_email
    party.contact_phone = case.agent_phone


# ---------- writing ----------


def create_case(db: Session, principal: Principal, body: CreateClearance, meta: RequestMeta) -> ClearanceOut:
    shipment = shipment_service.get_owned(db, principal, body.shipment_id, for_update=True)
    shipment_service._ensure_editable(shipment)
    if shipment.status not in shipment_service.ACTIVE_STATUSES:
        raise AppError(409, "shipment_closed", "Clearance can only be opened for an active shipment.")
    if active_case_for(db, shipment.id) is not None:
        raise AppError(409, "clearance_exists", "This shipment already has a clearance.")
    data = body.model_dump(exclude={"shipment_id"})
    case = ClearanceCase(
        company_id=principal.company_id,
        shipment_id=shipment.id,
        reference=shipment_service.next_reference(db, principal.company_id, "CLR"),
        status=ClearanceStatus.IN_PROGRESS,
        opened_at=now(),
        created_by_user_id=principal.user.id,
        **{k: (str(v) if k == "agent_email" and v else v or None) for k, v in data.items()},
    )
    case.steps = [ClearanceStep(key=key, position=i) for i, key in enumerate(CLEARANCE_STEP_ORDER)]
    db.add(case)
    db.flush()
    _upsert_agent_party(shipment, case)
    _set_clearance_stage(
        db,
        principal,
        shipment,
        MilestoneStatus.IN_PROGRESS,
        f"Clearance {case.reference} opened with {case.agent_name}",
        case.agent_name,
    )
    _record(
        db,
        principal,
        meta,
        "opened",
        case,
        f"Clearance {case.reference} opened for {shipment.reference} with {case.agent_name}",
    )
    db.commit()
    return get_case(db, principal, case.id)


def update_case(
    db: Session, principal: Principal, case_id: uuid.UUID, body: UpdateClearance, meta: RequestMeta
) -> ClearanceOut:
    case = _owned(db, principal, case_id, for_update=True)
    if case.status != ClearanceStatus.IN_PROGRESS:
        raise AppError(409, "clearance_closed", "This clearance is finished and can no longer be edited.")
    data = body.model_dump(exclude_unset=True)
    if not data:
        raise AppError(409, "no_change", "Nothing to change.")
    for key, value in data.items():
        if key == "agent_name" and not value:
            continue
        setattr(case, key, (str(value) if key == "agent_email" and value else value) or None)
    shipment = shipment_service.get_owned(db, principal, case.shipment_id, for_update=True)
    _upsert_agent_party(shipment, case)
    _milestone(shipment).responsible_party = case.agent_name
    _record(db, principal, meta, "updated", case, f"Clearance {case.reference} details updated")
    db.commit()
    return get_case(db, principal, case.id)


def _note_required(note: str | None, message: str) -> str:
    if not (note and note.strip()):
        raise AppError(422, "note_required", message)
    return note.strip()


def update_step(
    db: Session,
    principal: Principal,
    case_id: uuid.UUID,
    key: ClearanceStepKey,
    body: UpdateStep,
    meta: RequestMeta,
) -> ClearanceOut:
    case = _owned(db, principal, case_id, for_update=True)
    if case.status != ClearanceStatus.IN_PROGRESS:
        raise AppError(409, "clearance_closed", "This clearance is finished and can no longer be changed.")
    shipment = shipment_service.get_owned(db, principal, case.shipment_id, for_update=True)
    shipment_service._ensure_editable(shipment)
    steps = sorted(case.steps, key=lambda s: s.position)
    step = next(s for s in steps if s.key == key)
    earlier = [s for s in steps if s.position < step.position]
    later = [s for s in steps if s.position > step.position]
    target = body.status
    note = body.note.strip() if body.note and body.note.strip() else None
    when = body.completed_on or today()
    if when > today():
        raise AppError(422, "validation_error", "The date cannot be in the future.")
    if target == step.status and target != ClearanceStepStatus.BLOCKED:
        raise AppError(409, "no_change", "The step already has this status.")
    extra = ""

    if target == ClearanceStepStatus.NOT_APPLICABLE and key not in SKIPPABLE:
        raise AppError(422, "not_skippable", f"{STEP_LABELS[key]} cannot be skipped.")
    if target == ClearanceStepStatus.BLOCKED:
        note = _note_required(note, "Say what the step is waiting for.")
    if target == ClearanceStepStatus.PENDING:
        if any(s.status == ClearanceStepStatus.COMPLETED for s in later):
            raise AppError(409, "later_steps_done", "Reopen the later steps first.")
        if step.status in DONE:
            note = _note_required(note, "Add a short note on why this step is reopened.")
    if target in DONE:
        waiting = next((s for s in earlier if s.status not in DONE), None)
        if waiting is not None:
            raise AppError(409, "previous_steps", f"Complete “{STEP_LABELS[waiting.key]}” first.")

    if target == ClearanceStepStatus.COMPLETED:
        if key == ClearanceStepKey.DOCUMENTS_REVIEWED:
            docs = _documents(db, shipment)
            if docs.documents_review != MilestoneStatus.COMPLETED:
                note = _note_required(
                    note,
                    "Tradexa's document checks are not complete for this shipment "
                    f"({docs.open_mismatches} open mismatches, {docs.missing} documents missing). "
                    "Add a note on what your agent reviewed.",
                )
        elif key == ClearanceStepKey.BILL_OF_ENTRY_SUBMITTED:
            number = body.bill_of_entry_number or case.bill_of_entry_number
            if not number:
                raise AppError(422, "bill_of_entry_required", "Enter the Bill of Entry number.")
            case.bill_of_entry_number = number
            case.bill_of_entry_date = body.bill_of_entry_date or when
            if _start_customs(db, shipment, principal.user.id, f"Bill of Entry {number} lodged"):
                extra = "; shipment is now in customs clearance"
        elif key == ClearanceStepKey.ASSESSMENT_RECEIVED:
            if body.assessed_duty is None and case.assessed_duty_minor is None:
                raise AppError(
                    422, "assessment_required", "Enter the duty and taxes customs assessed, in BDT."
                )
            if body.assessed_duty is not None:
                case.assessed_duty_minor = int((body.assessed_duty * 100).to_integral_value())
        elif key == ClearanceStepKey.DUTY_PAID:
            case.duty_paid_on = when
            if body.duty_payment_reference:
                case.duty_payment_reference = body.duty_payment_reference
        elif key == ClearanceStepKey.RELEASE_ORDER_ISSUED:
            if not principal.has(Permission.CLEARANCE_RELEASE):
                raise AppError(
                    403, "release_not_allowed", "Only the account owner can record the customs release."
                )
            if not body.release_order_number:
                raise AppError(422, "release_order_required", "Enter the release order number.")
            if shipment.status not in ARRIVED:
                raise AppError(
                    409, "not_arrived", "Mark the shipment as arrived before recording its customs release."
                )
            case.release_order_number = body.release_order_number
            case.released_on = when
            _start_customs(db, shipment, principal.user.id, "Released by customs")

    previous = step.status
    step.status = target
    step.note = note if target != ClearanceStepStatus.PENDING or note else None
    step.completed_on = when if target == ClearanceStepStatus.COMPLETED else None
    step.updated_by_user_id = principal.user.id
    db.add(
        ClearanceStepEvent(
            step_id=step.id,
            from_status=previous,
            to_status=target,
            note=note,
            actor_user_id=principal.user.id,
            occurred_at=now(),
        )
    )

    if key == ClearanceStepKey.RELEASE_ORDER_ISSUED and target == ClearanceStepStatus.COMPLETED:
        case.status = ClearanceStatus.RELEASED
        case.closed_at = now()
        name = principal.user.full_name or principal.user.email
        _set_clearance_stage(
            db,
            principal,
            shipment,
            MilestoneStatus.COMPLETED,
            f"Release order {case.release_order_number} recorded by {name}",
            case.agent_name,
        )
        description = (
            f"Customs release recorded for {shipment.reference} (release order {case.release_order_number})"
        )
    else:
        _sync_stage(db, principal, case, shipment)
        word = {
            ClearanceStepStatus.COMPLETED: "completed",
            ClearanceStepStatus.NOT_APPLICABLE: "marked not needed",
            ClearanceStepStatus.BLOCKED: "blocked",
            ClearanceStepStatus.PENDING: "reopened",
        }[target]
        description = f"{STEP_LABELS[key]} {word} for {shipment.reference}{extra}"
        if target == ClearanceStepStatus.BLOCKED:
            description += f": {note}"
    _record(
        db,
        principal,
        meta,
        "step_updated",
        case,
        description,
        details={"step": key.value, "from": previous.value, "to": target.value},
        notify=("HIGH", "Customs clearance blocked")
        if target == ClearanceStepStatus.BLOCKED
        else ("UPDATE", "Customs release recorded")
        if case.status == ClearanceStatus.RELEASED
        else None,
    )
    db.commit()
    return get_case(db, principal, case.id)


def cancel_case(db: Session, principal: Principal, case_id: uuid.UUID, reason: str, meta) -> ClearanceOut:
    case = _owned(db, principal, case_id, for_update=True)
    if case.status != ClearanceStatus.IN_PROGRESS:
        raise AppError(409, "clearance_closed", "Only a clearance in progress can be cancelled.")
    case.status = ClearanceStatus.CANCELLED
    case.closed_at = now()
    case.cancel_reason = reason
    shipment = shipment_service.get_owned(db, principal, case.shipment_id, for_update=True)
    _set_clearance_stage(
        db,
        principal,
        shipment,
        MilestoneStatus.PENDING,
        f"Clearance {case.reference} cancelled: {reason}",
        None,
    )
    _record(db, principal, meta, "cancelled", case, f"Clearance {case.reference} cancelled")
    db.commit()
    return get_case(db, principal, case.id)
