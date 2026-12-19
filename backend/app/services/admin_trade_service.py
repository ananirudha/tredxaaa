"""Administrator trade monitoring: import requests, flags, notes, documents (reason-gated),
assignment cancellation, complaints, reviews and AI job monitoring.

Administrators read trade data but never change importer or agent work, except cancelling
an assignment when a complaint requires it.
"""

import uuid
from collections import defaultdict
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AiJob,
    AiJobStatus,
    AssignmentStatus,
    AuditLog,
    BillOfEntryDraft,
    ClearanceStatusUpdate,
    CnfAssignment,
    CnfReview,
    Complaint,
    ComplaintEvent,
    ComplaintStatus,
    DocumentVerification,
    DraftKind,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    ImportRequestStatus,
    TradeDocument,
    TradeDocumentVersion,
    User,
    VerificationResult,
)
from app.schemas.admin import (
    AiJobQuery,
    ComplaintQuery,
    Paged,
    ReviewQuery,
    TradePage,
    TradeQuery,
    TradeRow,
)
from app.schemas.common import (
    CLEARANCE_STAGE_LABELS,
    PORT_LABELS,
    TRADE_DOCUMENT_LABELS,
    port_of_entry,
)
from app.services import (
    assignment_service,
    audit_service,
    notification_service,
    settings_service,
    trade_service,
)
from app.services.admin_audit_service import audit_out, audit_rows
from app.services.ai import client as ai_client
from app.services.uploads import read_file

OPEN_COMPLAINT = (ComplaintStatus.OPEN, ComplaintStatus.IN_REVIEW)
FLAG_LABELS = {
    "acceptance_overdue": "Agent hasn't accepted",
    "stage_idle": "No clearance update recently",
    "exporter_unconfirmed": "Exporter hasn't confirmed",
    "ai_failures": "Repeated AI check failures",
    "open_complaint": "Open complaint",
}


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _name(first: str | None, last: str | None) -> str | None:
    return f"{first} {last}".strip() if first is not None else None


# ---- flags ----------------------------------------------------------------------------------


async def flags_by_request(db: AsyncSession) -> dict[uuid.UUID, list[str]]:
    """Import requests that need attention, with the reasons. Thresholds come from settings."""
    values = await settings_service.get_many(
        db,
        "flag_acceptance_days",
        "flag_stage_idle_days",
        "flag_exporter_link_days",
        "flag_ai_failures",
    )
    now = now_utc()
    flags: dict[uuid.UUID, list[str]] = defaultdict(list)

    overdue = await db.scalars(
        select(CnfAssignment.import_request_id).where(
            CnfAssignment.status == AssignmentStatus.AWAITING_ACCEPTANCE,
            CnfAssignment.authorized_at < now - timedelta(days=int(values["flag_acceptance_days"])),
        )
    )
    for rid in overdue:
        flags[rid].append("acceptance_overdue")

    last_update = (
        select(func.max(ClearanceStatusUpdate.created_at))
        .where(ClearanceStatusUpdate.assignment_id == CnfAssignment.id)
        .correlate(CnfAssignment)
        .scalar_subquery()
    )
    idle = await db.scalars(
        select(CnfAssignment.import_request_id).where(
            CnfAssignment.status == AssignmentStatus.ACCEPTED,
            func.coalesce(last_update, CnfAssignment.accepted_at)
            < now - timedelta(days=int(values["flag_stage_idle_days"])),
        )
    )
    for rid in idle:
        flags[rid].append("stage_idle")

    unconfirmed = await db.scalars(
        select(ImportRequestExporter.import_request_id)
        .join(ImportRequest, ImportRequest.id == ImportRequestExporter.import_request_id)
        .where(
            ImportRequestExporter.status == ExporterLinkStatus.PENDING_CONFIRMATION,
            ImportRequestExporter.requested_at
            < now - timedelta(days=int(values["flag_exporter_link_days"])),
            ImportRequest.status.in_([ImportRequestStatus.OPEN, ImportRequestStatus.IN_CLEARANCE]),
        )
    )
    for rid in unconfirmed:
        flags[rid].append("exporter_unconfirmed")

    failures = await db.execute(
        select(TradeDocument.import_request_id, func.count())
        .join(TradeDocumentVersion, TradeDocumentVersion.document_id == TradeDocument.id)
        .join(DocumentVerification, DocumentVerification.version_id == TradeDocumentVersion.id)
        .join(ImportRequest, ImportRequest.id == TradeDocument.import_request_id)
        .where(
            DocumentVerification.status == VerificationResult.FAILED,
            ImportRequest.status.in_([ImportRequestStatus.OPEN, ImportRequestStatus.IN_CLEARANCE]),
        )
        .group_by(TradeDocument.import_request_id)
        .having(func.count() >= int(values["flag_ai_failures"]))
    )
    for rid, _ in failures:
        flags[rid].append("ai_failures")

    complaint_requests = await db.scalars(
        select(func.coalesce(Complaint.import_request_id, CnfAssignment.import_request_id))
        .outerjoin(CnfAssignment, CnfAssignment.id == Complaint.assignment_id)
        .where(Complaint.status.in_(OPEN_COMPLAINT))
        .distinct()
    )
    for rid in complaint_requests:
        if rid is not None:
            flags[rid].append("open_complaint")
    return dict(flags)


# ---- trades list ----------------------------------------------------------------------------


async def _latest_assignments(
    db: AsyncSession, ids: list[uuid.UUID]
) -> dict[uuid.UUID, CnfAssignment]:
    rows = await db.scalars(
        select(CnfAssignment)
        .where(CnfAssignment.import_request_id.in_(ids))
        .order_by(CnfAssignment.authorized_at.asc())
    )
    latest: dict[uuid.UUID, CnfAssignment] = {}
    for a in rows:
        current = latest.get(a.import_request_id)
        # Prefer the active one; otherwise the newest.
        if (
            current is None
            or a.status
            in (
                AssignmentStatus.AWAITING_ACCEPTANCE,
                AssignmentStatus.ACCEPTED,
                AssignmentStatus.COMPLETED,
            )
            or current.status in (AssignmentStatus.DECLINED, AssignmentStatus.CANCELLED)
        ):
            latest[a.import_request_id] = a
    return latest


async def _document_counts(
    db: AsyncSession, ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, int, set[str]]]:
    latest = select(
        DocumentVerification.version_id,
        DocumentVerification.status,
        func.row_number()
        .over(
            partition_by=DocumentVerification.version_id,
            order_by=DocumentVerification.recorded_at.desc(),
        )
        .label("rn"),
    ).subquery()
    rows = await db.execute(
        select(TradeDocument.import_request_id, TradeDocument.document_type, latest.c.status)
        .outerjoin(
            latest,
            and_(latest.c.version_id == TradeDocument.current_version_id, latest.c.rn == 1),
        )
        .where(TradeDocument.import_request_id.in_(ids), TradeDocument.removed_at.is_(None))
    )
    out: dict[uuid.UUID, tuple[int, int, set[str]]] = {}
    for rid, doc_type, status in rows:
        verified, issues, types = out.get(rid, (0, 0, set()))
        if status is VerificationResult.VERIFIED:
            verified += 1
        elif status is VerificationResult.ISSUES_FOUND:
            issues += 1
        types.add(doc_type.value)
        out[rid] = (verified, issues, types)
    return out


async def list_trades(db: AsyncSession, query: TradeQuery) -> TradePage:
    stmt = select(ImportRequest)
    if query.q:
        pattern = _like(query.q)
        stmt = stmt.where(
            or_(
                ImportRequest.reference.ilike(pattern),
                ImportRequest.title.ilike(pattern),
                ImportRequest.importer_company.ilike(pattern),
                ImportRequest.hs_code.ilike(pattern),
                ImportRequest.exporter_name.ilike(pattern),
            )
        )
    if query.importer_id:
        stmt = stmt.where(ImportRequest.importer_id == query.importer_id)
    if query.status:
        stmt = stmt.where(ImportRequest.status == ImportRequestStatus(query.status))
    if query.port:
        port = port_of_entry(query.port)
        if port is None:
            raise AppError(422, "VALIDATION_ERROR", "Unknown port of entry.", {"port": "Unknown."})
        stmt = stmt.where(ImportRequest.port_of_entry == port)
    if query.date_from:
        stmt = stmt.where(ImportRequest.created_at >= datetime.combine(query.date_from, time.min))
    if query.date_to:
        end = datetime.combine(query.date_to + timedelta(days=1), time.min)
        stmt = stmt.where(ImportRequest.created_at < end)
    if query.exporter_id:
        stmt = stmt.where(
            ImportRequest.id.in_(
                select(ImportRequestExporter.import_request_id).where(
                    ImportRequestExporter.exporter_id == query.exporter_id
                )
            )
        )
    if query.agent_id:
        stmt = stmt.where(
            ImportRequest.id.in_(
                select(CnfAssignment.import_request_id).where(
                    CnfAssignment.agent_id == query.agent_id
                )
            )
        )
    if query.assignment_status == "NONE":
        stmt = stmt.where(~ImportRequest.id.in_(select(CnfAssignment.import_request_id)))
    elif query.assignment_status:
        stmt = stmt.where(
            ImportRequest.id.in_(
                select(CnfAssignment.import_request_id).where(
                    CnfAssignment.status == AssignmentStatus(query.assignment_status)
                )
            )
        )
    flags = await flags_by_request(db)
    if query.flagged is not None:
        ids = list(flags)
        stmt = stmt.where(
            ImportRequest.id.in_(ids) if query.flagged else ~ImportRequest.id.in_(ids)
        )
    if query.has_open_complaint is not None:
        ids = [rid for rid, f in flags.items() if "open_complaint" in f]
        stmt = stmt.where(
            ImportRequest.id.in_(ids) if query.has_open_complaint else ~ImportRequest.id.in_(ids)
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    requests = list(
        await db.scalars(
            stmt.order_by(ImportRequest.created_at.desc(), ImportRequest.id)
            .offset((query.page - 1) * query.size)
            .limit(query.size)
        )
    )
    return TradePage(
        items=await _rows(db, requests, flags), total=total, page=query.page, size=query.size
    )


async def _rows(
    db: AsyncSession, requests: list[ImportRequest], flags: dict[uuid.UUID, list[str]]
) -> list[TradeRow]:
    ids = [r.id for r in requests]
    if not ids:
        return []
    links = {
        link.import_request_id: link
        for link in await db.scalars(
            select(ImportRequestExporter).where(ImportRequestExporter.import_request_id.in_(ids))
        )
    }
    assignments = await _latest_assignments(db, ids)
    assignment_ids = [a.id for a in assignments.values()]
    finalized = set(
        await db.scalars(
            select(BillOfEntryDraft.assignment_id).where(
                BillOfEntryDraft.assignment_id.in_(assignment_ids),
                BillOfEntryDraft.kind == DraftKind.FINALIZED,
            )
        )
    )
    drafted = set(
        await db.scalars(
            select(BillOfEntryDraft.assignment_id).where(
                BillOfEntryDraft.assignment_id.in_(assignment_ids)
            )
        )
    )
    stage_rows = await db.execute(
        select(ClearanceStatusUpdate.assignment_id, ClearanceStatusUpdate.stage)
        .where(ClearanceStatusUpdate.assignment_id.in_(assignment_ids))
        .order_by(ClearanceStatusUpdate.created_at.asc())
    )
    stages = {aid: CLEARANCE_STAGE_LABELS[stage] for aid, stage in stage_rows}
    docs = await _document_counts(db, ids)
    required = {t.value for t in await settings_service.required_trade_documents(db)}
    complaint_rows = await db.execute(
        select(
            func.coalesce(Complaint.import_request_id, CnfAssignment.import_request_id),
            func.count(),
        )
        .outerjoin(CnfAssignment, CnfAssignment.id == Complaint.assignment_id)
        .where(Complaint.status.in_(OPEN_COMPLAINT))
        .group_by(func.coalesce(Complaint.import_request_id, CnfAssignment.import_request_id))
    )
    complaints = {rid: n for rid, n in complaint_rows if rid is not None}

    out = []
    for r in requests:
        link = links.get(r.id)
        a = assignments.get(r.id)
        verified, issues, types = docs.get(r.id, (0, 0, set()))
        if link is not None:
            exporter, exporter_status = link.exporter_company, link.status.value
        elif r.exporter_name:
            exporter, exporter_status = r.exporter_name, "NOT_ON_TRADEXA"
        else:
            exporter, exporter_status = None, "NONE"
        out.append(
            TradeRow(
                id=r.id,
                reference=r.reference,
                importer_id=r.importer_id,
                importer_company=r.importer_company,
                exporter=exporter,
                exporter_status=exporter_status,
                agent_id=a.agent_id if a else None,
                agent_company=a.agent_company if a else None,
                title=r.title,
                hs_code=r.hs_code,
                port=PORT_LABELS[r.port_of_entry],
                status=r.status.value,
                assignment_status=a.status.value if a else None,
                authorized_at=a.authorized_at if a else None,
                accepted_at=a.accepted_at if a else None,
                documents_verified=verified,
                documents_with_issues=issues,
                documents_missing=len(required - types),
                bill_of_entry=(
                    "finalized"
                    if a and a.id in finalized
                    else "draft"
                    if a and a.id in drafted
                    else "none"
                ),
                latest_stage=stages.get(a.id) if a else None,
                open_complaints=complaints.get(r.id, 0),
                flags=flags.get(r.id, []),
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
        )
    return out


async def _request(db: AsyncSession, request_id: uuid.UUID) -> ImportRequest:
    request = await db.get(ImportRequest, request_id)
    if request is None:
        raise AppError(404, "NOT_FOUND", "Import request not found.")
    return request


async def trade_detail(db: AsyncSession, request_id: uuid.UUID) -> dict[str, Any]:
    request = await _request(db, request_id)
    flags = await flags_by_request(db)
    row = (await _rows(db, [request], flags))[0]
    assignments = list(
        await db.scalars(
            select(CnfAssignment)
            .where(CnfAssignment.import_request_id == request.id)
            .order_by(CnfAssignment.authorized_at.desc())
        )
    )
    details = [
        await assignment_service.assignment_detail(db, a, for_agent=False) for a in assignments
    ]
    timelines = {
        str(a.id): [e.model_dump() for e in await assignment_service.timeline(db, a)]
        for a in assignments
    }
    complaints = list(
        await db.scalars(
            select(Complaint)
            .where(
                or_(
                    Complaint.import_request_id == request.id,
                    Complaint.assignment_id.in_([a.id for a in assignments]),
                )
            )
            .order_by(Complaint.created_at.desc())
        )
    )
    notes = await audit_rows(
        db,
        select(AuditLog)
        .where(
            AuditLog.action == "admin.trade_note_added",
            AuditLog.entity_type == "import_request",
            AuditLog.entity_id == str(request.id),
        )
        .order_by(AuditLog.created_at.desc()),
    )
    documents = await trade_service.documents_out(db, request, include_removed=True)
    return {
        "summary": row.model_dump(),
        "request": (await trade_service.request_out(db, request)).model_dump(),
        "documents": [d.model_dump() for d in documents],
        "assignments": [d.model_dump() for d in details],
        "timelines": timelines,
        "complaints": [
            {
                "id": str(c.id),
                "category": c.category.value,
                "status": c.status.value,
                "is_dispute": c.is_dispute,
                "description": c.description,
                "created_at": c.created_at,
            }
            for c in complaints
        ],
        "notes": [
            {
                "id": n[0].id,
                "note": n[0].details.get("note"),
                "by": audit_out(*n).actor_name,
                "at": n[0].created_at,
            }
            for n in notes
        ],
        "flag_labels": {f: FLAG_LABELS[f] for f in row.flags},
    }


async def add_note(
    db: AsyncSession, admin: User, request_id: uuid.UUID, note: str, ip: str | None
) -> None:
    request = await _request(db, request_id)
    audit_service.record(
        db,
        "admin.trade_note_added",
        actor_id=admin.id,
        target_user_id=request.importer_id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={"note": note, "reference": request.reference},
    )


async def read_document(
    db: AsyncSession,
    admin: User,
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    reason: str,
    ip: str | None,
) -> tuple[bytes, TradeDocumentVersion]:
    """Administrators open trade files only with a stated reason, which is audited."""
    row = (
        await db.execute(
            select(TradeDocumentVersion, TradeDocument, ImportRequest)
            .join(TradeDocument, TradeDocument.id == TradeDocumentVersion.document_id)
            .join(ImportRequest, ImportRequest.id == TradeDocument.import_request_id)
            .where(TradeDocumentVersion.id == version_id, TradeDocument.id == document_id)
        )
    ).first()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Document not found.")
    version, document, request = row
    data = await read_file(version.storage_key)
    audit_service.record(
        db,
        "admin.trade_document_viewed",
        actor_id=admin.id,
        target_user_id=request.importer_id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={
            "reason": reason,
            "version": version.version,
            "document_type": TRADE_DOCUMENT_LABELS[document.document_type],
            "import_request": request.reference,
        },
    )
    return data, version


async def cancel_assignment(
    db: AsyncSession, admin: User, assignment_id: uuid.UUID, reason: str, ip: str | None
) -> CnfAssignment:
    assignment = await db.get(
        CnfAssignment, assignment_id, with_for_update=True, populate_existing=True
    )
    if assignment is None:
        raise AppError(404, "NOT_FOUND", "Assignment not found.")
    return await assignment_service.cancel(db, admin, assignment, reason, ip, by_admin=True)


# ---- complaints and reviews -------------------------------------------------------------------


async def list_complaints(db: AsyncSession, query: ComplaintQuery) -> Paged:
    reporter = aliased(User)
    against = aliased(User)
    assigned = aliased(User)
    stmt = (
        select(Complaint)
        .join(reporter, reporter.id == Complaint.reporter_id)
        .outerjoin(against, against.id == Complaint.against_user_id)
    )
    if query.status:
        stmt = stmt.where(Complaint.status == query.status)
    if query.category:
        stmt = stmt.where(Complaint.category == query.category.upper())
    if query.is_dispute is not None:
        stmt = stmt.where(Complaint.is_dispute.is_(query.is_dispute))
    if query.q:
        pattern = _like(query.q)
        stmt = stmt.where(
            or_(
                Complaint.description.ilike(pattern),
                reporter.company_name.ilike(pattern),
                reporter.email.ilike(pattern),
                against.company_name.ilike(pattern),
            )
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.add_columns(
            reporter.company_name,
            reporter.email,
            against.company_name,
            assigned.first_name,
            assigned.last_name,
        )
        .outerjoin(assigned, assigned.id == Complaint.assigned_admin_id)
        .order_by(Complaint.created_at.desc(), Complaint.id)
        .offset((query.page - 1) * query.size)
        .limit(query.size)
    )
    items = [
        {
            "id": str(c.id),
            "category": c.category.value,
            "status": c.status.value,
            "is_dispute": c.is_dispute,
            "description": c.description,
            "reporter_id": str(c.reporter_id),
            "reporter": r_company or r_email,
            "against_user_id": str(c.against_user_id) if c.against_user_id else None,
            "against": a_company,
            "import_request_id": str(c.import_request_id) if c.import_request_id else None,
            "assignment_id": str(c.assignment_id) if c.assignment_id else None,
            "review_id": str(c.review_id) if c.review_id else None,
            "assigned_to": _name(first, last),
            "resolution_note": c.resolution_note,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
        }
        for c, r_company, r_email, a_company, first, last in rows
    ]
    return Paged(items=items, total=total, page=query.page, size=query.size)


async def complaint_detail(db: AsyncSession, complaint_id: uuid.UUID) -> dict[str, Any]:
    complaint = await db.get(Complaint, complaint_id)
    if complaint is None:
        raise AppError(404, "NOT_FOUND", "Complaint not found.")
    events = await db.execute(
        select(ComplaintEvent, User.first_name, User.last_name)
        .outerjoin(User, User.id == ComplaintEvent.actor_id)
        .where(ComplaintEvent.complaint_id == complaint.id)
        .order_by(ComplaintEvent.created_at.asc())
    )
    reporter = await db.get(User, complaint.reporter_id)
    against = await db.get(User, complaint.against_user_id) if complaint.against_user_id else None
    return {
        "id": str(complaint.id),
        "category": complaint.category.value,
        "status": complaint.status.value,
        "is_dispute": complaint.is_dispute,
        "description": complaint.description,
        "reporter": {"id": str(reporter.id), "name": reporter.company_name or reporter.email}
        if reporter
        else None,
        "against": {"id": str(against.id), "name": against.company_name or against.email}
        if against
        else None,
        "import_request_id": str(complaint.import_request_id)
        if complaint.import_request_id
        else None,
        "assignment_id": str(complaint.assignment_id) if complaint.assignment_id else None,
        "review_id": str(complaint.review_id) if complaint.review_id else None,
        "assigned_admin_id": str(complaint.assigned_admin_id)
        if complaint.assigned_admin_id
        else None,
        "resolution_note": complaint.resolution_note,
        "resolved_at": complaint.resolved_at,
        "created_at": complaint.created_at,
        "events": [
            {
                "kind": e.kind,
                "note": e.note,
                "from_status": e.from_status.value if e.from_status else None,
                "to_status": e.to_status.value if e.to_status else None,
                "by": _name(first, last),
                "at": e.created_at,
            }
            for e, first, last in events
        ],
    }


async def list_reviews(db: AsyncSession, query: ReviewQuery) -> Paged:
    importer = aliased(User)
    reported = (
        select(func.count())
        .where(Complaint.review_id == CnfReview.id, Complaint.status.in_(OPEN_COMPLAINT))
        .correlate(CnfReview)
        .scalar_subquery()
    )
    stmt = (
        select(CnfReview, CnfAssignment.agent_company, importer.company_name, reported)
        .join(CnfAssignment, CnfAssignment.id == CnfReview.assignment_id)
        .join(importer, importer.id == CnfReview.importer_id)
    )
    if query.agent_id:
        stmt = stmt.where(CnfReview.agent_id == query.agent_id)
    if query.rating:
        stmt = stmt.where(CnfReview.rating == query.rating)
    if query.hidden is not None:
        stmt = stmt.where(
            CnfReview.hidden_at.is_not(None) if query.hidden else CnfReview.hidden_at.is_(None)
        )
    if query.reported is not None:
        stmt = stmt.where(reported > 0 if query.reported else reported == 0)
    if query.q:
        pattern = _like(query.q)
        stmt = stmt.where(
            or_(
                CnfReview.comment.ilike(pattern),
                CnfAssignment.agent_company.ilike(pattern),
                importer.company_name.ilike(pattern),
            )
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.order_by(CnfReview.created_at.desc(), CnfReview.id)
        .offset((query.page - 1) * query.size)
        .limit(query.size)
    )
    items = [
        {
            "id": str(r.id),
            "assignment_id": str(r.assignment_id),
            "agent_id": str(r.agent_id),
            "agent": agent,
            "importer": importer_company,
            "rating": r.rating,
            "comment": r.comment,
            "hidden": r.hidden_at is not None,
            "hidden_reason": r.hidden_reason,
            "open_reports": n or 0,
            "created_at": r.created_at,
        }
        for r, agent, importer_company, n in rows
    ]
    return Paged(items=items, total=total, page=query.page, size=query.size)


# ---- AI monitoring ----------------------------------------------------------------------------


async def ai_status(db: AsyncSession) -> list[dict[str, Any]]:
    settings = get_settings()
    day_ago = now_utc() - timedelta(hours=24)
    out = []
    for name, label in ai_client.SERVICE_LABELS.items():
        configured = ai_client.endpoint(name, settings) is not None
        healthy: bool | None = None
        status_code: int | None = None
        if configured and ai_client.health_url(name, settings):
            healthy, status_code = await ai_client.check_health(name)
        counts = {
            s.value if hasattr(s, "value") else str(s): n
            for s, n in await db.execute(
                select(AiJob.status, func.count())
                .where(AiJob.service == name, AiJob.queued_at >= day_ago)
                .group_by(AiJob.status)
            )
        }
        stats = (
            await db.execute(
                select(
                    func.avg(AiJob.duration_ms),
                    func.percentile_cont(0.95).within_group(AiJob.duration_ms),
                ).where(
                    AiJob.service == name,
                    AiJob.queued_at >= day_ago,
                    AiJob.duration_ms.is_not(None),
                )
            )
        ).first()
        last_error = (
            await db.execute(
                select(AiJob.error_code, AiJob.error_message, AiJob.finished_at)
                .where(
                    AiJob.service == name,
                    AiJob.status.in_([AiJobStatus.FAILED, AiJobStatus.TIMED_OUT]),
                )
                .order_by(AiJob.queued_at.desc())
                .limit(1)
            )
        ).first()
        total = sum(counts.values())
        failed = counts.get("FAILED", 0) + counts.get("TIMED_OUT", 0)
        out.append(
            {
                "service": name,
                "label": label,
                "configured": configured,
                "health_check": healthy,
                "health_status_code": status_code,
                "jobs_24h": counts,
                "failure_rate_24h": round(failed / total, 3) if total else None,
                "average_ms": int(stats[0]) if stats and stats[0] is not None else None,
                "p95_ms": int(stats[1]) if stats and stats[1] is not None else None,
                "last_error": {
                    "code": last_error[0],
                    "message": last_error[1],
                    "at": last_error[2],
                }
                if last_error
                else None,
            }
        )
    return out


async def ai_jobs(db: AsyncSession, query: AiJobQuery) -> Paged:
    stmt = select(AiJob, User.first_name, User.last_name, User.company_name).outerjoin(
        User, User.id == AiJob.requested_by
    )
    if query.kind:
        stmt = stmt.where(AiJob.kind == query.kind.upper())
    if query.status:
        stmt = stmt.where(AiJob.status == query.status.upper())
    if query.service:
        stmt = stmt.where(AiJob.service == query.service)
    if query.date_from:
        stmt = stmt.where(AiJob.queued_at >= datetime.combine(query.date_from, time.min))
    if query.date_to:
        stmt = stmt.where(
            AiJob.queued_at < datetime.combine(query.date_to + timedelta(days=1), time.min)
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.order_by(AiJob.queued_at.desc(), AiJob.id)
        .offset((query.page - 1) * query.size)
        .limit(query.size)
    )
    items = [
        {
            "id": str(j.id),
            "kind": j.kind.value,
            "status": j.status.value,
            "service": j.service,
            "requested_by": company or _name(first, last),
            "entity_type": j.entity_type,
            "entity_id": j.entity_id,
            "queued_at": j.queued_at,
            "started_at": j.started_at,
            "finished_at": j.finished_at,
            "duration_ms": j.duration_ms,
            "http_status": j.http_status,
            "error_code": j.error_code,
            "error_message": j.error_message,
            "attempt": j.attempt,
        }
        for j, first, last, company in rows
    ]
    return Paged(items=items, total=total, page=query.page, size=query.size)


# ---- periodic checks --------------------------------------------------------------------------


async def run_periodic_checks(db: AsyncSession) -> dict[str, int]:
    """Notify administrators about flagged trades and expiring licences (deduplicated per
    day, so running more often never repeats a notification)."""
    today = now_utc().date().isoformat()
    flags = await flags_by_request(db)
    new_flags = 0
    if flags:
        refs = dict(
            (
                await db.execute(
                    select(ImportRequest.id, ImportRequest.reference).where(
                        ImportRequest.id.in_(list(flags))
                    )
                )
            ).all()
        )
        for rid, reasons in flags.items():
            new_flags += await notification_service.notify_admins(
                db,
                "trade_flag",
                f"{refs.get(rid, 'Import request')} needs attention",
                ", ".join(FLAG_LABELS[r] for r in reasons),
                link={"page": "AdminTrades", "id": str(rid)},
                entity_type="import_request",
                entity_id=rid,
                event_key=f"{today}:{'+'.join(sorted(reasons))}",
            )
    from app.models import ApplicationStatus, BusinessApplication

    warn_days = int(await settings_service.get(db, "licence_expiry_warning_days"))
    expiring = (
        await db.scalar(
            select(func.count()).where(
                BusinessApplication.status == ApplicationStatus.APPROVED,
                BusinessApplication.licence_expiry_date
                <= now_utc().date() + timedelta(days=warn_days),
            )
        )
        or 0
    )
    licences = 0
    if expiring:
        licences = await notification_service.notify_admins(
            db,
            "licence_expiring",
            f"{expiring} verified business licence(s) expired or expiring",
            f"Within the next {warn_days} days. Review them in Users.",
            link={"page": "AdminUsers"},
            entity_type="platform",
            entity_id="licences",
            event_key=today,
        )
    return {"trade_flags": new_flags, "licence_alerts": licences}
