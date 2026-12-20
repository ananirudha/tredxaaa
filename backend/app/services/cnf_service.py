"""C&F agent workspace: overview, clearance cases, clients and Document Review.

A clearance case is the agent's existing CnfAssignment for an import request: nothing is
copied into new case records. Its status is derived from the assignment, the importer's
documents, the Bill of Entry drafts and the clearance stages already recorded.

Access: an agent sees only its own assignments. Documents are the importer's documents of an
accepted/completed assignment (as before) plus exporter documents explicitly shared with the
agent. Reviews may be written only while the assignment is ACCEPTED.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import (
    AssignmentStatus,
    BillOfEntryDraft,
    BusinessApplication,
    ClearanceStage,
    ClearanceStatusUpdate,
    CnfAssignment,
    Conversation,
    ConversationKind,
    DocumentParty,
    DocumentReview,
    DocumentReviewStatus,
    DocumentShare,
    DocumentVerification,
    DraftKind,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    Role,
    ShareStatus,
    Shipment,
    ShipmentEvent,
    ShipmentMilestone,
    TradeDocument,
    TradeDocumentVersion,
    User,
)
from app.schemas.cnf import (
    CASE_STATUS_LABELS,
    REVIEW_STATUS_LABELS,
    CaseDraft,
    CaseOrder,
    CaseOut,
    CasePage,
    CaseParty,
    CaseShipment,
    ClientContact,
    ClientDetailOut,
    ClientOut,
    CnfActivity,
    CnfOverviewOut,
    CnfTask,
    OverviewStats,
    ReviewDocumentOut,
    ReviewIn,
    ReviewOut,
    ReviewVersionOut,
    ReviewWorkspaceOut,
)
from app.schemas.common import (
    CLEARANCE_STAGE_LABELS,
    DOCUMENT_CATEGORY_LABELS,
    PORT_LABELS,
    TRADE_DOCUMENT_LABELS,
)
from app.services import audit_service, business_service, notification_service
from app.services.exporter_document_service import effective_share_status, verification_out

AGENT_ACCESS = (AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED)
_STAGE_ORDER = list(ClearanceStage)
_STAGE_TO_STATUS = {
    ClearanceStage.BOE_SUBMITTED: "SUBMITTED_TO_CUSTOMS",
    ClearanceStage.ASSESSMENT_RECEIVED: "CUSTOMS_ASSESSMENT",
    ClearanceStage.DUTIES_PAID: "DUTY_PAYMENT",
    ClearanceStage.PHYSICAL_INSPECTION: "INSPECTION",
    ClearanceStage.RELEASE_ORDER_ISSUED: "CARGO_RELEASED",
    ClearanceStage.GATE_PASS_ISSUED: "CARGO_RELEASED",
}
_IN_CUSTOMS = {"SUBMITTED_TO_CUSTOMS", "CUSTOMS_ASSESSMENT", "DUTY_PAYMENT", "INSPECTION"}


def _not_found(what: str = "Clearance case") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def require_agent(user: User) -> None:
    if user.role is not Role.CNF_AGENT:
        raise AppError(403, "FORBIDDEN", "This workspace is for C&F agents.")


@dataclass
class _Facts:
    """Everything a case summary needs, loaded in batches for all the agent's assignments."""

    requests: dict[uuid.UUID, ImportRequest] = field(default_factory=dict)
    exporters: dict[uuid.UUID, str] = field(default_factory=dict)
    countries: dict[uuid.UUID, str | None] = field(default_factory=dict)
    shipments: dict[uuid.UUID, Shipment] = field(default_factory=dict)
    milestones: dict[uuid.UUID, set[ShipmentMilestone]] = field(default_factory=dict)
    stages: dict[uuid.UUID, list[ClearanceStatusUpdate]] = field(default_factory=dict)
    drafts: dict[uuid.UUID, BillOfEntryDraft] = field(default_factory=dict)
    # import request id -> current version ids of the importer's documents
    importer_versions: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    # import request id -> version ids shared with the agent (live)
    shared_versions: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    # version id -> latest review status by this agent
    reviews: dict[uuid.UUID, DocumentReviewStatus] = field(default_factory=dict)
    conversations: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)


async def _assignments(db: AsyncSession, agent: User) -> list[CnfAssignment]:
    return list(
        await db.scalars(
            select(CnfAssignment)
            .where(CnfAssignment.agent_id == agent.id)
            .order_by(CnfAssignment.authorized_at.desc())
            .limit(1000)
        )
    )


async def _facts(db: AsyncSession, agent: User, assignments: list[CnfAssignment]) -> _Facts:
    facts = _Facts()
    if not assignments:
        return facts
    request_ids = {a.import_request_id for a in assignments}
    assignment_ids = {a.id for a in assignments}
    facts.requests = {
        r.id: r
        for r in await db.scalars(select(ImportRequest).where(ImportRequest.id.in_(request_ids)))
    }
    for request_id, company, name in await db.execute(
        select(
            ImportRequestExporter.import_request_id,
            BusinessApplication.company_name,
            User.company_name,
        )
        .join(User, User.id == ImportRequestExporter.exporter_id)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .where(
            ImportRequestExporter.import_request_id.in_(request_ids),
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
        )
    ):
        facts.exporters[request_id] = company or name or "Exporter"
    for user_id, country in await db.execute(
        select(BusinessApplication.user_id, BusinessApplication.country).where(
            BusinessApplication.user_id.in_({a.importer_id for a in assignments})
        )
    ):
        facts.countries[user_id] = country
    facts.shipments = {
        s.import_request_id: s
        for s in await db.scalars(
            select(Shipment).where(Shipment.import_request_id.in_(request_ids))
        )
    }
    by_shipment = {s.id: rid for rid, s in facts.shipments.items()}
    if by_shipment:
        for shipment_id, milestone in await db.execute(
            select(ShipmentEvent.shipment_id, ShipmentEvent.milestone).where(
                ShipmentEvent.shipment_id.in_(by_shipment)
            )
        ):
            facts.milestones.setdefault(by_shipment[shipment_id], set()).add(milestone)
    for update in await db.scalars(
        select(ClearanceStatusUpdate)
        .where(ClearanceStatusUpdate.assignment_id.in_(assignment_ids))
        .order_by(ClearanceStatusUpdate.created_at)
    ):
        facts.stages.setdefault(update.assignment_id, []).append(update)
    for draft in await db.scalars(
        select(BillOfEntryDraft)
        .where(BillOfEntryDraft.assignment_id.in_(assignment_ids))
        .order_by(BillOfEntryDraft.version)
    ):
        facts.drafts[draft.assignment_id] = draft  # the last one wins
    for request_id, version_id in await db.execute(
        select(TradeDocument.import_request_id, TradeDocument.current_version_id).where(
            TradeDocument.import_request_id.in_(request_ids),
            TradeDocument.party == DocumentParty.IMPORTER,
            TradeDocument.removed_at.is_(None),
            TradeDocument.current_version_id.is_not(None),
        )
    ):
        if version_id is not None:
            facts.importer_versions.setdefault(request_id, []).append(version_id)
    for share in await db.scalars(
        select(DocumentShare).where(
            DocumentShare.recipient_id == agent.id,
            DocumentShare.import_request_id.in_(request_ids),
            DocumentShare.version_id.is_not(None),
            DocumentShare.status != ShareStatus.REVOKED,
        )
    ):
        if share.version_id is not None and effective_share_status(share) != "EXPIRED":
            facts.shared_versions.setdefault(share.import_request_id, []).append(share.version_id)
    for review in await db.scalars(
        select(DocumentReview)
        .where(DocumentReview.assignment_id.in_(assignment_ids))
        .order_by(DocumentReview.created_at)
    ):
        facts.reviews[review.version_id] = review.status
    for conversation_id, assignment_id in await db.execute(
        select(Conversation.id, Conversation.assignment_id).where(
            Conversation.kind == ConversationKind.ASSIGNMENT,
            Conversation.assignment_id.in_(assignment_ids),
        )
    ):
        if assignment_id is not None:
            facts.conversations[assignment_id] = conversation_id
    return facts


def _case_status(a: CnfAssignment, facts: _Facts) -> str:
    if a.status in (AssignmentStatus.DECLINED, AssignmentStatus.CANCELLED):
        return "CLOSED"
    if a.status is AssignmentStatus.AWAITING_ACCEPTANCE:
        return "AWAITING_ACCEPTANCE"
    if a.status is AssignmentStatus.COMPLETED:
        return "COMPLETED"
    stages = facts.stages.get(a.id, [])
    if stages:
        furthest = max(stages, key=lambda u: _STAGE_ORDER.index(u.stage))
        return _STAGE_TO_STATUS[furthest.stage]
    draft = facts.drafts.get(a.id)
    if draft is not None:
        return "CNF_REVIEW" if draft.kind is DraftKind.FINALIZED else "BOE_PREPARATION"
    if facts.importer_versions.get(a.import_request_id) or facts.shared_versions.get(
        a.import_request_id
    ):
        return "DOCUMENT_REVIEW"
    return "AWAITING_DOCUMENTS"


def _case_out(a: CnfAssignment, facts: _Facts) -> CaseOut:
    request = facts.requests[a.import_request_id]
    status = _case_status(a, facts)
    versions = facts.importer_versions.get(request.id, []) + facts.shared_versions.get(
        request.id, []
    )
    pending = (
        sum(1 for v in versions if v not in facts.reviews)
        if a.status is AssignmentStatus.ACCEPTED
        else 0
    )
    corrections = sum(
        1 for v in versions if facts.reviews.get(v) is DocumentReviewStatus.CORRECTION_REQUIRED
    )
    shipment = facts.shipments.get(request.id)
    milestones = facts.milestones.get(request.id, set())
    draft = facts.drafts.get(a.id)
    stages = facts.stages.get(a.id, [])
    released = status in ("CARGO_RELEASED", "COMPLETED") or ShipmentMilestone.RELEASED in milestones
    return CaseOut(
        assignment_id=a.id,
        assignment_status=a.status.value,
        case_status=status,
        case_status_label=(
            ("Declined" if a.status is AssignmentStatus.DECLINED else "Cancelled")
            if status == "CLOSED"
            else CASE_STATUS_LABELS[status]
        ),
        order=CaseOrder(
            id=request.id,
            reference=request.reference,
            title=request.title,
            hs_code=request.hs_code,
            quantity=str(request.quantity) if request.quantity is not None else None,
            unit=request.unit,
            origin_country=request.origin_country,
            port_of_entry=PORT_LABELS[request.port_of_entry],
            status=request.status.value,
        ),
        importer=CaseParty(
            id=a.importer_id, company=a.importer_company, country=facts.countries.get(a.importer_id)
        ),
        exporter_company=facts.exporters.get(request.id) or request.exporter_name,
        shipment=CaseShipment(
            carrier=shipment.carrier,
            bill_of_lading_number=shipment.bill_of_lading_number,
            vessel_name=shipment.vessel_name,
            voyage_number=shipment.voyage_number,
            port_of_loading=shipment.port_of_loading,
            port_of_discharge=shipment.port_of_discharge,
            etd=shipment.etd,
            atd=shipment.atd,
            eta=shipment.eta,
            ata=shipment.ata,
            released=released,
            delivered=ShipmentMilestone.DELIVERED in milestones,
        )
        if shipment
        else None,
        document_count=len(facts.importer_versions.get(request.id, [])),
        shared_with_me_count=len(facts.shared_versions.get(request.id, [])),
        pending_reviews=pending,
        corrections_open=corrections,
        draft=CaseDraft(
            version=draft.version,
            kind=draft.kind.value,
            finalized=draft.kind is DraftKind.FINALIZED,
            missing_count=len(draft.missing_information or []),
            created_at=draft.created_at,
        )
        if draft
        else None,
        last_stage=CLEARANCE_STAGE_LABELS[stages[-1].stage] if stages else None,
        conversation_id=facts.conversations.get(a.id),
        authorized_at=a.authorized_at,
        accepted_at=a.accepted_at,
        completed_at=a.completed_at,
        closed_reason=a.decline_reason or a.cancel_reason,
    )


async def cases(
    db: AsyncSession,
    agent: User,
    *,
    q: str | None = None,
    status: str | None = None,
    importer_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    size: int = 20,
) -> CasePage:
    require_agent(agent)
    assignments = await _assignments(db, agent)
    facts = await _facts(db, agent, assignments)
    everything = [_case_out(a, facts) for a in assignments]
    counts: dict[str, int] = {}
    for c in everything:
        counts[c.case_status] = counts.get(c.case_status, 0) + 1
    rows = everything
    if importer_id is not None:
        rows = [c for c in rows if c.importer.id == importer_id]
    if status:
        wanted = set(status.split(","))
        groups = {
            "ACTIVE": {
                s
                for s in CASE_STATUS_LABELS
                if s not in ("AWAITING_ACCEPTANCE", "COMPLETED", "CLOSED")
            },
            "IN_CUSTOMS": _IN_CUSTOMS,
            "RELEASED": {"CARGO_RELEASED", "COMPLETED"},
        }
        expanded: set[str] = set()
        for w in wanted:
            expanded |= groups.get(w, {w})
        if "PENDING_REVIEW" in wanted:
            rows = [c for c in rows if c.pending_reviews > 0]
        elif "DRAFT_REVIEW" in wanted:
            rows = [
                c
                for c in rows
                if c.draft and not c.draft.finalized and c.assignment_status == "ACCEPTED"
            ]
        else:
            rows = [c for c in rows if c.case_status in expanded]
    if date_from:
        start = datetime.combine(date_from, time.min).astimezone()
        rows = [c for c in rows if c.authorized_at >= start]
    if date_to:
        end = datetime.combine(date_to, time.max).astimezone()
        rows = [c for c in rows if c.authorized_at <= end]
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            c
            for c in rows
            if needle
            in " ".join(
                filter(
                    None,
                    [
                        c.order.reference,
                        c.order.title,
                        c.order.hs_code,
                        c.importer.company,
                        c.exporter_company,
                        c.shipment.bill_of_lading_number if c.shipment else None,
                    ],
                )
            ).lower()
        ]
    total = len(rows)
    start_index = (page - 1) * size
    return CasePage(
        items=rows[start_index : start_index + size],
        total=total,
        page=page,
        size=size,
        counts=counts,
    )


async def case(db: AsyncSession, agent: User, assignment_id: uuid.UUID) -> CaseOut:
    require_agent(agent)
    assignment = await db.get(CnfAssignment, assignment_id)
    if assignment is None or assignment.agent_id != agent.id:
        raise _not_found()
    facts = await _facts(db, agent, [assignment])
    return _case_out(assignment, facts)


async def overview(db: AsyncSession, agent: User) -> CnfOverviewOut:
    require_agent(agent)
    assignments = await _assignments(db, agent)
    facts = await _facts(db, agent, assignments)
    all_cases = [_case_out(a, facts) for a in assignments]
    live = [c for c in all_cases if c.case_status != "CLOSED"]
    stats = OverviewStats(
        clients=len({c.importer.id for c in live}),
        active_cases=sum(1 for c in live if c.assignment_status == "ACCEPTED"),
        awaiting_acceptance=sum(1 for c in live if c.case_status == "AWAITING_ACCEPTANCE"),
        pending_document_reviews=sum(c.pending_reviews for c in live),
        drafts_awaiting_review=sum(
            1
            for c in live
            if c.assignment_status == "ACCEPTED" and c.draft is not None and not c.draft.finalized
        ),
        awaiting_customs_clearance=sum(
            1
            for c in live
            if c.case_status in _IN_CUSTOMS
            or (
                c.assignment_status == "ACCEPTED"
                and c.shipment is not None
                and c.shipment.ata is not None
                and not c.shipment.released
            )
        ),
        cleared_released=sum(1 for c in live if c.case_status in ("CARGO_RELEASED", "COMPLETED")),
    )
    tasks: list[CnfTask] = []
    for c in live:
        ref = c.order.reference
        focus = str(c.assignment_id)
        if c.case_status == "AWAITING_ACCEPTANCE":
            tasks.append(
                CnfTask(
                    priority="high",
                    title=f"Respond to {ref}",
                    detail=f"{c.importer.company} asked you to clear {c.order.title}.",
                    page="Clearance",
                    focus_id=focus,
                )
            )
            continue
        if c.assignment_status != "ACCEPTED":
            continue
        if c.pending_reviews:
            tasks.append(
                CnfTask(
                    priority="medium",
                    title=f"Review {c.pending_reviews} document"
                    + ("s" if c.pending_reviews != 1 else ""),
                    detail=f"{ref} · {c.importer.company}",
                    page="Documents",
                    focus_id=focus,
                )
            )
        if c.draft and not c.draft.finalized:
            tasks.append(
                CnfTask(
                    priority="medium",
                    title=f"Review Bill of Entry draft v{c.draft.version}",
                    detail=f"{ref} · {c.draft.missing_count} field(s) still pending",
                    page="Clearance",
                    focus_id=focus,
                )
            )
        elif c.case_status == "DOCUMENT_REVIEW" and c.draft is None:
            tasks.append(
                CnfTask(
                    priority="low",
                    title="Prepare the Bill of Entry draft",
                    detail=f"{ref} · documents are available",
                    page="Clearance",
                    focus_id=focus,
                )
            )
        if c.case_status == "CNF_REVIEW":
            tasks.append(
                CnfTask(
                    priority="medium",
                    title="Record the Customs submission",
                    detail=f"{ref} · BoE finalized, not yet recorded as submitted",
                    page="Clearance",
                    focus_id=focus,
                )
            )
    order = {"high": 0, "medium": 1, "low": 2}
    tasks.sort(key=lambda t: order[t.priority])
    return CnfOverviewOut(
        stats=stats, tasks=tasks[:12], recent_activity=await _activity(db, assignments, facts)
    )


async def _activity(
    db: AsyncSession, assignments: list[CnfAssignment], facts: _Facts
) -> list[CnfActivity]:
    items: list[CnfActivity] = []
    by_id = {a.id: a for a in assignments}
    for a in assignments:
        ref = facts.requests[a.import_request_id].reference
        items.append(
            CnfActivity(
                at=a.authorized_at,
                kind="assignment",
                title=f"{a.importer_company} assigned you {ref}",
                detail="C&F assignment request",
                reference=ref,
                page="Clearance",
                focus_id=str(a.id),
            )
        )
        if a.accepted_at:
            items.append(
                CnfActivity(
                    at=a.accepted_at,
                    kind="assignment",
                    title=f"You accepted {ref}",
                    detail=a.importer_company,
                    reference=ref,
                    page="Clearance",
                    focus_id=str(a.id),
                )
            )
    for assignment_id, updates in facts.stages.items():
        a = by_id[assignment_id]
        ref = facts.requests[a.import_request_id].reference
        for u in updates:
            items.append(
                CnfActivity(
                    at=u.created_at,
                    kind="clearance",
                    title=CLEARANCE_STAGE_LABELS[u.stage],
                    detail=u.note or a.importer_company,
                    reference=ref,
                    page="Clearance",
                    focus_id=str(a.id),
                )
            )
    for assignment_id, draft in facts.drafts.items():
        a = by_id[assignment_id]
        ref = facts.requests[a.import_request_id].reference
        items.append(
            CnfActivity(
                at=draft.created_at,
                kind="boe",
                title=f"Bill of Entry v{draft.version} "
                + f"({draft.kind.value.replace('_', ' ').lower()})",
                detail=a.importer_company,
                reference=ref,
                page="Clearance",
                focus_id=str(a.id),
            )
        )
    accepted = {a.import_request_id: a for a in assignments if a.status in AGENT_ACCESS}
    if accepted:
        for document, version in await db.execute(
            select(TradeDocument, TradeDocumentVersion)
            .join(TradeDocumentVersion, TradeDocumentVersion.document_id == TradeDocument.id)
            .where(
                TradeDocument.import_request_id.in_(accepted),
                TradeDocument.party == DocumentParty.IMPORTER,
            )
            .order_by(TradeDocumentVersion.created_at.desc())
            .limit(20)
        ):
            a = accepted[document.import_request_id]
            ref = facts.requests[a.import_request_id].reference
            items.append(
                CnfActivity(
                    at=version.created_at,
                    kind="document",
                    title=f"{TRADE_DOCUMENT_LABELS[document.document_type]} uploaded "
                    + f"(v{version.version})",
                    detail=a.importer_company,
                    reference=ref,
                    page="Documents",
                    focus_id=str(a.id),
                )
            )
    items.sort(key=lambda i: i.at, reverse=True)
    return items[:12]


# ---- clients -------------------------------------------------------------------------------------


async def _client_rows(
    db: AsyncSession, agent: User
) -> tuple[list[CnfAssignment], _Facts, list[CaseOut]]:
    assignments = await _assignments(db, agent)
    facts = await _facts(db, agent, assignments)
    return assignments, facts, [_case_out(a, facts) for a in assignments]


def _client(user: User, application: BusinessApplication | None, mine: list[CaseOut]) -> ClientOut:
    card = business_service.card(user, application)
    return ClientOut(
        id=user.id,
        company=mine[0].importer.company or card.company,
        country=card.country,
        city=card.city,
        verified=card.verified,
        verification_label=card.verification_label,
        contact=ClientContact(
            name=(application.contact_name if application else None) or user.full_name,
            email=(application.contact_email if application else None) or user.email,
            phone=(application.contact_phone if application else None) or user.phone,
        ),
        total_assignments=len(mine),
        active_cases=sum(1 for c in mine if c.assignment_status == "ACCEPTED"),
        completed_cases=sum(1 for c in mine if c.assignment_status == "COMPLETED"),
        pending_requests=sum(1 for c in mine if c.case_status == "AWAITING_ACCEPTANCE"),
        first_assigned_at=min(c.authorized_at for c in mine),
        last_assigned_at=max(c.authorized_at for c in mine),
    )


async def clients(db: AsyncSession, agent: User, q: str | None = None) -> list[ClientOut]:
    """Importers who have assigned this agent (historical ones stay listed)."""
    require_agent(agent)
    _, _, all_cases = await _client_rows(db, agent)
    grouped: dict[uuid.UUID, list[CaseOut]] = {}
    for c in all_cases:
        grouped.setdefault(c.importer.id, []).append(c)
    if not grouped:
        return []
    rows = await db.execute(
        select(User, BusinessApplication)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .where(User.id.in_(grouped))
    )
    out = [_client(u, a, grouped[u.id]) for u, a in rows]
    if q and q.strip():
        needle = q.strip().lower()
        out = [
            c for c in out if needle in f"{c.company} {c.contact.name} {c.country or ''}".lower()
        ]
    out.sort(key=lambda c: c.last_assigned_at, reverse=True)
    return out


async def client(db: AsyncSession, agent: User, importer_id: uuid.UUID) -> ClientDetailOut:
    require_agent(agent)
    _, _, all_cases = await _client_rows(db, agent)
    mine = [c for c in all_cases if c.importer.id == importer_id]
    if not mine:
        raise _not_found("Client")
    row = (
        await db.execute(
            select(User, BusinessApplication)
            .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
            .where(User.id == importer_id)
        )
    ).first()
    if row is None:  # pragma: no cover - RESTRICT foreign key
        raise _not_found("Client")
    return ClientDetailOut(**_client(row[0], row[1], mine).model_dump(), cases=mine)


# ---- Document Review --------------------------------------------------------------------


async def _names(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    return {u.id: u.full_name for u in await db.scalars(select(User).where(User.id.in_(ids)))}


def _review_out(r: DocumentReview, number: int, names: dict[uuid.UUID, str]) -> ReviewOut:
    return ReviewOut(
        id=r.id,
        version_id=r.version_id,
        version=number,
        status=r.status.value,
        status_label=REVIEW_STATUS_LABELS[r.status.value],
        comment=r.comment,
        reviewer=names.get(r.reviewer_id) if r.reviewer_id else None,
        created_at=r.created_at,
    )


async def review_workspace(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID
) -> ReviewWorkspaceOut:
    require_agent(agent)
    assignment = await db.get(CnfAssignment, assignment_id)
    if assignment is None or assignment.agent_id != agent.id:
        raise _not_found()
    facts = await _facts(db, agent, [assignment])
    summary = _case_out(assignment, facts)
    if assignment.status not in AGENT_ACCESS:
        return ReviewWorkspaceOut(case=summary, documents=[], can_review=False)
    request_id = assignment.import_request_id
    own = list(
        await db.scalars(
            select(TradeDocument)
            .where(
                TradeDocument.import_request_id == request_id,
                TradeDocument.party == DocumentParty.IMPORTER,
                TradeDocument.removed_at.is_(None),
            )
            .order_by(TradeDocument.created_at)
        )
    )
    shares = [
        s
        for s in await db.scalars(
            select(DocumentShare).where(
                DocumentShare.import_request_id == request_id,
                DocumentShare.recipient_id == agent.id,
                DocumentShare.version_id.is_not(None),
                DocumentShare.status != ShareStatus.REVOKED,
            )
        )
        if effective_share_status(s) != "EXPIRED"
    ]
    shared_docs = (
        {
            d.id: d
            for d in await db.scalars(
                select(TradeDocument).where(
                    TradeDocument.id.in_({s.document_id for s in shares if s.document_id}),
                    TradeDocument.removed_at.is_(None),
                )
            )
        }
        if shares
        else {}
    )
    doc_ids = [d.id for d in own] + list(shared_docs)
    versions: dict[uuid.UUID, list[TradeDocumentVersion]] = {}
    if doc_ids:
        for v in await db.scalars(
            select(TradeDocumentVersion)
            .where(TradeDocumentVersion.document_id.in_(doc_ids))
            .order_by(TradeDocumentVersion.version)
        ):
            versions.setdefault(v.document_id, []).append(v)
    reviews: dict[uuid.UUID, list[DocumentReview]] = {}
    for r in await db.scalars(
        select(DocumentReview)
        .where(DocumentReview.assignment_id == assignment.id)
        .order_by(DocumentReview.created_at.desc())
    ):
        reviews.setdefault(r.version_id, []).append(r)
    names = await _names(
        db, {r.reviewer_id for rs in reviews.values() for r in rs if r.reviewer_id}
    )
    current_ids = [d.current_version_id for d in own if d.current_version_id]
    latest_check: dict[uuid.UUID, DocumentVerification] = {}
    if current_ids:
        for check in await db.scalars(
            select(DocumentVerification)
            .where(DocumentVerification.version_id.in_(current_ids))
            .order_by(DocumentVerification.recorded_at)
        ):
            latest_check[check.version_id] = check
    exporter_names = {s.document_id: s.sender_company for s in shares if s.document_id is not None}

    def version_out(v: TradeDocumentVersion, share_id: uuid.UUID | None = None) -> ReviewVersionOut:
        return ReviewVersionOut(
            id=v.id,
            version=v.version,
            filename=v.original_filename,
            size=v.size_bytes,
            content_type=v.content_type,
            uploaded_at=v.created_at,
            share_id=share_id,
            reviews=[_review_out(r, v.version, names) for r in reviews.get(v.id, [])],
        )

    out: list[ReviewDocumentOut] = []
    for d in own:
        vs = versions.get(d.id, [])
        current = next((v for v in vs if v.id == d.current_version_id), None)
        if current is None:
            continue
        current_out = version_out(current)
        found = latest_check.get(current.id)
        out.append(
            ReviewDocumentOut(
                document_id=d.id,
                origin="IMPORTER",
                document_type=TRADE_DOCUMENT_LABELS[d.document_type],
                category_label=DOCUMENT_CATEGORY_LABELS[d.category],
                uploaded_by=f"{assignment.importer_company} (importer)",
                current_version=current_out,
                versions=[version_out(v) for v in reversed(vs)],
                verification=verification_out(found) if found else None,
                share_id=None,
                latest_review=current_out.reviews[0] if current_out.reviews else None,
                needs_review=not current_out.reviews,
            )
        )
    share_by_version = {s.version_id: s for s in shares}
    for document_id, d in shared_docs.items():
        shared_versions = [v for v in versions.get(document_id, []) if v.id in share_by_version]
        if not shared_versions:
            continue
        outs = [version_out(v, share_by_version[v.id].id) for v in reversed(shared_versions)]
        current_out = outs[0]
        out.append(
            ReviewDocumentOut(
                document_id=d.id,
                origin="EXPORTER",
                document_type=TRADE_DOCUMENT_LABELS[d.document_type],
                category_label=DOCUMENT_CATEGORY_LABELS[d.category],
                uploaded_by=f"{exporter_names.get(document_id, 'Exporter')} (exporter)",
                current_version=current_out,
                versions=outs,
                verification=None,
                share_id=current_out.share_id,
                latest_review=current_out.reviews[0] if current_out.reviews else None,
                needs_review=not current_out.reviews,
            )
        )
    return ReviewWorkspaceOut(
        case=summary,
        documents=out,
        can_review=assignment.status is AssignmentStatus.ACCEPTED,
    )


async def add_review(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, data: ReviewIn, ip: str | None
) -> ReviewOut:
    require_agent(agent)
    assignment = await db.get(CnfAssignment, assignment_id)
    if assignment is None or assignment.agent_id != agent.id:
        raise _not_found()
    if assignment.status is not AssignmentStatus.ACCEPTED:
        raise AppError(
            409,
            "ASSIGNMENT_NOT_ACTIVE",
            "Documents can be reviewed while the assignment is active.",
        )
    status = DocumentReviewStatus(data.status)
    if status is not DocumentReviewStatus.REVIEWED and len(data.comment) < 3:
        message = "Explain what needs to change or what information is missing."
        raise AppError(422, "VALIDATION_ERROR", message, {"comment": message})
    row = (
        await db.execute(
            select(TradeDocumentVersion, TradeDocument)
            .join(TradeDocument, TradeDocument.id == TradeDocumentVersion.document_id)
            .where(TradeDocumentVersion.id == data.version_id)
        )
    ).first()
    if row is None:
        raise _not_found("Document")
    version, document = row
    if document.import_request_id != assignment.import_request_id or document.removed_at:
        raise _not_found("Document")
    if document.party is DocumentParty.IMPORTER:
        owner_id = assignment.importer_id
        owner_label = "importer"
    else:
        share = await db.scalar(
            select(DocumentShare).where(
                DocumentShare.version_id == version.id,
                DocumentShare.recipient_id == agent.id,
                DocumentShare.status != ShareStatus.REVOKED,
            )
        )
        if share is None or effective_share_status(share) == "EXPIRED" or document.owner_id is None:
            raise _not_found("Document")
        owner_id = document.owner_id
        owner_label = "exporter"
    review = DocumentReview(
        document_id=document.id,
        version_id=version.id,
        import_request_id=document.import_request_id,
        assignment_id=assignment.id,
        reviewer_id=agent.id,
        status=status,
        comment=data.comment,
    )
    db.add(review)
    await db.flush()
    request = await db.get(ImportRequest, document.import_request_id)
    reference = request.reference if request else ""
    label = TRADE_DOCUMENT_LABELS[document.document_type]
    audit_service.record(
        db,
        "document.reviewed",
        actor_id=agent.id,
        target_user_id=owner_id,
        ip=ip,
        entity_type="document_review",
        entity_id=review.id,
        details={
            "status": status.value,
            "version": version.version,
            "import_request": reference,
            "party": owner_label,
        },
    )
    titles = {
        DocumentReviewStatus.REVIEWED: f"{label} reviewed by your C&F agent",
        DocumentReviewStatus.CORRECTION_REQUIRED: f"Correction required: {label}",
        DocumentReviewStatus.PENDING_INFORMATION: f"Information needed: {label}",
    }
    body = f"{assignment.agent_company} · {reference} · version {version.version}"
    if data.comment:
        body += f": {data.comment}"
    await notification_service.notify(
        db,
        [owner_id],
        "document_review",
        titles[status],
        body[:1000],
        link={"page": "Documents", "id": str(document.import_request_id)},
        entity_type="document_review",
        entity_id=review.id,
        event_key="created",
    )
    return _review_out(review, version.version, {agent.id: agent.full_name})
