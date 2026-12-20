"""Importer side of the trade workflow: import requests, the exporter link, shipment
documents and their versions, AI verification, corrections and paid human review.

Access: an importer sees only their own requests; an exporter only requests linked to them;
a C&F agent reads documents only through an accepted or completed assignment. Anything the
caller may not see is 404, never 403.
"""

import uuid
from datetime import date
from typing import Any

from fastapi import UploadFile
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.deps import VERIFIED_BUSINESS_STATUSES
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    AiJob,
    AiJobKind,
    AiJobStatus,
    AssignmentStatus,
    BusinessApplication,
    CnfAssignment,
    DocumentCorrection,
    DocumentVerification,
    ExporterLinkStatus,
    HumanReviewRequest,
    HumanReviewStatus,
    ImportRequest,
    ImportRequestExporter,
    ImportRequestStatus,
    Payment,
    PaymentPurpose,
    PaymentStatus,
    Role,
    TradeDocument,
    TradeDocumentVersion,
    User,
    VerificationResult,
)
from app.models.enums import ACTIVE_ASSIGNMENT_STATUSES, IMPORTER_DOCUMENT_TYPES, DocumentParty
from app.models.trade import import_request_reference_seq
from app.schemas.application import DISPLAY_TO_PAYMENT_METHOD
from app.schemas.common import (
    PORT_LABELS,
    TRADE_DOCUMENT_LABELS,
    document_category,
    trade_document_type,
)
from app.schemas.trade import (
    AssignmentSummary,
    CorrectionOut,
    DocumentListOut,
    DocumentValidationOut,
    ExporterLinkOut,
    ExporterOut,
    ExporterRequestOut,
    HumanReviewIn,
    HumanReviewOut,
    ImportRequestIn,
    ImportRequestOut,
    ImportRequestPatch,
    IssueOut,
    TradeDocumentOut,
    VerificationOut,
    VersionOut,
)
from app.services import audit_service, notification_service, settings_service
from app.services.ai import client as ai_client
from app.services.ai import jobs
from app.services.payments import get_provider
from app.services.uploads import read_file, store_upload
from app.services.verification import engine as local_engine

ACCESS_ASSIGNMENT = (AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED)
CLOSED_REQUEST = (ImportRequestStatus.COMPLETED, ImportRequestStatus.CANCELLED)


def verification_engine() -> str | None:
    """The configured AI service wins; otherwise Tradexa's built-in checks, if enabled."""
    if ai_client.endpoint("document_verification") is not None:
        return "external"
    if get_settings().LOCAL_VERIFICATION_ENABLED:
        return "local"
    return None


def _not_found(what: str = "Import request") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def company_of(db: AsyncSession, user: User) -> str:
    company = await db.scalar(
        select(BusinessApplication.company_name).where(BusinessApplication.user_id == user.id)
    )
    return (company or user.company_name or user.full_name)[:200]


def verified_business(role: Role) -> ColumnElement[bool]:
    return (
        (User.role == role)
        & User.verification_status.in_(VERIFIED_BUSINESS_STATUSES)
        & (User.account_status == AccountStatus.ACTIVE)
    )


# ---- access -------------------------------------------------------------------------------


async def own_request(
    db: AsyncSession, user: User, request_id: uuid.UUID, *, for_update: bool = False
) -> ImportRequest:
    if user.role is not Role.IMPORTER:
        raise _not_found()
    stmt = select(ImportRequest).where(
        ImportRequest.id == request_id, ImportRequest.importer_id == user.id
    )
    if for_update:
        stmt = stmt.with_for_update()
    request = await db.scalar(stmt)
    if request is None:
        raise _not_found()
    return request


async def agent_can_read(db: AsyncSession, user: User, request_id: uuid.UUID) -> bool:
    found = await db.scalar(
        select(CnfAssignment.id).where(
            CnfAssignment.import_request_id == request_id,
            CnfAssignment.agent_id == user.id,
            CnfAssignment.status.in_(ACCESS_ASSIGNMENT),
        )
    )
    return found is not None


async def readable_document(
    db: AsyncSession, user: User, document_id: uuid.UUID
) -> tuple[TradeDocument, ImportRequest]:
    """The importer who owns it, or the agent of an accepted/completed assignment; an
    exporter-side document only for the exporter who owns it. Shared documents are read
    through their share, never here."""
    row = (
        await db.execute(
            select(TradeDocument, ImportRequest)
            .join(ImportRequest, ImportRequest.id == TradeDocument.import_request_id)
            .where(TradeDocument.id == document_id)
        )
    ).first()
    if row is None:
        raise _not_found("Document")
    document, request = row
    if document.party is DocumentParty.EXPORTER:
        if document.owner_id == user.id:
            return document, request
        raise _not_found("Document")
    if request.importer_id == user.id:
        return document, request
    if user.role is Role.CNF_AGENT and await agent_can_read(db, user, request.id):
        return document, request
    raise _not_found("Document")


# ---- import requests ----------------------------------------------------------------------


async def requests_out(db: AsyncSession, requests: list[ImportRequest]) -> list[ImportRequestOut]:
    ids = [r.id for r in requests]
    if not ids:
        return []
    links = {
        link.import_request_id: link
        for link in await db.scalars(
            select(ImportRequestExporter).where(ImportRequestExporter.import_request_id.in_(ids))
        )
    }
    assignments = {
        a.import_request_id: a
        for a in await db.scalars(
            select(CnfAssignment).where(
                CnfAssignment.import_request_id.in_(ids),
                CnfAssignment.status.in_(ACTIVE_ASSIGNMENT_STATUSES),
            )
        )
    }
    counts: dict[uuid.UUID, int] = {
        rid: n
        for rid, n in (
            await db.execute(
                select(TradeDocument.import_request_id, func.count())
                .where(
                    TradeDocument.import_request_id.in_(ids),
                    TradeDocument.removed_at.is_(None),
                    TradeDocument.party == DocumentParty.IMPORTER,
                )
                .group_by(TradeDocument.import_request_id)
            )
        ).all()
    }
    out = []
    for r in requests:
        link = links.get(r.id)
        assignment = assignments.get(r.id)
        out.append(
            ImportRequestOut(
                id=r.id,
                reference=r.reference,
                importer_company=r.importer_company,
                title=r.title,
                hs_code=r.hs_code,
                quantity=r.quantity,
                unit=r.unit,
                origin_country=r.origin_country,
                port_of_entry=PORT_LABELS[r.port_of_entry],
                exporter_name=r.exporter_name,
                exporter_country=r.exporter_country,
                status=r.status,
                submitted_at=r.submitted_at,
                completed_at=r.completed_at,
                cancelled_at=r.cancelled_at,
                created_at=r.created_at,
                updated_at=r.updated_at,
                exporter_link=ExporterLinkOut(
                    exporter_id=link.exporter_id,
                    exporter_company=link.exporter_company,
                    status=link.status,
                    requested_at=link.requested_at,
                    responded_at=link.responded_at,
                )
                if link
                else None,
                assignment=AssignmentSummary(
                    id=assignment.id,
                    agent_id=assignment.agent_id,
                    agent_company=assignment.agent_company,
                    status=assignment.status,
                    authorized_at=assignment.authorized_at,
                    accepted_at=assignment.accepted_at,
                )
                if assignment
                else None,
                document_count=counts.get(r.id, 0),
            )
        )
    return out


async def request_out(db: AsyncSession, request: ImportRequest) -> ImportRequestOut:
    return (await requests_out(db, [request]))[0]


async def create_request(
    db: AsyncSession, user: User, data: ImportRequestIn, ip: str | None
) -> ImportRequest:
    if user.role is not Role.IMPORTER:
        raise AppError(403, "FORBIDDEN", "Only importers create import requests.")
    sequence = await db.scalar(select(import_request_reference_seq.next_value()))
    request = ImportRequest(
        reference=f"IR-{now_utc().year}-{int(sequence or 0):06d}",
        importer_id=user.id,
        importer_company=await company_of(db, user),
        title=data.title,
        hs_code=data.hs_code,
        quantity=data.quantity,
        unit=data.unit or None,
        origin_country=data.origin_country,
        port_of_entry=data.port_of_entry,
        exporter_name=data.exporter_name or None,
        exporter_country=data.exporter_country or None,
    )
    db.add(request)
    await db.flush()
    audit_service.record(
        db,
        "trade.import_request_created",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={"reference": request.reference, "port": request.port_of_entry.value},
    )
    return request


async def list_requests(
    db: AsyncSession, user: User, status: ImportRequestStatus | None
) -> list[ImportRequestOut]:
    if user.role is not Role.IMPORTER:
        return []
    stmt = select(ImportRequest).where(ImportRequest.importer_id == user.id)
    if status:
        stmt = stmt.where(ImportRequest.status == status)
    rows = list(await db.scalars(stmt.order_by(ImportRequest.created_at.desc()).limit(200)))
    return await requests_out(db, rows)


async def update_request(
    db: AsyncSession, user: User, request_id: uuid.UUID, data: ImportRequestPatch, ip: str | None
) -> ImportRequest:
    request = await own_request(db, user, request_id, for_update=True)
    if request.status in CLOSED_REQUEST:
        raise AppError(
            409, "IMPORT_REQUEST_CLOSED", "This import request can no longer be changed."
        )
    changes = data.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(request, key, value if value != "" else None)
    audit_service.record(
        db,
        "trade.import_request_updated",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={"fields": sorted(changes)},
    )
    return request


async def cancel_request(
    db: AsyncSession, user: User, request_id: uuid.UUID, reason: str, ip: str | None
) -> ImportRequest:
    request = await own_request(db, user, request_id, for_update=True)
    if request.status in CLOSED_REQUEST:
        raise AppError(409, "IMPORT_REQUEST_CLOSED", "This import request is already closed.")
    accepted = await db.scalar(
        select(CnfAssignment.id).where(
            CnfAssignment.import_request_id == request.id,
            CnfAssignment.status.in_(ACCESS_ASSIGNMENT),
        )
    )
    if accepted is not None:
        raise AppError(
            409,
            "IMPORT_REQUEST_IN_CLEARANCE",
            "Your C&F agent has accepted this request. Contact them or Tradexa support first.",
        )
    now = now_utc()
    for assignment in await db.scalars(
        select(CnfAssignment)
        .where(
            CnfAssignment.import_request_id == request.id,
            CnfAssignment.status == AssignmentStatus.AWAITING_ACCEPTANCE,
        )
        .with_for_update()
    ):
        assignment.status = AssignmentStatus.CANCELLED
        assignment.cancelled_at = now
        assignment.cancelled_by = user.id
        assignment.cancel_reason = "The import request was cancelled."
        await notification_service.notify(
            db,
            [assignment.agent_id],
            "assignment_cancelled",
            f"Assignment for {request.reference} cancelled",
            "The importer cancelled this import request.",
            link={"page": "Clearance", "id": str(assignment.id)},
            entity_type="assignment",
            entity_id=assignment.id,
            event_key="cancelled",
        )
    request.status = ImportRequestStatus.CANCELLED
    request.cancelled_at = now
    request.cancel_reason = reason or None
    audit_service.record(
        db,
        "trade.import_request_cancelled",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={"reason": reason},
    )
    return request


# ---- exporters ----------------------------------------------------------------------------


async def search_exporters(db: AsyncSession, q: str | None) -> list[ExporterOut]:
    company = func.coalesce(BusinessApplication.company_name, User.company_name, User.first_name)
    stmt = (
        select(User.id, company, BusinessApplication.country, BusinessApplication.city)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .where(verified_business(Role.EXPORTER))
    )
    if q:
        stmt = stmt.where(company.ilike(like(q)))
    rows = await db.execute(stmt.order_by(company).limit(25))
    return [ExporterOut(id=i, company=c, country=co, city=ci) for i, c, co, ci in rows]


async def link_exporter(
    db: AsyncSession, user: User, request_id: uuid.UUID, exporter_id: uuid.UUID, ip: str | None
) -> ImportRequest:
    request = await own_request(db, user, request_id, for_update=True)
    if request.status in CLOSED_REQUEST:
        raise AppError(409, "IMPORT_REQUEST_CLOSED", "This import request is closed.")
    exporter = await db.scalar(
        select(User).where(User.id == exporter_id, verified_business(Role.EXPORTER))
    )
    if exporter is None:
        message = "Exporter not found."
        raise AppError(404, "NOT_FOUND", message, {"exporter_id": message})
    link = await db.scalar(
        select(ImportRequestExporter)
        .where(ImportRequestExporter.import_request_id == request.id)
        .with_for_update()
    )
    if link is not None and link.status is ExporterLinkStatus.CONFIRMED:
        raise AppError(
            409, "EXPORTER_ALREADY_CONFIRMED", "An exporter has already confirmed this request."
        )
    company = await company_of(db, exporter)
    now = now_utc()
    if link is None:
        link = ImportRequestExporter(import_request_id=request.id, exporter_id=exporter.id)
        db.add(link)
    link.exporter_id = exporter.id
    link.exporter_company = company
    link.status = ExporterLinkStatus.PENDING_CONFIRMATION
    link.requested_at = now
    link.responded_at = None
    if not request.exporter_name:
        request.exporter_name = company
    await db.flush()
    audit_service.record(
        db,
        "trade.exporter_link_requested",
        actor_id=user.id,
        target_user_id=exporter.id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={"exporter_id": str(exporter.id)},
    )
    await notification_service.notify(
        db,
        [exporter.id],
        "exporter_link_requested",
        f"{request.importer_company} linked you to {request.reference}",
        f"Please confirm that you are the exporter for “{request.title}”.",
        link={"page": "BuyerRequests", "id": str(request.id)},
        entity_type="import_request",
        entity_id=request.id,
        event_key=f"link:{now.isoformat()}",
    )
    return request


async def unlink_exporter(
    db: AsyncSession, user: User, request_id: uuid.UUID, ip: str | None
) -> ImportRequest:
    request = await own_request(db, user, request_id, for_update=True)
    link = await db.scalar(
        select(ImportRequestExporter).where(ImportRequestExporter.import_request_id == request.id)
    )
    if link is None:
        raise AppError(404, "NOT_FOUND", "No exporter is linked to this request.")
    if link.status is ExporterLinkStatus.CONFIRMED:
        raise AppError(
            409, "EXPORTER_ALREADY_CONFIRMED", "A confirmed exporter link stays on record."
        )
    await db.delete(link)
    audit_service.record(
        db,
        "trade.exporter_link_removed",
        actor_id=user.id,
        target_user_id=link.exporter_id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
    )
    return request


async def exporter_requests(db: AsyncSession, user: User) -> list[ExporterRequestOut]:
    if user.role is not Role.EXPORTER:
        return []
    rows = await db.execute(
        select(ImportRequest, ImportRequestExporter)
        .join(ImportRequestExporter, ImportRequestExporter.import_request_id == ImportRequest.id)
        .where(ImportRequestExporter.exporter_id == user.id)
        .order_by(ImportRequestExporter.requested_at.desc())
        .limit(200)
    )
    return [
        ExporterRequestOut(
            id=r.id,
            reference=r.reference,
            importer_company=r.importer_company,
            title=r.title,
            hs_code=r.hs_code,
            port_of_entry=PORT_LABELS[r.port_of_entry],
            origin_country=r.origin_country,
            status=r.status,
            link_status=link.status,
            requested_at=link.requested_at,
            responded_at=link.responded_at,
        )
        for r, link in rows
    ]


async def answer_link(
    db: AsyncSession, user: User, request_id: uuid.UUID, confirm: bool, ip: str | None
) -> None:
    link = None
    if user.role is Role.EXPORTER:
        link = await db.scalar(
            select(ImportRequestExporter)
            .where(
                ImportRequestExporter.import_request_id == request_id,
                ImportRequestExporter.exporter_id == user.id,
            )
            .with_for_update()
        )
    if link is None:
        raise _not_found()
    if link.status is not ExporterLinkStatus.PENDING_CONFIRMATION:
        raise AppError(409, "LINK_ALREADY_ANSWERED", "You have already answered this request.")
    answered_at = now_utc()
    link.status = ExporterLinkStatus.CONFIRMED if confirm else ExporterLinkStatus.DECLINED
    link.responded_at = answered_at
    request = await db.get(ImportRequest, request_id)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    audit_service.record(
        db,
        "trade.exporter_link_confirmed" if confirm else "trade.exporter_link_declined",
        actor_id=user.id,
        target_user_id=request.importer_id,
        ip=ip,
        entity_type="import_request",
        entity_id=request_id,
    )
    await notification_service.notify(
        db,
        [request.importer_id],
        "exporter_link_answered",
        f"{link.exporter_company} {'confirmed' if confirm else 'declined'} {request.reference}",
        "",
        link={"page": "Documents", "id": str(request.id)},
        entity_type="import_request",
        entity_id=request.id,
        event_key=f"answer:{answered_at.isoformat()}",
    )


# ---- documents ----------------------------------------------------------------------------


async def upload_document(
    db: AsyncSession,
    user: User,
    request_id: uuid.UUID,
    document_type: str,
    upload: UploadFile,
    replace_document_id: uuid.UUID | None,
    ip: str | None,
) -> TradeDocument:
    request = await own_request(db, user, request_id, for_update=True)
    if request.status in CLOSED_REQUEST:
        raise AppError(
            409, "IMPORT_REQUEST_CLOSED", "Documents can't be added to a closed request."
        )
    kind = trade_document_type(document_type)
    if kind is None:
        message = "Choose a document type from the list."
        raise AppError(422, "VALIDATION_ERROR", message, {"document_type": message})
    document: TradeDocument | None = None
    if replace_document_id is not None:
        document = await db.scalar(
            select(TradeDocument).where(
                TradeDocument.id == replace_document_id,
                TradeDocument.import_request_id == request.id,
                TradeDocument.party == DocumentParty.IMPORTER,
                TradeDocument.removed_at.is_(None),
            )
        )
        if document is None:
            raise _not_found("Document")
        if document.document_type is not kind:
            message = "A replacement must be the same document type."
            raise AppError(422, "VALIDATION_ERROR", message, {"document_type": message})
    # Without replace_document_id the file is a new document: a type may have several files.
    stored = await store_upload(
        db,
        upload,
        key_prefix=f"trade/{request.id}/{kind.value.lower()}",
        max_bytes=get_settings().MAX_TRADE_DOCUMENT_BYTES,
    )
    if document is None:
        document = TradeDocument(
            import_request_id=request.id,
            document_type=kind,
            party=DocumentParty.IMPORTER,
            owner_id=user.id,
            category=document_category(kind),
        )
        db.add(document)
        await db.flush()
        number = 1
    else:
        number = (
            await db.scalar(
                select(func.max(TradeDocumentVersion.version)).where(
                    TradeDocumentVersion.document_id == document.id
                )
            )
            or 0
        ) + 1
    version = TradeDocumentVersion(
        document_id=document.id,
        version=number,
        storage_key=stored.key,
        original_filename=stored.filename,
        content_type=stored.content_type,
        size_bytes=stored.size,
        sha256=stored.sha256,
        uploaded_by=user.id,
    )
    db.add(version)
    await db.flush()
    document.current_version_id = version.id
    document.submitted_at = None  # a new version must be verified again
    document.updated_at = now_utc()
    audit_service.record(
        db,
        "trade.document_uploaded" if number == 1 else "trade.document_version_added",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={
            "import_request": request.reference,
            "type": kind.value,
            "version": number,
            "size": stored.size,
            "sha256": stored.sha256,
        },
    )
    agent_ids = list(
        await db.scalars(
            select(CnfAssignment.agent_id).where(
                CnfAssignment.import_request_id == request.id,
                CnfAssignment.status == AssignmentStatus.ACCEPTED,
            )
        )
    )
    if agent_ids:
        await notification_service.notify(
            db,
            agent_ids,
            "document_updated",
            f"New {TRADE_DOCUMENT_LABELS[kind]} for {request.reference}",
            f"Version {number}: {stored.filename}",
            link={"page": "Clearance", "id": str(request.id)},
            entity_type="trade_document",
            entity_id=document.id,
            event_key=str(version.id),
        )
    return document


async def remove_document(
    db: AsyncSession, user: User, document_id: uuid.UUID, ip: str | None
) -> None:
    document, request = await readable_document(db, user, document_id)
    if request.importer_id != user.id:
        raise _not_found("Document")
    if request.status in CLOSED_REQUEST:
        raise AppError(
            409, "IMPORT_REQUEST_CLOSED", "Documents of a closed request stay on record."
        )
    if document.removed_at is not None:
        return
    document.removed_at = now_utc()
    document.removed_by = user.id
    audit_service.record(
        db,
        "trade.document_removed",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={"import_request": request.reference, "type": document.document_type.value},
    )


async def read_version(
    db: AsyncSession,
    user: User,
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    ip: str | None,
) -> tuple[bytes, TradeDocumentVersion]:
    document, request = await readable_document(db, user, document_id)
    version = await db.scalar(
        select(TradeDocumentVersion).where(
            TradeDocumentVersion.id == version_id, TradeDocumentVersion.document_id == document.id
        )
    )
    if version is None:
        raise _not_found("Document version")
    data = await read_file(version.storage_key)
    audit_service.record(
        db,
        "trade.document_downloaded",
        actor_id=user.id,
        target_user_id=request.importer_id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={
            "version": version.version,
            "reader_role": user.role.value,
            "import_request": request.reference,
        },
    )
    return data, version


def _issue_out(
    issue: dict[str, Any],
    corrections: list[DocumentCorrection],
    reviews: list[HumanReviewOut],
) -> IssueOut:
    mine = [c for c in corrections if c.issue_id == issue["id"]]
    issue_reviews = [r for r in reviews if r.issue_id == issue["id"]]
    return IssueOut(
        id=issue["id"],
        field=issue["field"],
        extracted_value=issue.get("extractedValue"),
        expected_value=issue.get("expectedValue"),
        explanation=issue["explanation"],
        source_document=issue.get("sourceDocument"),
        page=issue.get("page"),
        kind=issue.get("kind"),
        can_suggest=issue.get("kind") is None
        or local_engine.suggestion_for(issue, "document") is not None,
        resolved=bool(mine) or any(r.status == "COMPLETED" for r in issue_reviews),
        corrections=[
            CorrectionOut(
                original_value=c.original_value,
                suggested_value=c.suggested_value,
                explanation=c.explanation,
                confirmed_at=c.confirmed_at,
            )
            for c in mine
        ],
        human_reviews=issue_reviews,
    )


async def _jobs_by_id(db: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, AiJob]:
    if not ids:
        return {}
    return {j.id: j for j in await db.scalars(select(AiJob).where(AiJob.id.in_(ids)))}


async def documents_out(
    db: AsyncSession,
    request: ImportRequest,
    *,
    include_removed: bool = False,
    seen: dict[uuid.UUID, uuid.UUID] | None = None,
) -> list[TradeDocumentOut]:
    """Documents with versions, verification history, corrections and human reviews
    (a fixed number of queries, whatever the number of documents)."""
    stmt = select(TradeDocument).where(
        TradeDocument.import_request_id == request.id,
        TradeDocument.party == DocumentParty.IMPORTER,
    )
    if not include_removed:
        stmt = stmt.where(TradeDocument.removed_at.is_(None))
    documents = list(await db.scalars(stmt.order_by(TradeDocument.created_at)))
    if not documents:
        return []
    versions = list(
        await db.scalars(
            select(TradeDocumentVersion)
            .where(TradeDocumentVersion.document_id.in_([d.id for d in documents]))
            .order_by(TradeDocumentVersion.version)
        )
    )
    version_ids = [v.id for v in versions]
    verifications = list(
        await db.scalars(
            select(DocumentVerification)
            .where(DocumentVerification.version_id.in_(version_ids))
            .order_by(DocumentVerification.recorded_at)
        )
    )
    corrections = (
        list(
            await db.scalars(
                select(DocumentCorrection).where(
                    DocumentCorrection.verification_id.in_([v.id for v in verifications])
                )
            )
        )
        if verifications
        else []
    )
    reviews = list(
        await db.scalars(
            select(HumanReviewRequest)
            .where(HumanReviewRequest.document_version_id.in_(version_ids))
            .order_by(HumanReviewRequest.created_at)
        )
    )
    job_map = await _jobs_by_id(
        db,
        [v.ai_job_id for v in verifications if v.ai_job_id]
        + [r.ai_job_id for r in reviews if r.ai_job_id],
    )
    out = []
    for document in documents:
        doc_versions = [v for v in versions if v.document_id == document.id]
        doc_version_ids = {v.id for v in doc_versions}
        doc_reviews = [
            review_out(r, job_map.get(r.ai_job_id) if r.ai_job_id else None)
            for r in reviews
            if r.document_version_id in doc_version_ids
        ]
        history = []
        for v in verifications:
            if v.version_id not in doc_version_ids:
                continue
            job = job_map.get(v.ai_job_id) if v.ai_job_id else None
            history.append(
                VerificationOut(
                    id=v.id,
                    version_id=v.version_id,
                    status=v.status.value,
                    identified_document_type=v.identified_document_type,
                    missing_documents=list(v.missing_documents or []),
                    issues=[
                        _issue_out(
                            i, [c for c in corrections if c.verification_id == v.id], doc_reviews
                        )
                        for i in v.issues
                    ],
                    engine=v.engine,
                    extracted_fields=dict(v.extracted_fields or {}),
                    notes=list(v.notes or []),
                    recorded_at=v.recorded_at,
                    job_id=v.ai_job_id,
                    job_status=job.status.value if job else None,
                    job_error=job.error_message if job else None,
                )
            )
        current = [h for h in history if h.version_id == document.current_version_id]
        out.append(
            TradeDocumentOut(
                id=document.id,
                import_request_id=document.import_request_id,
                document_type=TRADE_DOCUMENT_LABELS[document.document_type],
                current_version_id=document.current_version_id,
                submitted_at=document.submitted_at,
                removed_at=document.removed_at,
                versions=[
                    VersionOut(
                        id=v.id,
                        version=v.version,
                        filename=v.original_filename,
                        size=v.size_bytes,
                        content_type=v.content_type,
                        uploaded_at=v.created_at,
                    )
                    for v in doc_versions
                ],
                verification=current[-1] if current else None,
                history=history,
                new_since_seen=(seen.get(document.id) != document.current_version_id)
                if seen is not None
                else None,
            )
        )
    return out


async def document_list(db: AsyncSession, request: ImportRequest) -> DocumentListOut:
    documents = await documents_out(db, request)
    required = await settings_service.required_trade_documents(db)
    present = {d.document_type for d in documents if d.versions}
    labels = [TRADE_DOCUMENT_LABELS[t] for t in required]
    reported: list[str] = []
    for d in documents:
        if d.verification and d.verification.missing_documents:
            reported = d.verification.missing_documents
    return DocumentListOut(
        import_request_id=request.id,
        reference=request.reference,
        documents=documents,
        required_types=labels,
        missing_types=[label for label in labels if label not in present],
        reported_missing=reported,
    )


# ---- verification, corrections --------------------------------------------------------------


async def _queue_verification(
    db: AsyncSession, user: User, document: TradeDocument, ip: str | None
) -> AiJob:
    if document.current_version_id is None:
        raise AppError(409, "NO_FILE", "Upload a file first.")
    jobs.require_configured("document_verification")
    verification = DocumentVerification(
        version_id=document.current_version_id,
        status=VerificationResult.PROCESSING,
        engine="external",
        requested_by=user.id,
    )
    db.add(verification)
    await db.flush()
    job = await jobs.enqueue(
        db,
        AiJobKind.DOCUMENT_VERIFICATION,
        user,
        entity_type="trade_document",
        entity_id=document.id,
        payload={
            "version_id": str(document.current_version_id),
            "verification_id": str(verification.id),
        },
        ip=ip,
    )
    verification.ai_job_id = job.id
    document.submitted_at = now_utc()
    return job


async def _queue_local_run(
    db: AsyncSession,
    user: User,
    request: ImportRequest,
    documents: list[TradeDocument],
    ip: str | None,
) -> AiJob:
    """One built-in run: every current file of the request is read for the cross-document
    checks; a verification record is written for each document in `documents`."""
    documents = [d for d in documents if d.current_version_id is not None]
    created = [
        DocumentVerification(
            version_id=document.current_version_id,
            status=VerificationResult.PROCESSING,
            engine=local_engine.ENGINE_NAME,
            requested_by=user.id,
        )
        for document in documents
    ]
    db.add_all(created)
    await db.flush()
    targets = [
        {
            "document_id": str(document.id),
            "version_id": str(document.current_version_id),
            "verification_id": str(verification.id),
        }
        for document, verification in zip(documents, created, strict=True)
    ]
    job = await jobs.enqueue(
        db,
        AiJobKind.DOCUMENT_VERIFICATION,
        user,
        entity_type="import_request",
        entity_id=request.id,
        payload={"engine": jobs.LOCAL, "import_request_id": str(request.id), "targets": targets},
        ip=ip,
    )
    now = now_utc()
    for verification, document in zip(created, documents, strict=True):
        verification.ai_job_id = job.id
        document.submitted_at = now
    return job


async def _running_verification(db: AsyncSession, request: ImportRequest) -> bool:
    found = await db.scalar(
        select(DocumentVerification.id)
        .join(TradeDocument, TradeDocument.current_version_id == DocumentVerification.version_id)
        .where(
            TradeDocument.import_request_id == request.id,
            TradeDocument.party == DocumentParty.IMPORTER,
            TradeDocument.removed_at.is_(None),
            DocumentVerification.status == VerificationResult.PROCESSING,
        )
        .limit(1)
    )
    return found is not None


def _no_engine() -> AppError:
    return AppError(503, "AI_SERVICE_NOT_CONFIGURED", jobs.NOT_CONFIGURED["document_verification"])


async def verify_document(
    db: AsyncSession, user: User, document_id: uuid.UUID, ip: str | None
) -> AiJob:
    document, request = await readable_document(db, user, document_id)
    if request.importer_id != user.id or document.removed_at is not None:
        raise _not_found("Document")
    await own_request(db, user, request.id, for_update=True)  # serialise repeated clicks
    if await _running_verification(db, request):
        raise AppError(409, "VERIFICATION_RUNNING", "Verification is already running.")
    engine = verification_engine()
    if engine == "local":
        if document.current_version_id is None:
            raise AppError(409, "NO_FILE", "Upload a file first.")
        return await _queue_local_run(db, user, request, [document], ip)
    if engine is None:
        raise _no_engine()
    return await _queue_verification(db, user, document, ip)


async def agent_verify_document(
    db: AsyncSession, user: User, document_id: uuid.UUID, ip: str | None
) -> AiJob:
    """AI Check by the C&F agent of an accepted case, on one of the importer's documents.
    Same engine and records as the importer's own verification; the result is shared."""
    if user.role is not Role.CNF_AGENT:
        raise _not_found("Document")
    document, request = await readable_document(db, user, document_id)
    if document.party is not DocumentParty.IMPORTER or document.removed_at is not None:
        raise _not_found("Document")
    accepted = await db.scalar(
        select(CnfAssignment.id).where(
            CnfAssignment.import_request_id == request.id,
            CnfAssignment.agent_id == user.id,
            CnfAssignment.status == AssignmentStatus.ACCEPTED,
        )
    )
    if accepted is None:
        raise AppError(
            409, "ASSIGNMENT_NOT_ACTIVE", "AI Check is available while your assignment is accepted."
        )
    # Serialise repeated clicks (the importer's own runs lock the same row).
    await db.execute(
        select(ImportRequest.id).where(ImportRequest.id == request.id).with_for_update()
    )
    if await _running_verification(db, request):
        raise AppError(409, "VERIFICATION_RUNNING", "Verification is already running.")
    engine = verification_engine()
    if engine == "local":
        if document.current_version_id is None:
            raise AppError(409, "NO_FILE", "Upload a file first.")
        return await _queue_local_run(db, user, request, [document], ip)
    if engine is None:
        raise _no_engine()
    return await _queue_verification(db, user, document, ip)


async def document_validation(db: AsyncSession, request: ImportRequest) -> DocumentValidationOut:
    """Only stored files count: an upload that failed or is still running never reaches here."""
    required = await settings_service.required_trade_documents(db)
    uploaded = set(
        await db.scalars(
            select(TradeDocument.document_type).where(
                TradeDocument.import_request_id == request.id,
                TradeDocument.party == DocumentParty.IMPORTER,
                TradeDocument.removed_at.is_(None),
                TradeDocument.current_version_id.is_not(None),
            )
        )
    )
    missing = [TRADE_DOCUMENT_LABELS[t] for t in required if t not in uploaded]
    return DocumentValidationOut(
        complete=not missing,
        required_types=[TRADE_DOCUMENT_LABELS[t] for t in required],
        uploaded_types=[TRADE_DOCUMENT_LABELS[t] for t in IMPORTER_DOCUMENT_TYPES if t in uploaded],
        missing_types=missing,
        message=None
        if not missing
        else "Please upload all required documents before starting AI verification. "
        f"Missing: {', '.join(missing)}.",
    )


async def submit_request(
    db: AsyncSession, user: User, request_id: uuid.UUID, ip: str | None
) -> tuple[ImportRequest, list[AiJob]]:
    """Start AI Verification: every required type needs a stored file; one run at a time."""
    request = await own_request(db, user, request_id, for_update=True)
    if request.status in CLOSED_REQUEST:
        raise AppError(409, "IMPORT_REQUEST_CLOSED", "This import request is closed.")
    validation = await document_validation(db, request)
    if not validation.complete:
        raise AppError(
            409,
            "DOCUMENTS_MISSING",
            validation.message or "Upload the remaining required documents first.",
            {f"documents.{t}": f"Upload the {t}." for t in validation.missing_types},
        )
    if await _running_verification(db, request):
        raise AppError(409, "VERIFICATION_RUNNING", "Verification is already running.")
    request.submitted_at = now_utc()
    queued: list[AiJob] = []
    engine = verification_engine()
    if engine == "local":
        documents = list(
            await db.scalars(
                select(TradeDocument)
                .where(
                    TradeDocument.import_request_id == request.id,
                    TradeDocument.party == DocumentParty.IMPORTER,
                    TradeDocument.removed_at.is_(None),
                    TradeDocument.current_version_id.is_not(None),
                )
                .order_by(TradeDocument.created_at)
            )
        )
        queued.append(await _queue_local_run(db, user, request, documents, ip))
    elif engine == "external":
        listing = await document_list(db, request)
        for item in listing.documents:
            status = item.verification.status if item.verification else None
            if status in (None, "FAILED"):
                document = await db.get(TradeDocument, item.id)
                if document is None:  # pragma: no cover - guarded above
                    raise RuntimeError("document is missing")
                queued.append(await _queue_verification(db, user, document, ip))
    audit_service.record(
        db,
        "trade.documents_submitted",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={"verifications_queued": len(queued), "engine": engine},
    )
    return request, queued


async def _own_verification(
    db: AsyncSession, user: User, verification_id: uuid.UUID, issue_id: str | None
) -> DocumentVerification:
    row = (
        await db.execute(
            select(DocumentVerification)
            .join(TradeDocumentVersion, TradeDocumentVersion.id == DocumentVerification.version_id)
            .join(TradeDocument, TradeDocument.id == TradeDocumentVersion.document_id)
            .join(ImportRequest, ImportRequest.id == TradeDocument.import_request_id)
            .where(DocumentVerification.id == verification_id, ImportRequest.importer_id == user.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise _not_found("Verification")
    if issue_id is not None and not any(i.get("id") == issue_id for i in row.issues):
        raise _not_found("Issue")
    return row


def _engine_payload(verification: DocumentVerification) -> dict[str, str]:
    """Corrections go to the engine that found the issue."""
    return {"engine": jobs.LOCAL} if verification.engine == local_engine.ENGINE_NAME else {}


async def suggest_correction(
    db: AsyncSession, user: User, verification_id: uuid.UUID, issue_id: str, ip: str | None
) -> AiJob:
    verification = await _own_verification(db, user, verification_id, issue_id)
    job = await jobs.enqueue(
        db,
        AiJobKind.CORRECTION_SUGGEST,
        user,
        entity_type="document_verification",
        entity_id=verification.id,
        payload={
            "verification_id": str(verification.id),
            "issue_id": issue_id,
            **_engine_payload(verification),
        },
        ip=ip,
    )
    audit_service.record(
        db,
        "trade.correction_suggested",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="document_verification",
        entity_id=verification.id,
        details={"issue_id": issue_id, "job_id": str(job.id)},
    )
    return job


async def confirm_correction(
    db: AsyncSession,
    user: User,
    verification_id: uuid.UUID,
    issue_id: str,
    suggestion_job_id: uuid.UUID,
    ip: str | None,
) -> AiJob:
    verification = await _own_verification(db, user, verification_id, issue_id)
    suggestion = await db.scalar(
        select(AiJob).where(
            AiJob.id == suggestion_job_id,
            AiJob.requested_by == user.id,
            AiJob.kind == AiJobKind.CORRECTION_SUGGEST,
        )
    )
    if (
        suggestion is None
        or suggestion.status is not AiJobStatus.SUCCEEDED
        or suggestion.payload.get("verification_id") != str(verification.id)
        or suggestion.payload.get("issue_id") != issue_id
        or not suggestion.result
    ):
        raise AppError(409, "NO_SUGGESTION", "Ask for an AI suggestion for this issue first.")
    return await jobs.enqueue(
        db,
        AiJobKind.CORRECTION_CONFIRM,
        user,
        entity_type="document_verification",
        entity_id=verification.id,
        payload={
            "verification_id": str(verification.id),
            "issue_id": issue_id,
            "suggestion": suggestion.result,
            "suggestion_job_id": str(suggestion.id),
            **_engine_payload(verification),
        },
        ip=ip,
    )


# ---- human review ----------------------------------------------------------------------------


async def human_review_fee(db: AsyncSession) -> tuple[int, str]:
    return int(await settings_service.get(db, "human_review_fee_minor")), "BDT"


async def request_human_review(
    db: AsyncSession, user: User, data: HumanReviewIn, idempotency_key: str | None, ip: str | None
) -> HumanReviewRequest:
    """Tradexa charges the fee from settings, then hands the paid request to the review
    service. A repeated Idempotency-Key returns the first request."""
    from app.services.application_service import _IDEMPOTENCY_KEY

    if idempotency_key is not None and not _IDEMPOTENCY_KEY.match(idempotency_key):
        message = "The Idempotency-Key header must be 1-64 letters, digits or - _ . :"
        raise AppError(400, "BAD_REQUEST", message)
    settings = get_settings()
    if data.simulate_failure and settings.PAYMENT_PROVIDER != "mock":
        raise AppError(400, "BAD_REQUEST", "simulate_failure is only available in test mode.")
    jobs.require_configured("human_review")
    document, request = await readable_document(db, user, data.document_id)
    if request.importer_id != user.id or document.current_version_id is None:
        raise _not_found("Document")
    await own_request(db, user, request.id, for_update=True)  # serialise repeated clicks
    if idempotency_key is not None:
        repeated = await db.scalar(
            select(HumanReviewRequest).where(
                HumanReviewRequest.requested_by == user.id,
                HumanReviewRequest.idempotency_key == idempotency_key,
            )
        )
        if repeated is not None:
            return repeated
    if data.verification_id is not None:
        await _own_verification(db, user, data.verification_id, data.issue_id)
    fee, currency = await human_review_fee(db)
    review = HumanReviewRequest(
        import_request_id=request.id,
        document_version_id=document.current_version_id,
        verification_id=data.verification_id,
        issue_id=data.issue_id,
        requested_by=user.id,
        status=HumanReviewStatus.AWAITING_PAYMENT,
        fee_minor=fee,
        currency=currency,
        idempotency_key=idempotency_key,
    )
    db.add(review)
    await db.flush()
    provider = get_provider(settings, simulate_failure=data.simulate_failure)
    payment = Payment(
        purpose=PaymentPurpose.HUMAN_REVIEW,
        human_review_request_id=review.id,
        payer_id=user.id,
        is_test=provider.name == "mock",
        method=DISPLAY_TO_PAYMENT_METHOD[data.method],
        status=PaymentStatus.PENDING,
        amount_minor=fee,  # from platform settings, never from the client
        currency=currency,
        provider=provider.name,
        idempotency_key=idempotency_key,
    )
    db.add(payment)
    await db.flush()
    result = await provider.charge(payment, review)
    payment.status = result.status
    payment.provider_ref = result.provider_ref
    payment.failure_reason = result.failure_reason
    audit_service.record(
        db,
        "trade.human_review_payment_succeeded"
        if result.status is PaymentStatus.SUCCEEDED
        else "trade.human_review_payment_failed",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="payment",
        entity_id=payment.id,
        details={
            "amount_minor": fee,
            "currency": currency,
            "provider": provider.name,
            "is_test": payment.is_test,
            "review_id": str(review.id),
        },
    )
    if result.status is not PaymentStatus.SUCCEEDED:
        review.status = HumanReviewStatus.CANCELLED
        await db.flush()
        failures = (
            await db.scalar(
                select(func.count())
                .select_from(Payment)
                .join(HumanReviewRequest, HumanReviewRequest.id == Payment.human_review_request_id)
                .where(
                    HumanReviewRequest.document_version_id == document.current_version_id,
                    Payment.payer_id == user.id,
                    Payment.status == PaymentStatus.FAILED,
                )
            )
            or 0
        )
        if failures >= 3:
            await notification_service.notify_admins(
                db,
                "payment_failed_repeatedly",
                "Human review payment failed 3 times",
                f"{request.importer_company} could not pay for a document review on "
                f"{request.reference}.",
                link={"page": "AdminTrades", "id": str(request.id)},
                entity_type="trade_document_version",
                entity_id=document.current_version_id,
                event_key="payment_failed:3",
            )
        message = result.failure_reason or "The payment failed. Please try again."
        raise AppError(402, "PAYMENT_FAILED", message, persist=True)
    payment.paid_at = now_utc()
    job = await jobs.enqueue(
        db,
        AiJobKind.HUMAN_REVIEW_REQUEST,
        user,
        entity_type="human_review",
        entity_id=review.id,
        payload={"review_id": str(review.id)},
        ip=ip,
    )
    review.ai_job_id = job.id
    audit_service.record(
        db,
        "trade.human_review_requested",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="human_review",
        entity_id=review.id,
        details={"import_request": request.reference, "issue_id": data.issue_id},
    )
    return review


async def own_review(db: AsyncSession, user: User, review_id: uuid.UUID) -> HumanReviewRequest:
    review = await db.scalar(
        select(HumanReviewRequest).where(
            HumanReviewRequest.id == review_id, HumanReviewRequest.requested_by == user.id
        )
    )
    if review is None:
        raise _not_found("Human review")
    return review


async def refresh_review(
    db: AsyncSession, user: User, review_id: uuid.UUID, ip: str | None
) -> AiJob:
    review = await own_review(db, user, review_id)
    if not review.external_review_id:
        raise AppError(
            409, "REVIEW_NOT_CREATED", "The review hasn't reached the review service yet."
        )
    job = await jobs.enqueue(
        db,
        AiJobKind.HUMAN_REVIEW_STATUS,
        user,
        entity_type="human_review",
        entity_id=review.id,
        payload={"review_id": str(review.id)},
        ip=ip,
    )
    review.ai_job_id = job.id
    return job


def review_out(review: HumanReviewRequest, job: AiJob | None = None) -> HumanReviewOut:
    return HumanReviewOut(
        id=review.id,
        issue_id=review.issue_id,
        status=review.status.value,
        fee=review.fee_minor,
        currency=review.currency,
        reviewer=review.reviewer_name,
        comments=review.comments,
        corrected_result=review.corrected_result,
        created_at=review.created_at,
        job_id=review.ai_job_id,
        job_status=job.status.value if job else None,
    )


def licence_valid(expiry: date | None) -> bool | None:
    if expiry is None:
        return None
    from app.schemas.application import today_bd

    return expiry >= today_bd()
