"""Shipment tracking: one shipment per import request, an append-only event history, and a
timeline that also reads the C&F agent's clearance stages (never copied into events).

Access (anything else is 404, never 403):
- the importer who owns the request reads everything and reports DELIVERED;
- the exporter whose link is CONFIRMED edits shipment details and reports BOOKED, DEPARTED,
  IN_TRANSIT and OTHER;
- the C&F agent of an ACCEPTED or COMPLETED assignment reports ARRIVED_AT_PORT, RELEASED and
  OTHER; clearance itself goes through the existing clearance workflow.
Party-reported events are never verified; OFFICIAL is reserved for a TrackingProvider.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AssignmentStatus,
    ClearanceStatusUpdate,
    CnfAssignment,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    ImportRequestStatus,
    Role,
    Shipment,
    ShipmentEvent,
    ShipmentEventSource,
    ShipmentMilestone,
    TradeDocument,
    User,
)
from app.models.enums import ACTIVE_ASSIGNMENT_STATUSES
from app.schemas.common import (
    CLEARANCE_REPORTED_BY_AGENT,
    CLEARANCE_STAGE_LABELS,
    NO_TRACKING_SOURCE,
    PORT_LABELS,
    SHIPMENT_MILESTONE_LABELS,
    SHIPMENT_SOURCE_LABELS,
    TRADE_DOCUMENT_LABELS,
    shipment_milestone,
)
from app.schemas.shipment import (
    ShipmentAgentOut,
    ShipmentDetailOut,
    ShipmentEventIn,
    ShipmentIn,
    ShipmentOut,
    ShipmentPermissions,
    ShipmentRequestOut,
    ShipmentSummaryOut,
    ShipmentTimelineItem,
    TimelineDocumentOut,
    TrackingSourceOut,
)
from app.services import activity_service, audit_service, notification_service, trade_service
from app.services.pdf_report import Report, render
from app.services.tracking import get_tracking_provider

AGENT_ACCESS = (AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED)

MILESTONES_BY_ROLE: dict[Role, tuple[ShipmentMilestone, ...]] = {
    Role.EXPORTER: (
        ShipmentMilestone.BOOKED,
        ShipmentMilestone.DEPARTED,
        ShipmentMilestone.IN_TRANSIT,
        ShipmentMilestone.OTHER,
    ),
    Role.CNF_AGENT: (
        ShipmentMilestone.ARRIVED_AT_PORT,
        ShipmentMilestone.RELEASED,
        ShipmentMilestone.OTHER,
    ),
    Role.IMPORTER: (ShipmentMilestone.DELIVERED,),
}
SOURCE_BY_ROLE = {
    Role.IMPORTER: ShipmentEventSource.IMPORTER,
    Role.EXPORTER: ShipmentEventSource.EXPORTER,
    Role.CNF_AGENT: ShipmentEventSource.CNF_AGENT,
}
# Recorded once per shipment; later corrections use OTHER with a note.
ONCE = (ShipmentMilestone.DELIVERED,)


def _not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "Shipment not found.")


@dataclass
class Access:
    user: User
    request: ImportRequest
    # The request's live assignment (awaiting, accepted or completed), if any.
    assignment: CnfAssignment | None
    exporter_company: str | None
    exporter_confirmed: bool


async def _live_assignment(db: AsyncSession, request_id: uuid.UUID) -> CnfAssignment | None:
    return await db.scalar(
        select(CnfAssignment).where(
            CnfAssignment.import_request_id == request_id,
            CnfAssignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES),
        )
    )


async def _confirmed_link(db: AsyncSession, request_id: uuid.UUID) -> ImportRequestExporter | None:
    return await db.scalar(
        select(ImportRequestExporter).where(
            ImportRequestExporter.import_request_id == request_id,
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
        )
    )


async def access(
    db: AsyncSession, user: User, request_id: uuid.UUID, *, for_update: bool = False
) -> Access:
    stmt = select(ImportRequest).where(ImportRequest.id == request_id)
    if for_update:
        stmt = stmt.with_for_update()
    request = await db.scalar(stmt)
    if request is None:
        raise _not_found()
    link = await _confirmed_link(db, request.id)
    assignment = await _live_assignment(db, request.id)
    allowed = (
        (user.role is Role.IMPORTER and request.importer_id == user.id)
        or (user.role is Role.EXPORTER and link is not None and link.exporter_id == user.id)
        or (
            user.role is Role.CNF_AGENT
            and assignment is not None
            and assignment.agent_id == user.id
            and assignment.status in AGENT_ACCESS
        )
    )
    if not allowed:
        raise _not_found()
    company = link.exporter_company if link else request.exporter_name
    return Access(user, request, assignment, company, link is not None)


# ---- output -------------------------------------------------------------------------------


def _request_out(
    request: ImportRequest, exporter_company: str | None, confirmed: bool
) -> ShipmentRequestOut:
    return ShipmentRequestOut(
        id=request.id,
        reference=request.reference,
        title=request.title,
        hs_code=request.hs_code,
        origin_country=request.origin_country,
        port_of_entry=PORT_LABELS[request.port_of_entry],
        importer_company=request.importer_company,
        exporter_company=exporter_company,
        exporter_confirmed=confirmed,
        status=request.status,
    )


def shipment_out(shipment: Shipment) -> ShipmentOut:
    return ShipmentOut(
        id=shipment.id,
        carrier=shipment.carrier,
        bill_of_lading_number=shipment.bill_of_lading_number,
        vessel_name=shipment.vessel_name,
        voyage_number=shipment.voyage_number,
        container_numbers=list(shipment.container_numbers or []),
        port_of_loading=shipment.port_of_loading,
        port_of_discharge=shipment.port_of_discharge,
        etd=shipment.etd,
        atd=shipment.atd,
        eta=shipment.eta,
        ata=shipment.ata,
        created_at=shipment.created_at,
        updated_at=shipment.updated_at,
    )


async def _shipment(db: AsyncSession, request_id: uuid.UUID) -> Shipment | None:
    return await db.scalar(select(Shipment).where(Shipment.import_request_id == request_id))


async def _agent_out(db: AsyncSession, assignment: CnfAssignment) -> ShipmentAgentOut:
    from app.services import assignment_service

    profile = await assignment_service.agent_profile(db, assignment.agent_id)
    return ShipmentAgentOut(
        assignment_id=assignment.id,
        agent_id=assignment.agent_id,
        company=assignment.agent_company,
        status=assignment.status.value,
        customs_station=profile.customs_station if profile else None,
        city=profile.city if profile else None,
        district=profile.district if profile else None,
        licence_valid=profile.licence_valid if profile else None,
        accepted_at=assignment.accepted_at,
    )


def _sees_clearance(acc: Access) -> bool:
    """Clearance stages are between the importer and their agent."""
    return acc.user.role in (Role.IMPORTER, Role.CNF_AGENT) and acc.assignment is not None


async def timeline(
    db: AsyncSession, acc: Access, shipment: Shipment | None
) -> list[ShipmentTimelineItem]:
    items: list[ShipmentTimelineItem] = []
    if shipment is not None:
        rows = await db.execute(
            select(ShipmentEvent, TradeDocument.document_type)
            .outerjoin(TradeDocument, TradeDocument.id == ShipmentEvent.document_id)
            .where(ShipmentEvent.shipment_id == shipment.id)
        )
        for event, document_type in rows:
            document = (
                TimelineDocumentOut(
                    id=event.document_id, label=TRADE_DOCUMENT_LABELS[document_type]
                )
                if event.document_id and document_type is not None
                else None
            )
            items.append(
                ShipmentTimelineItem(
                    id=event.id,
                    at=event.occurred_at,
                    kind="shipment_event",
                    milestone=event.milestone.value,
                    title=SHIPMENT_MILESTONE_LABELS[event.milestone],
                    note=event.note,
                    reporter=event.reporter_company,
                    reported_by_label=(
                        "Reported by you"
                        if event.reported_by == acc.user.id
                        else SHIPMENT_SOURCE_LABELS[event.source]
                    ),
                    source=event.source.value,
                    verified=event.verified,
                    document=document,
                )
            )
    if _sees_clearance(acc) and acc.assignment is not None:
        updates = await db.scalars(
            select(ClearanceStatusUpdate).where(
                ClearanceStatusUpdate.assignment_id == acc.assignment.id
            )
        )
        label = (
            CLEARANCE_REPORTED_BY_AGENT
            if acc.user.role is Role.IMPORTER
            else "Recorded by you in the clearance workflow"
        )
        for update in updates:
            items.append(
                ShipmentTimelineItem(
                    id=update.id,
                    at=update.created_at,
                    kind="clearance",
                    milestone=ShipmentMilestone.CUSTOMS_CLEARANCE.value,
                    title=CLEARANCE_STAGE_LABELS[update.stage],
                    note=update.note or None,
                    reporter=acc.assignment.agent_company,
                    reported_by_label=label,
                    source=ShipmentEventSource.CNF_AGENT.value,
                    verified=False,
                )
            )
    return sorted(items, key=lambda i: (i.at, i.kind))


def _tracking() -> TrackingSourceOut:
    provider = get_tracking_provider()
    if not provider.connected:
        return TrackingSourceOut(connected=False, provider=None, message=NO_TRACKING_SOURCE)
    return TrackingSourceOut(
        connected=True, provider=provider.name, message=f"Official updates from {provider.name}."
    )


def _permissions(acc: Access) -> ShipmentPermissions:
    if acc.request.status is ImportRequestStatus.CANCELLED:
        return ShipmentPermissions(can_edit_details=False, milestones=[])
    role = acc.user.role
    allowed = MILESTONES_BY_ROLE.get(role, ())
    if role is Role.CNF_AGENT and (
        acc.assignment is None or acc.assignment.agent_id != acc.user.id
    ):
        allowed = ()
    return ShipmentPermissions(
        can_edit_details=role is Role.EXPORTER,
        milestones=[SHIPMENT_MILESTONE_LABELS[m] for m in allowed],
    )


async def detail(db: AsyncSession, acc: Access) -> ShipmentDetailOut:
    shipment = await _shipment(db, acc.request.id)
    show_agent = acc.assignment is not None and acc.user.role in (Role.IMPORTER, Role.CNF_AGENT)
    return ShipmentDetailOut(
        request=_request_out(acc.request, acc.exporter_company, acc.exporter_confirmed),
        shipment=shipment_out(shipment) if shipment else None,
        agent=await _agent_out(db, acc.assignment) if show_agent and acc.assignment else None,
        timeline=await timeline(db, acc, shipment),
        tracking=_tracking(),
        permissions=_permissions(acc),
        viewer_role=acc.user.role.value,
    )


async def list_for(db: AsyncSession, user: User) -> list[ShipmentSummaryOut]:
    """Import requests the caller may track (cancelled ones left out), newest first."""
    stmt = select(ImportRequest).where(ImportRequest.status != ImportRequestStatus.CANCELLED)
    if user.role is Role.IMPORTER:
        stmt = stmt.where(ImportRequest.importer_id == user.id)
    elif user.role is Role.EXPORTER:
        stmt = stmt.join(
            ImportRequestExporter, ImportRequestExporter.import_request_id == ImportRequest.id
        ).where(
            ImportRequestExporter.exporter_id == user.id,
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
        )
    elif user.role is Role.CNF_AGENT:
        stmt = stmt.join(CnfAssignment, CnfAssignment.import_request_id == ImportRequest.id).where(
            CnfAssignment.agent_id == user.id, CnfAssignment.status.in_(AGENT_ACCESS)
        )
    else:
        return []
    requests = list(await db.scalars(stmt.order_by(ImportRequest.created_at.desc()).limit(200)))
    if not requests:
        return []
    ids = [r.id for r in requests]
    shipments = {
        s.import_request_id: s
        for s in await db.scalars(select(Shipment).where(Shipment.import_request_id.in_(ids)))
    }
    links = {
        link.import_request_id: link.exporter_company
        for link in await db.scalars(
            select(ImportRequestExporter).where(
                ImportRequestExporter.import_request_id.in_(ids),
                ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
            )
        )
    }
    agents = {
        a.import_request_id: a.agent_company
        for a in await db.scalars(
            select(CnfAssignment).where(
                CnfAssignment.import_request_id.in_(ids),
                CnfAssignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES),
            )
        )
    }
    latest: dict[uuid.UUID, ShipmentEvent] = {}
    shipment_ids = [s.id for s in shipments.values()]
    if shipment_ids:
        ranked = (
            select(
                ShipmentEvent,
                func.row_number()
                .over(
                    partition_by=ShipmentEvent.shipment_id,
                    order_by=(ShipmentEvent.occurred_at.desc(), ShipmentEvent.created_at.desc()),
                )
                .label("rank"),
            )
            .where(ShipmentEvent.shipment_id.in_(shipment_ids))
            .subquery()
        )
        from sqlalchemy.orm import aliased

        event = aliased(ShipmentEvent, ranked)
        for row in await db.scalars(select(event).where(ranked.c.rank == 1)):
            latest[row.shipment_id] = row
    out: list[ShipmentSummaryOut] = []
    for r in requests:
        shipment = shipments.get(r.id)
        last = latest.get(shipment.id) if shipment else None
        out.append(
            ShipmentSummaryOut(
                request=_request_out(r, links.get(r.id) or r.exporter_name, r.id in links),
                shipment=shipment_out(shipment) if shipment else None,
                latest_milestone=SHIPMENT_MILESTONE_LABELS[last.milestone] if last else None,
                latest_at=last.occurred_at if last else None,
                agent_company=agents.get(r.id) if user.role is not Role.EXPORTER else None,
            )
        )
    return out


# ---- changes --------------------------------------------------------------------------------


def _open(acc: Access) -> None:
    if acc.request.status is ImportRequestStatus.CANCELLED:
        raise AppError(409, "IMPORT_REQUEST_CLOSED", "This import request was cancelled.")


async def _get_or_create(db: AsyncSession, request_id: uuid.UUID) -> Shipment:
    """Race-safe: the unique key on import_request_id makes concurrent creates converge."""
    await db.execute(
        insert(Shipment)
        .values(id=uuid.uuid4(), import_request_id=request_id, container_numbers=[])
        .on_conflict_do_nothing(index_elements=["import_request_id"])
    )
    shipment = await db.scalar(
        select(Shipment)
        .where(Shipment.import_request_id == request_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if shipment is None:  # pragma: no cover - inserted above
        raise RuntimeError("shipment is missing")
    return shipment


def _others(acc: Access, link_exporter: uuid.UUID | None) -> list[uuid.UUID]:
    ids = [acc.request.importer_id]
    if link_exporter:
        ids.append(link_exporter)
    if acc.assignment is not None and acc.assignment.status in AGENT_ACCESS:
        ids.append(acc.assignment.agent_id)
    return [i for i in ids if i != acc.user.id]


async def save_details(
    db: AsyncSession, user: User, request_id: uuid.UUID, data: ShipmentIn, ip: str | None
) -> ShipmentDetailOut:
    acc = await access(db, user, request_id, for_update=True)
    if user.role is not Role.EXPORTER:
        raise AppError(403, "FORBIDDEN", "Only the confirmed exporter can edit shipment details.")
    _open(acc)
    shipment = await _get_or_create(db, acc.request.id)
    changes = data.model_dump()
    changed = sorted(k for k, v in changes.items() if getattr(shipment, k) != v)
    for key, value in changes.items():
        setattr(shipment, key, value)
    shipment.updated_by = user.id
    shipment.updated_at = now_utc()
    await db.flush()
    audit_service.record(
        db,
        "trade.shipment_updated",
        actor_id=user.id,
        target_user_id=acc.request.importer_id,
        ip=ip,
        entity_type="shipment",
        entity_id=shipment.id,
        details={"import_request": acc.request.reference, "fields": changed},
    )
    if changed:
        await notification_service.notify(
            db,
            _others(acc, user.id),
            "shipment_update",
            f"{acc.request.reference}: shipment details updated",
            f"{acc.exporter_company or 'The exporter'} updated the shipment details.",
            link={"page": "Shipments", "id": str(acc.request.id)},
            entity_type="shipment",
            entity_id=shipment.id,
            event_key=f"details:{shipment.updated_at.isoformat()}",
        )
    return await detail(db, acc)


async def report_event(
    db: AsyncSession, user: User, request_id: uuid.UUID, data: ShipmentEventIn, ip: str | None
) -> ShipmentDetailOut:
    acc = await access(db, user, request_id, for_update=True)
    _open(acc)
    milestone = shipment_milestone(data.milestone)
    if milestone is None:
        message = "Choose a milestone from the list."
        raise AppError(422, "VALIDATION_ERROR", message, {"milestone": message})
    if milestone not in MILESTONES_BY_ROLE.get(user.role, ()):
        if milestone is ShipmentMilestone.CUSTOMS_CLEARANCE:
            message = "Customs clearance is recorded by the C&F agent in the clearance workflow."
        else:
            message = "Your role can't report this milestone."
        raise AppError(403, "MILESTONE_NOT_ALLOWED", message, {"milestone": message})
    if data.occurred_at > now_utc() + timedelta(minutes=5):
        message = "The time can't be in the future."
        raise AppError(422, "VALIDATION_ERROR", message, {"occurred_at": message})
    if data.document_id is not None:
        try:
            document, owner = await trade_service.readable_document(db, user, data.document_id)
        except AppError:
            document, owner = None, None
        if document is None or owner is None or owner.id != acc.request.id or document.removed_at:
            message = "Attach a document from this import request's Document Center."
            raise AppError(422, "VALIDATION_ERROR", message, {"document_id": message})
    shipment = await _get_or_create(db, acc.request.id)
    if milestone in ONCE:
        already = await db.scalar(
            select(ShipmentEvent.id).where(
                ShipmentEvent.shipment_id == shipment.id, ShipmentEvent.milestone == milestone
            )
        )
        if already is not None:
            raise AppError(
                409,
                "ALREADY_REPORTED",
                "This milestone has already been reported for the shipment.",
            )
    company = await trade_service.company_of(db, user)
    event = ShipmentEvent(
        shipment_id=shipment.id,
        milestone=milestone,
        occurred_at=data.occurred_at,
        note=data.note or None,
        document_id=data.document_id,
        source=SOURCE_BY_ROLE[user.role],
        reported_by=user.id,
        reporter_company=company,
        verified=False,  # never set from a party report
    )
    db.add(event)
    # Actual times follow the first report of the matching milestone.
    if milestone is ShipmentMilestone.DEPARTED and shipment.atd is None:
        shipment.atd = data.occurred_at
    if milestone is ShipmentMilestone.ARRIVED_AT_PORT and shipment.ata is None:
        shipment.ata = data.occurred_at
    await db.flush()
    audit_service.record(
        db,
        "trade.shipment_event_reported",
        actor_id=user.id,
        target_user_id=acc.request.importer_id,
        ip=ip,
        entity_type="shipment",
        entity_id=shipment.id,
        details={
            "import_request": acc.request.reference,
            "milestone": milestone.value,
            "source": event.source.value,
        },
    )
    link = await _confirmed_link(db, acc.request.id)
    label = SHIPMENT_MILESTONE_LABELS[milestone]
    await notification_service.notify(
        db,
        _others(acc, link.exporter_id if link else None),
        "shipment_update",
        f"{acc.request.reference}: {label}",
        f"Reported by {company}." + (f" {data.note}" if data.note else ""),
        link={"page": "Shipments", "id": str(acc.request.id)},
        entity_type="shipment",
        entity_id=shipment.id,
        event_key=str(event.id),
    )
    if milestone in (ShipmentMilestone.DEPARTED, ShipmentMilestone.ARRIVED_AT_PORT):
        departed = milestone is ShipmentMilestone.DEPARTED
        activity_service.record(
            db,
            [acc.request.importer_id] + ([link.exporter_id] if link else []),
            "shipment_dispatched" if departed else "shipment_arrived",
            "Shipment dispatched" if departed else "Shipment arrived",
            f"{acc.request.title}: {label.lower()} (reported by {company}).",
            reference=acc.request.reference,
            status="In transit" if departed else "Arrived",
            link={"page": "Shipments", "id": str(acc.request.id)},
            entity_type="shipment",
            entity_id=shipment.id,
        )
    return await detail(db, acc)


# ---- report ---------------------------------------------------------------------------------


def _when(value: object) -> str:
    from datetime import datetime

    if isinstance(value, datetime):
        return value.strftime("%d %b %Y %H:%M UTC")
    return "Not provided"


async def report_pdf(
    db: AsyncSession, user: User, request_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str]:
    acc = await access(db, user, request_id)
    data = await detail(db, acc)
    r, s = data.request, data.shipment
    report = Report(f"Shipment report - {r.reference}")
    report.small(
        f"Generated {_when(now_utc())} by Tradexa for {await trade_service.company_of(db, user)}."
    )
    report.heading("Import request")
    report.field("Reference", r.reference)
    report.field("Goods", r.title + (f" (HS {r.hs_code})" if r.hs_code else ""))
    report.field("Importer", r.importer_company)
    report.field("Exporter", r.exporter_company)
    report.field("Origin", r.origin_country)
    report.field("Port of entry", r.port_of_entry)
    report.heading("Shipment details")
    if s is None:
        report.text("The exporter has not entered shipment details yet.")
    else:
        report.field("Carrier", s.carrier)
        report.field("Bill of lading", s.bill_of_lading_number)
        report.field(
            "Vessel / voyage", " / ".join(x for x in (s.vessel_name, s.voyage_number) if x)
        )
        report.field("Containers", ", ".join(s.container_numbers))
        report.field("Port of loading", s.port_of_loading)
        report.field("Port of discharge", s.port_of_discharge)
        report.field("ETD (estimated departure)", _when(s.etd))
        report.field("ATD (actual departure)", _when(s.atd))
        report.field("ETA (estimated arrival)", _when(s.eta))
        report.field("ATA (actual arrival)", _when(s.ata))
    if data.agent:
        report.heading("Assigned C&F agent")
        report.field("Agency", data.agent.company)
        report.field("Customs station", data.agent.customs_station)
    report.heading("Timeline")
    if not data.timeline:
        report.text("No milestones have been reported yet.")
    for item in data.timeline:
        status = "verified" if item.verified else "party-reported, not verified"
        who = f"{item.reported_by_label}" + (f" ({item.reporter})" if item.reporter else "")
        report.text(f"{_when(item.at)}  {item.title}")
        report.text(f"    {who}; {status}")
        if item.note:
            report.text(f"    Note: {item.note}")
    report.heading("About this report")
    report.small(data.tracking.message)
    report.small(
        "Milestones are reported by the parties to this trade and are not verified by a carrier "
        "or by Bangladesh Customs. This report is not an official Customs document."
    )
    audit_service.record(
        db,
        "trade.shipment_report_downloaded",
        actor_id=user.id,
        target_user_id=acc.request.importer_id,
        ip=ip,
        entity_type="import_request",
        entity_id=acc.request.id,
        details={"reader_role": user.role.value},
    )
    return render(report), f"shipment-report-{r.reference}.pdf"
