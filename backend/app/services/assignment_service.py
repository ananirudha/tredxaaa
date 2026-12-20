"""C&F side of the trade workflow: the agent directory, assignments (authorize, accept,
decline, cancel), the agent's view of the importer's documents, Bill of Entry drafts,
clearance documents and stages, and the shared timeline."""

import uuid
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AiJob,
    AiJobKind,
    AssignmentSeenVersion,
    AssignmentStatus,
    BillOfEntryDraft,
    BusinessApplication,
    ClearanceDocument,
    ClearanceStage,
    ClearanceStatusUpdate,
    CnfAssignment,
    CnfReview,
    DraftKind,
    ImportRequest,
    ImportRequestStatus,
    Role,
    TradeDocument,
    TradeDocumentVersion,
    User,
    clearance_status_update_documents,
)
from app.models.enums import ACTIVE_ASSIGNMENT_STATUSES, STAGE_DOCUMENTS, DocumentParty
from app.schemas.common import (
    CLEARANCE_DOCUMENT_LABELS,
    CLEARANCE_STAGE_LABELS,
    PORT_LABELS,
    TRADE_DOCUMENT_LABELS,
    clearance_document_type,
    clearance_stage,
)
from app.schemas.trade import (
    AgentOut,
    AgentPage,
    AssignmentDetailOut,
    AssignmentOut,
    ClearanceDocumentOut,
    DocumentListOut,
    DraftIn,
    DraftOut,
    ReviewOut,
    StatusUpdateIn,
    StatusUpdateOut,
    TimelineEvent,
)
from app.services import audit_service, messaging_service, notification_service, trade_service
from app.services.ai import client as ai_client
from app.services.ai import jobs
from app.services.trade_constants import BOE_FIELDS, BOE_KEYS, ISO_4217
from app.services.uploads import read_file, store_upload


def _not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "Assignment not found.")


# ---- directory ------------------------------------------------------------------------------


def _agent_query() -> Any:
    visible = CnfReview.hidden_at.is_(None)
    ratings = (
        select(
            CnfReview.agent_id.label("agent_id"),
            func.avg(CnfReview.rating).label("average"),
            func.count().label("reviews"),
        )
        .where(visible)
        .group_by(CnfReview.agent_id)
        .subquery()
    )
    completed = (
        select(CnfAssignment.agent_id.label("agent_id"), func.count().label("completed"))
        .where(CnfAssignment.status == AssignmentStatus.COMPLETED)
        .group_by(CnfAssignment.agent_id)
        .subquery()
    )
    company = func.coalesce(BusinessApplication.company_name, User.company_name, User.first_name)
    return (
        select(
            User.id,
            company.label("company"),
            BusinessApplication.customs_station,
            BusinessApplication.district,
            BusinessApplication.city,
            BusinessApplication.licence_expiry_date,
            ratings.c.average,
            func.coalesce(ratings.c.reviews, 0),
            func.coalesce(completed.c.completed, 0),
        )
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .outerjoin(ratings, ratings.c.agent_id == User.id)
        .outerjoin(completed, completed.c.agent_id == User.id)
        .where(trade_service.verified_business(Role.CNF_AGENT))
    )


def _agent_out(row: Any) -> AgentOut:
    agent_id, company, station, district, city, expiry, average, reviews, done = row
    return AgentOut(
        id=agent_id,
        company=company,
        customs_station=station,
        district=district,
        city=city,
        licence_expiry_date=expiry,
        licence_valid=trade_service.licence_valid(expiry),
        average_rating=round(float(average), 2) if average is not None else None,
        review_count=int(reviews),
        completed_assignments=int(done),
    )


async def list_agents(
    db: AsyncSession, q: str | None, station: str | None, page: int, size: int
) -> AgentPage:
    stmt = _agent_query()
    if q:
        pattern = trade_service.like(q)
        stmt = stmt.where(
            func.coalesce(BusinessApplication.company_name, User.company_name).ilike(pattern)
            | BusinessApplication.customs_station.ilike(pattern)
            | BusinessApplication.city.ilike(pattern)
            | BusinessApplication.district.ilike(pattern)
        )
    if station:
        stmt = stmt.where(BusinessApplication.customs_station.ilike(trade_service.like(station)))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.order_by(func.coalesce(BusinessApplication.company_name, User.company_name), User.id)
        .offset((page - 1) * size)
        .limit(size)
    )
    return AgentPage(items=[_agent_out(r) for r in rows], total=total, page=page, size=size)


async def _verified_agent(db: AsyncSession, agent_id: uuid.UUID) -> AgentOut:
    row = (await db.execute(_agent_query().where(User.id == agent_id))).first()
    if row is None:
        message = "C&F agent not found."
        raise AppError(404, "NOT_FOUND", message, {"agent_id": message})
    return _agent_out(row)


async def agent_profile(db: AsyncSession, agent_id: uuid.UUID) -> AgentOut | None:
    """Directory details of a currently verified agent; None if no longer listed."""
    row = (await db.execute(_agent_query().where(User.id == agent_id))).first()
    return _agent_out(row) if row is not None else None


# ---- access ---------------------------------------------------------------------------------


async def party_assignment(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, *, for_update: bool = False
) -> CnfAssignment:
    stmt = select(CnfAssignment).where(
        CnfAssignment.id == assignment_id,
        (CnfAssignment.importer_id == user.id) | (CnfAssignment.agent_id == user.id),
    )
    if for_update:
        stmt = stmt.with_for_update()
    assignment = await db.scalar(stmt)
    if assignment is None:
        raise _not_found()
    return assignment


async def agent_assignment(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, *, for_update: bool = False
) -> CnfAssignment:
    assignment = await party_assignment(db, user, assignment_id, for_update=for_update)
    if assignment.agent_id != user.id:
        raise _not_found()
    return assignment


async def importer_assignment(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, *, for_update: bool = False
) -> CnfAssignment:
    assignment = await party_assignment(db, user, assignment_id, for_update=for_update)
    if assignment.importer_id != user.id:
        raise _not_found()
    return assignment


def _require_accepted(assignment: CnfAssignment) -> None:
    if assignment.status is not AssignmentStatus.ACCEPTED:
        raise AppError(
            409,
            "ASSIGNMENT_NOT_ACCEPTED",
            "This step is available while the assignment is accepted and not yet completed.",
        )


# ---- output ---------------------------------------------------------------------------------


async def assignments_out(
    db: AsyncSession, assignments: list[CnfAssignment], *, for_agent: bool = False
) -> list[AssignmentOut]:
    if not assignments:
        return []
    ids = [a.id for a in assignments]
    requests = {
        r.id: r
        for r in await db.scalars(
            select(ImportRequest).where(
                ImportRequest.id.in_([a.import_request_id for a in assignments])
            )
        )
    }
    drafts: dict[uuid.UUID, str] = {}
    for assignment_id, kinds in (
        await db.execute(
            select(BillOfEntryDraft.assignment_id, func.array_agg(BillOfEntryDraft.kind))
            .where(BillOfEntryDraft.assignment_id.in_(ids))
            .group_by(BillOfEntryDraft.assignment_id)
        )
    ).all():
        drafts[assignment_id] = "finalized" if DraftKind.FINALIZED in kinds else "draft"
    stages: dict[uuid.UUID, ClearanceStage] = {}
    for update in await db.scalars(
        select(ClearanceStatusUpdate)
        .where(ClearanceStatusUpdate.assignment_id.in_(ids))
        .order_by(ClearanceStatusUpdate.created_at)
    ):
        stages[update.assignment_id] = update.stage
    reviewed = set(
        await db.scalars(select(CnfReview.assignment_id).where(CnfReview.assignment_id.in_(ids)))
    )
    unseen: dict[uuid.UUID, int] = {}
    if for_agent:
        for a in assignments:
            if a.status in (AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED):
                seen = await _seen_map(db, a.id)
                current = await db.execute(
                    select(TradeDocument.id, TradeDocument.current_version_id).where(
                        TradeDocument.import_request_id == a.import_request_id,
                        TradeDocument.party == DocumentParty.IMPORTER,
                        TradeDocument.removed_at.is_(None),
                        TradeDocument.current_version_id.is_not(None),
                    )
                )
                unseen[a.id] = sum(1 for doc, ver in current if seen.get(doc) != ver)
    out = []
    for a in assignments:
        request = requests[a.import_request_id]
        stage = stages.get(a.id)
        out.append(
            AssignmentOut(
                id=a.id,
                import_request_id=a.import_request_id,
                import_request_reference=request.reference,
                import_request_title=request.title,
                port_of_entry=PORT_LABELS[request.port_of_entry],
                importer_id=a.importer_id,
                importer_company=a.importer_company,
                agent_id=a.agent_id,
                agent_company=a.agent_company,
                status=a.status,
                authorized_at=a.authorized_at,
                accepted_at=a.accepted_at,
                declined_at=a.declined_at,
                decline_reason=a.decline_reason,
                completed_at=a.completed_at,
                cancelled_at=a.cancelled_at,
                cancel_reason=a.cancel_reason,
                created_at=a.created_at,
                updated_at=a.updated_at,
                bill_of_entry=drafts.get(a.id, "none"),
                latest_stage=CLEARANCE_STAGE_LABELS[stage] if stage else None,
                new_document_versions=unseen.get(a.id, 0),
                has_review=a.id in reviewed,
            )
        )
    return out


async def _names(db: AsyncSession, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    clean = [i for i in ids if i is not None]
    if not clean:
        return {}
    rows = await db.execute(
        select(User.id, User.first_name, User.last_name).where(User.id.in_(clean))
    )
    return {i: f"{first} {last}".strip() for i, first, last in rows}


def draft_out(draft: BillOfEntryDraft, names: dict[uuid.UUID, str]) -> DraftOut:
    return DraftOut(
        id=draft.id,
        version=draft.version,
        kind=draft.kind.value,
        fields=draft.fields,
        missing_information=draft.missing_information,
        inconsistencies=draft.inconsistencies,
        general_comment=draft.general_comment,
        based_on=draft.based_on,
        created_at=draft.created_at,
        created_by=names.get(draft.created_by) if draft.created_by else None,
        finalized_by=names.get(draft.finalized_by) if draft.finalized_by else None,
    )


async def assignment_detail(
    db: AsyncSession, assignment: CnfAssignment, *, for_agent: bool
) -> AssignmentDetailOut:
    base = (await assignments_out(db, [assignment], for_agent=for_agent))[0]
    drafts = list(
        await db.scalars(
            select(BillOfEntryDraft)
            .where(BillOfEntryDraft.assignment_id == assignment.id)
            .order_by(BillOfEntryDraft.version)
        )
    )
    documents = list(
        await db.scalars(
            select(ClearanceDocument)
            .where(ClearanceDocument.assignment_id == assignment.id)
            .order_by(ClearanceDocument.created_at)
        )
    )
    updates = list(
        await db.scalars(
            select(ClearanceStatusUpdate)
            .where(ClearanceStatusUpdate.assignment_id == assignment.id)
            .order_by(ClearanceStatusUpdate.created_at)
        )
    )
    attached: dict[uuid.UUID, list[uuid.UUID]] = {}
    if updates:
        for update_id, document_id in await db.execute(
            select(
                clearance_status_update_documents.c.status_update_id,
                clearance_status_update_documents.c.document_id,
            ).where(
                clearance_status_update_documents.c.status_update_id.in_([u.id for u in updates])
            )
        ):
            attached.setdefault(update_id, []).append(document_id)
    review = await db.scalar(select(CnfReview).where(CnfReview.assignment_id == assignment.id))
    names = await _names(
        db,
        {d.created_by for d in drafts}
        | {d.finalized_by for d in drafts}
        | {d.uploaded_by for d in documents}
        | {u.created_by for u in updates},
    )
    return AssignmentDetailOut(
        **base.model_dump(),
        drafts=[draft_out(d, names) for d in drafts],
        clearance_documents=[
            ClearanceDocumentOut(
                id=d.id,
                document_type=CLEARANCE_DOCUMENT_LABELS[d.document_type],
                filename=d.original_filename,
                size=d.size_bytes,
                content_type=d.content_type,
                uploaded_at=d.created_at,
                uploaded_by=names.get(d.uploaded_by) if d.uploaded_by else None,
            )
            for d in documents
        ],
        status_updates=[
            StatusUpdateOut(
                id=u.id,
                stage=CLEARANCE_STAGE_LABELS[u.stage],
                note=u.note,
                created_at=u.created_at,
                created_by=names.get(u.created_by) if u.created_by else None,
                document_ids=attached.get(u.id, []),
            )
            for u in updates
        ],
        review=review_out(review) if review else None,
    )


def review_out(review: CnfReview) -> ReviewOut:
    return ReviewOut(
        id=review.id,
        assignment_id=review.assignment_id,
        rating=review.rating,
        comment=review.comment,
        created_at=review.created_at,
        hidden=review.hidden_at is not None,
    )


# ---- assignment lifecycle -----------------------------------------------------------------


async def authorize(
    db: AsyncSession, importer: User, request_id: uuid.UUID, agent_id: uuid.UUID, ip: str | None
) -> tuple[CnfAssignment, bool]:
    """Authorize an agent for one import request. If the request already has a live
    assignment, that one is returned unchanged (no reassignment, no second authorization)."""
    request = await trade_service.own_request(db, importer, request_id, for_update=True)
    existing = await db.scalar(
        select(CnfAssignment).where(
            CnfAssignment.import_request_id == request.id,
            CnfAssignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES),
        )
    )
    if existing is not None:
        return existing, True
    if request.status in trade_service.CLOSED_REQUEST:
        raise AppError(409, "IMPORT_REQUEST_CLOSED", "This import request is closed.")
    agent = await _verified_agent(db, agent_id)
    assignment = CnfAssignment(
        import_request_id=request.id,
        importer_id=importer.id,
        importer_company=request.importer_company,
        agent_id=agent.id,
        agent_company=agent.company[:200],
        status=AssignmentStatus.AWAITING_ACCEPTANCE,
        authorized_at=now_utc(),
        authorized_by=importer.id,
    )
    db.add(assignment)
    await db.flush()
    audit_service.record(
        db,
        "trade.assignment_authorized",
        actor_id=importer.id,
        target_user_id=agent.id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"import_request": request.reference, "agent_id": str(agent.id)},
    )
    await notification_service.notify(
        db,
        [agent.id],
        "assignment_authorized",
        f"{request.importer_company} assigned you {request.reference}",
        f"Accept the assignment to see the documents for “{request.title}”.",
        link={"page": "Clearance", "id": str(assignment.id)},
        entity_type="assignment",
        entity_id=assignment.id,
        event_key="authorized",
    )
    return assignment, False


async def accept(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, ip: str | None
) -> CnfAssignment:
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    if assignment.status is AssignmentStatus.ACCEPTED:
        return assignment
    if assignment.status is not AssignmentStatus.AWAITING_ACCEPTANCE:
        raise AppError(
            409, "ASSIGNMENT_NOT_PENDING", "This assignment is no longer waiting for you."
        )
    assignment.status = AssignmentStatus.ACCEPTED
    assignment.accepted_at = now_utc()
    request = await db.get(ImportRequest, assignment.import_request_id, with_for_update=True)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    if request.status is ImportRequestStatus.OPEN:
        request.status = ImportRequestStatus.IN_CLEARANCE
    await db.flush()
    # The private importer ↔ agent conversation for this order opens with the acceptance.
    await messaging_service.open_assignment_chat(db, assignment, agent, request.reference)
    audit_service.record(
        db,
        "trade.assignment_accepted",
        actor_id=agent.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
    )
    await notification_service.notify(
        db,
        [assignment.importer_id],
        "assignment_answered",
        f"{assignment.agent_company} accepted {request.reference}",
        "Your agent can now see the documents for this request.",
        link={"page": "Clearance", "id": str(assignment.id)},
        entity_type="assignment",
        entity_id=assignment.id,
        event_key="accepted",
    )
    return assignment


async def decline(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, reason: str, ip: str | None
) -> CnfAssignment:
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    if assignment.status is not AssignmentStatus.AWAITING_ACCEPTANCE:
        raise AppError(409, "ASSIGNMENT_NOT_PENDING", "Only a pending assignment can be declined.")
    assignment.status = AssignmentStatus.DECLINED
    assignment.declined_at = now_utc()
    assignment.decline_reason = reason
    request = await db.get(ImportRequest, assignment.import_request_id)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    audit_service.record(
        db,
        "trade.assignment_declined",
        actor_id=agent.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"reason": reason},
    )
    await notification_service.notify(
        db,
        [assignment.importer_id],
        "assignment_answered",
        f"{assignment.agent_company} declined {request.reference}",
        reason,
        link={"page": "Agents"},
        entity_type="assignment",
        entity_id=assignment.id,
        event_key="declined",
    )
    return assignment


async def cancel(
    db: AsyncSession,
    user: User,
    assignment: CnfAssignment,
    reason: str,
    ip: str | None,
    *,
    by_admin: bool = False,
) -> CnfAssignment:
    """Importers cancel while awaiting acceptance; administrators may cancel an accepted
    assignment when a complaint requires it (both parties are told)."""
    allowed = (AssignmentStatus.AWAITING_ACCEPTANCE,) + (
        (AssignmentStatus.ACCEPTED,) if by_admin else ()
    )
    if assignment.status not in allowed:
        raise AppError(
            409,
            "ASSIGNMENT_NOT_CANCELLABLE",
            "Only an assignment that is still waiting for acceptance can be cancelled."
            if not by_admin
            else "Only pending or accepted assignments can be cancelled.",
        )
    assignment.status = AssignmentStatus.CANCELLED
    assignment.cancelled_at = now_utc()
    assignment.cancelled_by = user.id
    assignment.cancel_reason = reason or None
    request = await db.get(ImportRequest, assignment.import_request_id, with_for_update=True)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    if request.status is ImportRequestStatus.IN_CLEARANCE:
        request.status = ImportRequestStatus.OPEN
    audit_service.record(
        db,
        "admin.assignment_cancelled" if by_admin else "trade.assignment_cancelled",
        actor_id=user.id,
        target_user_id=assignment.agent_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"reason": reason, "import_request": request.reference},
    )
    recipients = [assignment.agent_id] + ([assignment.importer_id] if by_admin else [])
    await notification_service.notify(
        db,
        recipients,
        "assignment_cancelled",
        f"Assignment for {request.reference} cancelled",
        reason or "",
        link={"page": "Clearance", "id": str(assignment.id)},
        entity_type="assignment",
        entity_id=assignment.id,
        event_key="cancelled",
    )
    return assignment


async def list_for(
    db: AsyncSession, user: User, status: AssignmentStatus | None, request_id: uuid.UUID | None
) -> list[AssignmentOut]:
    if user.role is Role.CNF_AGENT:
        stmt = select(CnfAssignment).where(CnfAssignment.agent_id == user.id)
    elif user.role is Role.IMPORTER:
        stmt = select(CnfAssignment).where(CnfAssignment.importer_id == user.id)
    else:
        return []
    if status:
        stmt = stmt.where(CnfAssignment.status == status)
    if request_id:
        stmt = stmt.where(CnfAssignment.import_request_id == request_id)
    rows = list(await db.scalars(stmt.order_by(CnfAssignment.updated_at.desc()).limit(200)))
    return await assignments_out(db, rows, for_agent=user.role is Role.CNF_AGENT)


# ---- documents for the agent --------------------------------------------------------------


async def _seen_map(db: AsyncSession, assignment_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
    rows = await db.execute(
        select(AssignmentSeenVersion.document_id, AssignmentSeenVersion.version_id).where(
            AssignmentSeenVersion.assignment_id == assignment_id
        )
    )
    return {d: v for d, v in rows}


async def agent_documents(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID
) -> DocumentListOut:
    assignment = await agent_assignment(db, agent, assignment_id)
    request = await db.get(ImportRequest, assignment.import_request_id)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    full_access = assignment.status in trade_service.ACCESS_ASSIGNMENT
    seen = await _seen_map(db, assignment.id)
    documents = await trade_service.documents_out(db, request, seen=seen)
    if not full_access:
        # Before acceptance: the list of what exists, without files or AI results.
        for d in documents:
            d.verification = None
            d.history = []
            d.versions = d.versions[-1:]
            d.new_since_seen = None
    listing = await trade_service.document_list(db, request)
    return DocumentListOut(
        import_request_id=request.id,
        reference=request.reference,
        documents=documents,
        required_types=listing.required_types,
        missing_types=listing.missing_types,
        reported_missing=listing.reported_missing if full_access else [],
        files_available=full_access,
    )


async def mark_seen(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    assignment = await agent_assignment(db, agent, assignment_id)
    if assignment.status not in trade_service.ACCESS_ASSIGNMENT:
        raise AppError(409, "ASSIGNMENT_NOT_ACCEPTED", "Accept the assignment first.")
    document = await db.scalar(
        select(TradeDocument).where(
            TradeDocument.id == document_id,
            TradeDocument.import_request_id == assignment.import_request_id,
            TradeDocument.party == DocumentParty.IMPORTER,
        )
    )
    if document is None or document.current_version_id is None:
        raise AppError(404, "NOT_FOUND", "Document not found.")
    from sqlalchemy.dialects.postgresql import insert

    await db.execute(
        insert(AssignmentSeenVersion)
        .values(
            id=uuid.uuid4(),
            assignment_id=assignment.id,
            document_id=document.id,
            version_id=document.current_version_id,
            seen_at=now_utc(),
        )
        .on_conflict_do_update(
            constraint="uq_assignment_seen_versions",
            set_={"version_id": document.current_version_id, "seen_at": now_utc()},
        )
    )


# ---- Bill of Entry ----------------------------------------------------------------------------


async def _finalized(db: AsyncSession, assignment_id: uuid.UUID) -> bool:
    count = await db.scalar(
        select(func.count()).where(
            BillOfEntryDraft.assignment_id == assignment_id,
            BillOfEntryDraft.kind == DraftKind.FINALIZED,
        )
    )
    return bool(count)


async def _current_documents(
    db: AsyncSession, request_id: uuid.UUID, agent: User
) -> list[dict[str, str]]:
    """What a Bill of Entry draft is based on: the importer's current documents, plus the
    exporter documents shared with the agent on this order (only those, and only while the
    share is live: the agent has no other access to the exporter's Document Center)."""
    from app.services import sharing_service  # imported here: sharing imports trade services

    rows = await db.execute(
        select(TradeDocument, TradeDocumentVersion)
        .join(TradeDocumentVersion, TradeDocumentVersion.id == TradeDocument.current_version_id)
        .where(
            TradeDocument.import_request_id == request_id,
            TradeDocument.party == DocumentParty.IMPORTER,
            TradeDocument.removed_at.is_(None),
        )
        .order_by(TradeDocument.created_at)
    )
    based_on = [
        {
            "documentId": str(d.id),
            "versionId": str(v.id),
            "type": TRADE_DOCUMENT_LABELS[d.document_type],
            "documentType": d.document_type.value,
            "fileName": v.original_filename,
            "party": DocumentParty.IMPORTER.value,
        }
        for d, v in rows
    ]
    shares = await sharing_service.live_shares_to(db, agent, request_id)
    seen: set[uuid.UUID] = set()
    for share in sorted(shares, key=lambda item: item.shared_at, reverse=True):
        if share.version_id is None or share.document_id is None:
            continue  # pragma: no cover - live_shares_to returns document shares only
        if share.document_id in seen:
            continue
        document = await db.get(TradeDocument, share.document_id)
        version = await db.get(TradeDocumentVersion, share.version_id)
        if document is None or version is None or document.party is not DocumentParty.EXPORTER:
            continue
        seen.add(document.id)  # the newest shared version of each document
        based_on.append(
            {
                "documentId": str(document.id),
                "versionId": str(version.id),
                "type": TRADE_DOCUMENT_LABELS[document.document_type],
                "documentType": document.document_type.value,
                "fileName": version.original_filename,
                "party": DocumentParty.EXPORTER.value,
                "shareId": str(share.id),
            }
        )
    return based_on


async def generate_ai_draft(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, ip: str | None
) -> AiJob:
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    _require_accepted(assignment)
    if await _finalized(db, assignment.id):
        raise AppError(409, "DRAFT_ALREADY_FINALIZED", "The Bill of Entry is already finalized.")
    based_on = await _current_documents(db, assignment.import_request_id, agent)
    if not based_on:
        raise AppError(
            409,
            "NO_DOCUMENTS",
            "No documents are available for this request yet: the importer hasn't uploaded any "
            "and the exporter hasn't shared any with you.",
        )
    payload: dict[str, Any] = {"assignment_id": str(assignment.id), "based_on": based_on}
    if ai_client.endpoint("bill_of_entry") is None:
        payload["engine"] = jobs.LOCAL  # Tradexa's built-in drafter (boe_builder)
    return await jobs.enqueue(
        db,
        AiJobKind.BILL_OF_ENTRY_DRAFT,
        agent,
        entity_type="assignment",
        entity_id=assignment.id,
        payload=payload,
        ip=ip,
    )


async def _latest_draft(db: AsyncSession, assignment_id: uuid.UUID) -> BillOfEntryDraft | None:
    draft: BillOfEntryDraft | None = await db.scalar(
        select(BillOfEntryDraft)
        .where(BillOfEntryDraft.assignment_id == assignment_id)
        .order_by(BillOfEntryDraft.version.desc())
        .limit(1)
    )
    return draft


async def save_draft(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, data: DraftIn, ip: str | None
) -> BillOfEntryDraft:
    """A new version. ai_value is always carried from the previous version, never from the
    client, so what the AI returned can't be rewritten."""
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    _require_accepted(assignment)
    if await _finalized(db, assignment.id):
        raise AppError(409, "DRAFT_ALREADY_FINALIZED", "The Bill of Entry is already finalized.")
    unknown = sorted({f.key for f in data.fields} - BOE_KEYS)
    if unknown:
        message = f"Unknown field: {', '.join(unknown)}."
        raise AppError(422, "VALIDATION_ERROR", message, {"fields": message})
    submitted = {f.key: f for f in data.fields}
    currency = submitted.get("currency")
    if currency and currency.value.strip() and currency.value.strip().upper() not in ISO_4217:
        message = "Enter a three-letter ISO 4217 currency code, e.g. USD."
        raise AppError(422, "VALIDATION_ERROR", message, {"fields.currency": message})
    previous = await _latest_draft(db, assignment.id)
    previous_fields = {f["key"]: f for f in (previous.fields if previous else [])}
    fields = []
    for definition in BOE_FIELDS:
        prior = previous_fields.get(definition["key"], {})
        sent = submitted.get(definition["key"])
        value = sent.value.strip() if sent else str(prior.get("value") or "")
        if definition["key"] == "currency" and value:
            value = value.upper()
        fields.append(
            {
                **definition,
                "aiValue": prior.get("aiValue"),
                "value": value,
                "sourceDocument": prior.get("sourceDocument"),
                "page": prior.get("page"),
                "confidence": prior.get("confidence"),
                "comment": (
                    sent.comment if sent and sent.comment is not None else prior.get("comment")
                ),
            }
        )
    kind = DraftKind(data.kind) if previous is None else DraftKind.AGENT_REVISION
    if previous is None and data.kind == "AGENT_REVISION":
        kind = DraftKind.MANUAL_DRAFT
    draft = BillOfEntryDraft(
        assignment_id=assignment.id,
        version=(previous.version if previous else 0) + 1,
        kind=kind,
        fields=fields,
        missing_information=previous.missing_information if previous else [],
        inconsistencies=previous.inconsistencies if previous else [],
        general_comment=data.general_comment
        if data.general_comment is not None
        else (previous.general_comment if previous else None),
        based_on=previous.based_on
        if previous
        else await _current_documents(db, assignment.import_request_id, agent),
        external_draft_id=previous.external_draft_id if previous else None,
        created_by=agent.id,
    )
    db.add(draft)
    await db.flush()
    audit_service.record(
        db,
        "trade.bill_of_entry_revised" if previous else "trade.bill_of_entry_created",
        actor_id=agent.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"version": draft.version, "kind": draft.kind.value},
    )
    return draft


async def finalize_draft(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, version: int, ip: str | None
) -> BillOfEntryDraft:
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    _require_accepted(assignment)
    if await _finalized(db, assignment.id):
        raise AppError(409, "DRAFT_ALREADY_FINALIZED", "The Bill of Entry is already finalized.")
    latest = await _latest_draft(db, assignment.id)
    if latest is None or latest.version != version:
        raise AppError(
            409,
            "DRAFT_NOT_LATEST",
            "Only the latest version can be finalized. Reload and try again.",
        )
    pending = {
        f"fields.{f['key']}": f"{f['label']} is still empty."
        for f in latest.fields
        if not str(f.get("value") or "").strip()
    }
    if pending:
        raise AppError(
            409,
            "DRAFT_INCOMPLETE",
            f"Complete the remaining fields ({len(pending)}) before finalizing.",
            pending,
        )
    final = BillOfEntryDraft(
        assignment_id=assignment.id,
        version=latest.version + 1,
        kind=DraftKind.FINALIZED,
        fields=latest.fields,
        missing_information=latest.missing_information,
        inconsistencies=latest.inconsistencies,
        general_comment=latest.general_comment,
        based_on=latest.based_on,
        external_draft_id=latest.external_draft_id,
        created_by=agent.id,
        finalized_by=agent.id,
    )
    db.add(final)
    await db.flush()
    request = await db.get(ImportRequest, assignment.import_request_id)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    audit_service.record(
        db,
        "trade.bill_of_entry_finalized",
        actor_id=agent.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"version": final.version, "import_request": request.reference},
    )
    await notification_service.notify(
        db,
        [assignment.importer_id],
        "boe_finalized",
        f"Bill of Entry finalized for {request.reference}",
        f"{assignment.agent_company} finalized the Bill of Entry.",
        link={"page": "Clearance", "id": str(assignment.id)},
        entity_type="assignment",
        entity_id=assignment.id,
        event_key="boe_finalized",
    )
    return final


async def drafts(db: AsyncSession, user: User, assignment_id: uuid.UUID) -> list[DraftOut]:
    assignment = await party_assignment(db, user, assignment_id)
    rows = list(
        await db.scalars(
            select(BillOfEntryDraft)
            .where(BillOfEntryDraft.assignment_id == assignment.id)
            .order_by(BillOfEntryDraft.version)
        )
    )
    names = await _names(db, {d.created_by for d in rows} | {d.finalized_by for d in rows})
    return [draft_out(d, names) for d in rows]


# ---- customs clearance ------------------------------------------------------------------------


async def upload_clearance_document(
    db: AsyncSession,
    agent: User,
    assignment_id: uuid.UUID,
    document_type: str,
    upload: UploadFile,
    ip: str | None,
) -> ClearanceDocument:
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    _require_accepted(assignment)
    kind = clearance_document_type(document_type)
    if kind is None:
        message = "Choose a document type from the list."
        raise AppError(422, "VALIDATION_ERROR", message, {"document_type": message})
    stored = await store_upload(
        db,
        upload,
        key_prefix=f"clearance/{assignment.id}/{kind.value.lower()}",
        max_bytes=get_settings().MAX_TRADE_DOCUMENT_BYTES,
    )
    document = ClearanceDocument(
        assignment_id=assignment.id,
        document_type=kind,
        storage_key=stored.key,
        original_filename=stored.filename,
        content_type=stored.content_type,
        size_bytes=stored.size,
        sha256=stored.sha256,
        uploaded_by=agent.id,
    )
    db.add(document)
    await db.flush()
    audit_service.record(
        db,
        "trade.clearance_document_uploaded",
        actor_id=agent.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"type": kind.value, "size": stored.size, "sha256": stored.sha256},
    )
    return document


async def read_clearance_document(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, document_id: uuid.UUID, ip: str | None
) -> tuple[bytes, ClearanceDocument]:
    assignment = await party_assignment(db, user, assignment_id)
    document = await db.scalar(
        select(ClearanceDocument).where(
            ClearanceDocument.id == document_id, ClearanceDocument.assignment_id == assignment.id
        )
    )
    if document is None:
        raise AppError(404, "NOT_FOUND", "Document not found.")
    data = await read_file(document.storage_key)
    audit_service.record(
        db,
        "trade.clearance_document_downloaded",
        actor_id=user.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="clearance_document",
        entity_id=document.id,
        details={"reader_role": user.role.value},
    )
    return data, document


async def record_stage(
    db: AsyncSession, agent: User, assignment_id: uuid.UUID, data: StatusUpdateIn, ip: str | None
) -> ClearanceStatusUpdate:
    assignment = await agent_assignment(db, agent, assignment_id, for_update=True)
    _require_accepted(assignment)
    stage = clearance_stage(data.stage)
    if stage is None:
        message = "Choose a clearance stage from the list."
        raise AppError(422, "VALIDATION_ERROR", message, {"stage": message})
    documents = (
        list(
            await db.scalars(
                select(ClearanceDocument).where(
                    ClearanceDocument.assignment_id == assignment.id,
                    ClearanceDocument.id.in_(data.document_ids),
                )
            )
        )
        if data.document_ids
        else []
    )
    if len(documents) != len(set(data.document_ids)):
        message = "Attach documents uploaded for this assignment only."
        raise AppError(422, "VALIDATION_ERROR", message, {"document_ids": message})
    required_type, optional = STAGE_DOCUMENTS[stage]
    if not optional and not any(d.document_type is required_type for d in documents):
        label = CLEARANCE_DOCUMENT_LABELS[required_type]
        message = f"Attach the {label} to record this stage."
        raise AppError(409, "STAGE_DOCUMENT_REQUIRED", message, {"document_ids": message})
    update = ClearanceStatusUpdate(
        assignment_id=assignment.id, stage=stage, note=data.note, created_by=agent.id
    )
    db.add(update)
    await db.flush()
    for d in documents:
        await db.execute(
            clearance_status_update_documents.insert().values(
                status_update_id=update.id, document_id=d.id
            )
        )
    request = await db.get(ImportRequest, assignment.import_request_id, with_for_update=True)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    label = CLEARANCE_STAGE_LABELS[stage]
    audit_service.record(
        db,
        "trade.clearance_stage_recorded",
        actor_id=agent.id,
        target_user_id=assignment.importer_id,
        ip=ip,
        entity_type="assignment",
        entity_id=assignment.id,
        details={"stage": stage.value, "documents": len(documents)},
    )
    if stage is ClearanceStage.GATE_PASS_ISSUED:
        now = now_utc()
        assignment.status = AssignmentStatus.COMPLETED
        assignment.completed_at = now
        request.status = ImportRequestStatus.COMPLETED
        request.completed_at = now
        audit_service.record(
            db,
            "trade.assignment_completed",
            actor_id=agent.id,
            target_user_id=assignment.importer_id,
            ip=ip,
            entity_type="assignment",
            entity_id=assignment.id,
        )
        await notification_service.notify(
            db,
            [assignment.importer_id],
            "assignment_completed",
            f"Customs clearance completed for {request.reference}",
            "The port gate pass has been issued. "
            f"Please leave a review for {assignment.agent_company}.",
            link={"page": "Clearance", "id": str(assignment.id), "action": "review"},
            entity_type="assignment",
            entity_id=assignment.id,
            event_key="completed",
        )
    else:
        await notification_service.notify(
            db,
            [assignment.importer_id],
            "clearance_update",
            f"{request.reference}: {label}",
            data.note,
            link={"page": "Clearance", "id": str(assignment.id)},
            entity_type="assignment",
            entity_id=assignment.id,
            event_key=str(update.id),
        )
    return update


# ---- timeline ---------------------------------------------------------------------------------


async def timeline(db: AsyncSession, assignment: CnfAssignment) -> list[TimelineEvent]:
    detail = await assignment_detail(db, assignment, for_agent=False)
    events = [
        TimelineEvent(
            at=assignment.authorized_at,
            kind="authorized",
            title=f"{assignment.importer_company} authorized {assignment.agent_company}",
        )
    ]
    if assignment.accepted_at:
        events.append(
            TimelineEvent(at=assignment.accepted_at, kind="accepted", title="Assignment accepted")
        )
    if assignment.declined_at:
        events.append(
            TimelineEvent(
                at=assignment.declined_at,
                kind="declined",
                title="Assignment declined",
                detail=assignment.decline_reason,
            )
        )
    if assignment.cancelled_at:
        events.append(
            TimelineEvent(
                at=assignment.cancelled_at,
                kind="cancelled",
                title="Assignment cancelled",
                detail=assignment.cancel_reason,
            )
        )
    for d in detail.drafts:
        events.append(
            TimelineEvent(
                at=d.created_at,
                kind="bill_of_entry",
                title=f"Bill of Entry v{d.version} ({d.kind.replace('_', ' ').lower()})",
                actor=d.created_by,
            )
        )
    for doc in detail.clearance_documents:
        events.append(
            TimelineEvent(
                at=doc.uploaded_at,
                kind="clearance_document",
                title=f"{doc.document_type} uploaded",
                detail=doc.filename,
                actor=doc.uploaded_by,
            )
        )
    for u in detail.status_updates:
        events.append(
            TimelineEvent(
                at=u.created_at,
                kind="stage",
                title=u.stage,
                detail=u.note or None,
                actor=u.created_by,
            )
        )
    if assignment.completed_at:
        events.append(
            TimelineEvent(
                at=assignment.completed_at, kind="completed", title="Customs clearance completed"
            )
        )
    if detail.review:
        events.append(
            TimelineEvent(
                at=detail.review.created_at,
                kind="review",
                title=f"Importer rated the agent {detail.review.rating}/5",
            )
        )
    return sorted(events, key=lambda e: e.at)
