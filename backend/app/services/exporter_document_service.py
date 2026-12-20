"""The exporter's Document Center: documents organised per confirmed order, in two tabs
(Transaction / Shipment), uploaded one at a time as they become available, plus AI Check.

Exporter documents live in the same trade_documents / trade_document_versions tables as the
importer's (same storage, versions and verification records) but with party EXPORTER: only
their owner reads them, and the importer sees one only after an explicit share. Documents
the importer shares appear in the matching tab as RECEIVED, by reference (never copied).
Business registration documents are never part of an order.
"""

import uuid
from datetime import date
from typing import Any

from fastapi import UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AiJob,
    AiJobKind,
    DocumentCategory,
    DocumentIssuer,
    DocumentParty,
    DocumentReview,
    DocumentReviewStatus,
    DocumentShare,
    DocumentVerification,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    ImportRequestStatus,
    Role,
    ShareStatus,
    TradeDocument,
    TradeDocumentType,
    TradeDocumentVersion,
    TradeRequest,
    User,
    VerificationResult,
    VerificationRun,
    VerificationRunStatus,
)
from app.schemas.common import (
    DOCUMENT_CATEGORY_LABELS,
    DOCUMENT_ISSUER_LABELS,
    EXPORTER_DOCUMENT_TYPES,
    ISSUED_BY_BUYER_SIDE,
    TRADE_DOCUMENT_LABELS,
    document_category,
    exporter_document_type,
)
from app.schemas.exporter import (
    AiCheckIn,
    AiCheckItemOut,
    AiCheckRunOut,
    AiCheckSummary,
    DocumentCategoryOut,
    DocumentPatchIn,
    DocumentTypeOut,
    ExporterDocumentListOut,
    ExporterDocumentOut,
    OrderOut,
    PartyOut,
    ShareSummaryOut,
)
from app.schemas.trade import VerificationOut, VersionOut
from app.services import activity_service, audit_service, trade_service
from app.services.ai import jobs
from app.services.uploads import read_file, store_upload
from app.services.verification import engine as local_engine

DISCLAIMER = (
    "AI Check extracts information, validates fields and compares the available documents "
    "with each other. It does not prove that a document is authentic and is not an official "
    "customs, bank or regulatory decision."
)
STATUS_LABELS = {
    "NOT_UPLOADED": "Not uploaded",
    "UPLOADED": "Uploaded",
    "RECEIVED": "Received",
    "PROCESSING": "Processing",
    "VERIFIED": "Verified",
    "DISCREPANCY_FOUND": "Discrepancy found",
    "PENDING_MANUAL_REVIEW": "Pending manual review",
    "REJECTED": "Rejected",
    "RESUBMISSION_REQUIRED": "Resubmission required",
    "CHECK_FAILED": "Uploaded · AI Check didn't finish",
}
_FROM_RESULT = {
    VerificationResult.PROCESSING: "PROCESSING",
    VerificationResult.VERIFIED: "VERIFIED",
    VerificationResult.ISSUES_FOUND: "DISCREPANCY_FOUND",
    VerificationResult.PENDING_REVIEW: "PENDING_MANUAL_REVIEW",
    VerificationResult.FAILED: "CHECK_FAILED",
}
RUN_STATUS_LABELS = {
    VerificationRunStatus.PROCESSING: "Running",
    VerificationRunStatus.COMPLETED: "Completed",
    VerificationRunStatus.FAILED: "Didn't finish",
}
# Reported after an AI Check as "may still be needed", never counted as defects: which ones
# apply depends on the payment terms, the shipment method and the destination.
_TYPICAL: dict[DocumentCategory, list[tuple[TradeDocumentType, ...]]] = {
    DocumentCategory.TRANSACTION: [
        (TradeDocumentType.PROFORMA_INVOICE, TradeDocumentType.SALES_CONTRACT),
        (TradeDocumentType.PURCHASE_ORDER, TradeDocumentType.LETTER_OF_CREDIT),
        (TradeDocumentType.COMMERCIAL_INVOICE,),
    ],
    DocumentCategory.SHIPMENT: [
        (TradeDocumentType.PACKING_LIST,),
        (TradeDocumentType.EXP_FORM, TradeDocumentType.EXP_FORM_BANK_CERTIFIED),
        (TradeDocumentType.BILL_OF_LADING, TradeDocumentType.AIRWAY_BILL),
        (TradeDocumentType.CERTIFICATE_OF_ORIGIN,),
    ],
}
_BANK_TYPES = frozenset(
    {
        TradeDocumentType.LC_AMENDMENT_ADVICE,
        TradeDocumentType.EXPORT_LC_ADVICE,
        TradeDocumentType.BILL_NEGOTIATION_ADVICE,
        TradeDocumentType.DISCREPANCY_NOTICE,
        TradeDocumentType.PAYMENT_ADVICE,
        TradeDocumentType.EXP_FORM_BANK_CERTIFIED,
    }
)


def _not_found(what: str = "Order") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def require_exporter(user: User) -> None:
    if user.role is not Role.EXPORTER:
        raise AppError(403, "FORBIDDEN", "This Document Center is for exporters.")


async def exporter_order(
    db: AsyncSession, user: User, request_id: uuid.UUID, *, for_update: bool = False
) -> ImportRequest:
    """An order the exporter is confirmed on; anything else is 404."""
    require_exporter(user)
    stmt = (
        select(ImportRequest)
        .join(ImportRequestExporter, ImportRequestExporter.import_request_id == ImportRequest.id)
        .where(
            ImportRequest.id == request_id,
            ImportRequestExporter.exporter_id == user.id,
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
        )
    )
    if for_update:
        stmt = stmt.with_for_update(of=ImportRequest)
    request = await db.scalar(stmt)
    if request is None:
        raise _not_found()
    return request


def _live_share(now: Any = None) -> Any:
    now = now or now_utc()
    return (DocumentShare.status != ShareStatus.REVOKED) & or_(
        DocumentShare.expires_at.is_(None), DocumentShare.expires_at > now
    )


# ---- orders -----------------------------------------------------------------------------------


async def orders(db: AsyncSession, user: User) -> list[OrderOut]:
    require_exporter(user)
    rows = list(
        await db.scalars(
            select(ImportRequest)
            .join(
                ImportRequestExporter, ImportRequestExporter.import_request_id == ImportRequest.id
            )
            .where(
                ImportRequestExporter.exporter_id == user.id,
                ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
            )
            .order_by(ImportRequest.created_at.desc())
        )
    )
    return await _orders_out(db, user, rows)


async def _orders_out(db: AsyncSession, user: User, rows: list[ImportRequest]) -> list[OrderOut]:
    ids = [r.id for r in rows]
    if not ids:
        return []
    counts: dict[tuple[uuid.UUID, DocumentCategory], int] = {}
    for rid, category, n in await db.execute(
        select(TradeDocument.import_request_id, TradeDocument.category, func.count())
        .where(
            TradeDocument.import_request_id.in_(ids),
            TradeDocument.party == DocumentParty.EXPORTER,
            TradeDocument.owner_id == user.id,
            TradeDocument.removed_at.is_(None),
        )
        .group_by(TradeDocument.import_request_id, TradeDocument.category)
    ):
        counts[(rid, category)] = int(n)
    received = dict(
        (
            await db.execute(
                select(DocumentShare.import_request_id, func.count())
                .where(
                    DocumentShare.import_request_id.in_(ids),
                    DocumentShare.recipient_id == user.id,
                    _live_share(),
                )
                .group_by(DocumentShare.import_request_id)
            )
        ).all()
    )
    trades = dict(
        (
            await db.execute(
                select(TradeRequest.import_request_id, TradeRequest.reference).where(
                    TradeRequest.import_request_id.in_(ids)
                )
            )
        ).all()
    )
    return [
        OrderOut(
            id=r.id,
            reference=r.reference,
            title=r.title,
            status=r.status.value,
            importer=PartyOut(id=r.importer_id, company=r.importer_company),
            trade_request_reference=trades.get(r.id),
            created_at=r.created_at,
            transaction_count=counts.get((r.id, DocumentCategory.TRANSACTION), 0),
            shipment_count=counts.get((r.id, DocumentCategory.SHIPMENT), 0),
            received_count=int(received.get(r.id, 0)),
        )
        for r in rows
    ]


def _categories() -> list[DocumentCategoryOut]:
    return [
        DocumentCategoryOut(
            code=category.value,
            label=DOCUMENT_CATEGORY_LABELS[category],
            types=[
                DocumentTypeOut(
                    code=t.value,
                    label=TRADE_DOCUMENT_LABELS[t],
                    issued_by_buyer_side=t in ISSUED_BY_BUYER_SIDE,
                )
                for t in types
            ],
        )
        for category, types in EXPORTER_DOCUMENT_TYPES.items()
    ]


# ---- output -------------------------------------------------------------------------------


def _version_out(v: TradeDocumentVersion) -> VersionOut:
    return VersionOut(
        id=v.id,
        version=v.version,
        filename=v.original_filename,
        size=v.size_bytes,
        content_type=v.content_type,
        uploaded_at=v.created_at,
    )


def verification_out(v: DocumentVerification, job: AiJob | None = None) -> VerificationOut:
    return VerificationOut(
        id=v.id,
        version_id=v.version_id,
        status=v.status.value,
        identified_document_type=v.identified_document_type,
        missing_documents=list(v.missing_documents),
        issues=[trade_service._issue_out(i, [], []) for i in v.issues],
        engine=v.engine,
        extracted_fields=dict(v.extracted_fields),
        notes=list(v.notes),
        recorded_at=v.recorded_at,
        job_id=v.ai_job_id,
        job_status=job.status.value if job else None,
        job_error=job.error_message if job else None,
    )


async def _own_documents_out(
    db: AsyncSession, user: User, documents: list[TradeDocument]
) -> list[ExporterDocumentOut]:
    if not documents:
        return []
    doc_ids = [d.id for d in documents]
    versions: dict[uuid.UUID, list[TradeDocumentVersion]] = {}
    for v in await db.scalars(
        select(TradeDocumentVersion)
        .where(TradeDocumentVersion.document_id.in_(doc_ids))
        .order_by(TradeDocumentVersion.version)
    ):
        versions.setdefault(v.document_id, []).append(v)
    current_ids = [d.current_version_id for d in documents if d.current_version_id]
    latest: dict[uuid.UUID, DocumentVerification] = {}
    for check in await db.scalars(
        select(DocumentVerification)
        .where(DocumentVerification.version_id.in_(current_ids))
        .order_by(DocumentVerification.recorded_at)
    ):
        latest[check.version_id] = check  # the last one wins
    job_ids = [c.ai_job_id for c in latest.values() if c.ai_job_id]
    jobs_by_id = {
        j.id: j
        for j in (await db.scalars(select(AiJob).where(AiJob.id.in_(job_ids))) if job_ids else [])
    }
    version_numbers = {v.id: v.version for vs in versions.values() for v in vs}
    # A C&F agent's latest review of the current version (exporter documents shared with it).
    reviewed: dict[uuid.UUID, DocumentReviewStatus] = {}
    if current_ids:
        for review in await db.scalars(
            select(DocumentReview)
            .where(DocumentReview.version_id.in_(current_ids))
            .order_by(DocumentReview.created_at)
        ):
            reviewed[review.version_id] = review.status
    shares: dict[uuid.UUID, list[ShareSummaryOut]] = {}
    for s in await db.scalars(
        select(DocumentShare)
        .where(DocumentShare.document_id.in_(doc_ids), DocumentShare.sender_id == user.id)
        .order_by(DocumentShare.shared_at.desc())
    ):
        if s.document_id is None:  # pragma: no cover - filtered by document_id above
            continue
        status = effective_share_status(s)
        shares.setdefault(s.document_id, []).append(
            ShareSummaryOut(
                share_id=s.id,
                recipient_company=s.recipient_company,
                status=status,
                status_label=SHARE_STATUS_LABELS[status],
                version=version_numbers.get(s.version_id, 0) if s.version_id else 0,
                shared_at=s.shared_at,
            )
        )
    out = []
    for d in documents:
        vs = versions.get(d.id, [])
        current = next((v for v in vs if v.id == d.current_version_id), None)
        verification = latest.get(d.current_version_id) if d.current_version_id else None
        status = (
            "NOT_UPLOADED"
            if current is None
            else _FROM_RESULT[verification.status]
            if verification
            else "UPLOADED"
        )
        if current is not None and reviewed.get(current.id) is (
            DocumentReviewStatus.CORRECTION_REQUIRED
        ):
            status = "RESUBMISSION_REQUIRED"
        out.append(
            ExporterDocumentOut(
                id=d.id,
                origin="OWN",
                import_request_id=d.import_request_id,
                category=d.category.value,
                category_label=DOCUMENT_CATEGORY_LABELS[d.category],
                document_type=TRADE_DOCUMENT_LABELS[d.document_type],
                document_type_code=d.document_type.value,
                issuer=d.issuer.value if d.issuer else None,
                issuer_label=DOCUMENT_ISSUER_LABELS[d.issuer] if d.issuer else None,
                issue_date=d.issue_date,
                expiry_date=d.expiry_date,
                source_label="Uploaded by you",
                sender_company=None,
                share_id=None,
                versions=[_version_out(v) for v in vs],
                current_version=_version_out(current) if current else None,
                status=status,
                status_label=STATUS_LABELS[status],
                verification=verification_out(
                    verification,
                    jobs_by_id.get(verification.ai_job_id),  # type: ignore[arg-type]
                )
                if verification
                else None,
                shared_with=shares.get(d.id, []),
                created_at=d.created_at,
                updated_at=d.updated_at,
            )
        )
    return out


SHARE_STATUS_LABELS = {
    "SHARED": "Shared",
    "DOWNLOADED": "Downloaded",
    "REVOKED": "Revoked",
    "EXPIRED": "Expired",
}


def effective_share_status(share: DocumentShare) -> str:
    if share.status is ShareStatus.REVOKED:
        return "REVOKED"
    if share.expires_at is not None and share.expires_at <= now_utc():
        return "EXPIRED"
    return share.status.value


async def _received_out(
    db: AsyncSession, user: User, request_id: uuid.UUID, category: DocumentCategory | None
) -> list[ExporterDocumentOut]:
    stmt = (
        select(DocumentShare, TradeDocument, TradeDocumentVersion)
        .join(TradeDocument, TradeDocument.id == DocumentShare.document_id)
        .join(TradeDocumentVersion, TradeDocumentVersion.id == DocumentShare.version_id)
        .where(
            DocumentShare.import_request_id == request_id,
            DocumentShare.recipient_id == user.id,
            TradeDocument.removed_at.is_(None),
            _live_share(),
        )
        .order_by(DocumentShare.shared_at.desc())
    )
    if category is not None:
        stmt = stmt.where(TradeDocument.category == category)
    out = []
    for share, document, version in await db.execute(stmt):
        out.append(
            ExporterDocumentOut(
                id=document.id,
                origin="RECEIVED",
                import_request_id=document.import_request_id,
                category=document.category.value,
                category_label=DOCUMENT_CATEGORY_LABELS[document.category],
                document_type=TRADE_DOCUMENT_LABELS[document.document_type],
                document_type_code=document.document_type.value,
                issuer=document.issuer.value if document.issuer else None,
                issuer_label=None,
                issue_date=document.issue_date,
                expiry_date=document.expiry_date,
                source_label=f"Received from {share.sender_company} (importer)",
                sender_company=share.sender_company,
                share_id=share.id,
                versions=[_version_out(version)],
                current_version=_version_out(version),
                status="RECEIVED",
                status_label=STATUS_LABELS["RECEIVED"],
                verification=None,
                shared_with=[],
                created_at=share.shared_at,
                updated_at=share.shared_at,
            )
        )
    return out


def _own_query(user: User, request_id: uuid.UUID) -> Any:
    return select(TradeDocument).where(
        TradeDocument.import_request_id == request_id,
        TradeDocument.party == DocumentParty.EXPORTER,
        TradeDocument.owner_id == user.id,
        TradeDocument.removed_at.is_(None),
    )


async def _running_run(
    db: AsyncSession, user: User, request_id: uuid.UUID
) -> VerificationRun | None:
    run = await db.scalar(
        select(VerificationRun)
        .where(
            VerificationRun.import_request_id == request_id,
            VerificationRun.owner_id == user.id,
            VerificationRun.status == VerificationRunStatus.PROCESSING,
        )
        .order_by(VerificationRun.created_at.desc())
        .limit(1)
    )
    if run is not None:
        await _refresh(db, run)
        if run.status is not VerificationRunStatus.PROCESSING:
            return None
    return run


async def document_list(
    db: AsyncSession, user: User, request_id: uuid.UUID, category: str | None
) -> ExporterDocumentListOut:
    request = await exporter_order(db, user, request_id)
    wanted = (
        DocumentCategory(category)
        if category is not None and category in DocumentCategory.__members__
        else None
    )
    stmt = _own_query(user, request.id)
    if wanted is not None:
        stmt = stmt.where(TradeDocument.category == wanted)
    own = await _own_documents_out(
        db, user, list(await db.scalars(stmt.order_by(TradeDocument.created_at)))
    )
    received = await _received_out(db, user, request.id, wanted)
    documents = own + received
    eligible = sum(1 for d in documents if d.current_version is not None)
    running = await _running_run(db, user, request.id)
    return ExporterDocumentListOut(
        order=(await _orders_out(db, user, [request]))[0],
        categories=_categories(),
        documents=documents,
        eligible_count=eligible,
        ai_check_available=eligible > 0,
        verification_available=trade_service.verification_engine() is not None,
        running_run_id=running.id if running else None,
        max_file_bytes=get_settings().MAX_TRADE_DOCUMENT_BYTES,
    )


async def own_document(
    db: AsyncSession, user: User, document_id: uuid.UUID, *, for_update: bool = False
) -> TradeDocument:
    require_exporter(user)
    stmt = select(TradeDocument).where(
        TradeDocument.id == document_id,
        TradeDocument.party == DocumentParty.EXPORTER,
        TradeDocument.owner_id == user.id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    document = await db.scalar(stmt)
    if document is None:
        raise _not_found("Document")
    return document


async def document_out(
    db: AsyncSession, user: User, document: TradeDocument
) -> ExporterDocumentOut:
    return (await _own_documents_out(db, user, [document]))[0]


# ---- upload / manage ---------------------------------------------------------------------------


def _default_issuer(kind: TradeDocumentType) -> DocumentIssuer:
    if kind in ISSUED_BY_BUYER_SIDE:
        return (
            DocumentIssuer.BANK
            if kind is not TradeDocumentType.PURCHASE_ORDER
            else (DocumentIssuer.COUNTERPARTY)
        )
    if kind in _BANK_TYPES:
        return DocumentIssuer.BANK
    if kind in (
        TradeDocumentType.CERTIFICATE_OF_ORIGIN,
        TradeDocumentType.BILL_OF_EXPORT,
        TradeDocumentType.INSPECTION_CERTIFICATE,
    ):
        return DocumentIssuer.AUTHORITY
    if kind in (TradeDocumentType.BILL_OF_LADING, TradeDocumentType.AIRWAY_BILL):
        return DocumentIssuer.OTHER
    return DocumentIssuer.SELF


async def upload(
    db: AsyncSession,
    user: User,
    *,
    request_id: uuid.UUID,
    document_type: str,
    issuer: str | None,
    issue_date: date | None,
    expiry_date: date | None,
    replace_document_id: uuid.UUID | None,
    file: UploadFile,
    ip: str | None,
) -> TradeDocument:
    request = await exporter_order(db, user, request_id, for_update=True)
    if request.status is ImportRequestStatus.CANCELLED:
        raise AppError(409, "ORDER_CANCELLED", "Documents can't be added to a cancelled order.")
    kind = exporter_document_type(document_type)
    if kind is None:
        message = "Choose a document type from the list."
        raise AppError(422, "VALIDATION_ERROR", message, {"document_type": message})
    chosen_issuer: DocumentIssuer | None = None
    if issuer:
        try:
            chosen_issuer = DocumentIssuer(issuer.upper())
        except ValueError:
            message = "Choose who issued the document."
            raise AppError(422, "VALIDATION_ERROR", message, {"issuer": message}) from None
    if issue_date and expiry_date and expiry_date < issue_date:
        message = "The expiry date can't be before the issue date."
        raise AppError(422, "VALIDATION_ERROR", message, {"expiry_date": message})
    document: TradeDocument | None = None
    if replace_document_id is not None:
        document = await own_document(db, user, replace_document_id, for_update=True)
        if document.import_request_id != request.id or document.removed_at is not None:
            raise _not_found("Document")
        if document.document_type is not kind:
            message = "A replacement must be the same document type."
            raise AppError(422, "VALIDATION_ERROR", message, {"document_type": message})
    stored = await store_upload(
        db,
        file,
        key_prefix=f"trade/{request.id}/exporter/{kind.value.lower()}",
        max_bytes=get_settings().MAX_TRADE_DOCUMENT_BYTES,
    )
    if document is None:
        document = TradeDocument(
            import_request_id=request.id,
            document_type=kind,
            party=DocumentParty.EXPORTER,
            owner_id=user.id,
            category=document_category(kind),
            issuer=chosen_issuer or _default_issuer(kind),
            issue_date=issue_date,
            expiry_date=expiry_date,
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
        if chosen_issuer:
            document.issuer = chosen_issuer
        if issue_date:
            document.issue_date = issue_date
        if expiry_date:
            document.expiry_date = expiry_date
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
    document.updated_at = now_utc()
    label = TRADE_DOCUMENT_LABELS[kind]
    audit_service.record(
        db,
        "trade.exporter_document_uploaded"
        if number == 1
        else "trade.exporter_document_version_added",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={
            "import_request": request.reference,
            "type": kind.value,
            "category": document.category.value,
            "version": number,
            "size": stored.size,
            "sha256": stored.sha256,
        },
    )
    activity_service.record(
        db,
        [user.id],
        "document_uploaded",
        "Document uploaded" if number == 1 else "New document version uploaded",
        f"{label} (version {number}) · {DOCUMENT_CATEGORY_LABELS[document.category]}",
        reference=request.reference,
        status="Uploaded",
        link={"page": "Documents", "id": str(request.id)},
        entity_type="trade_document",
        entity_id=document.id,
    )
    return document


async def patch(
    db: AsyncSession, user: User, document_id: uuid.UUID, data: DocumentPatchIn, ip: str | None
) -> TradeDocument:
    document = await own_document(db, user, document_id, for_update=True)
    if document.removed_at is not None:
        raise _not_found("Document")
    fields = data.model_fields_set
    if "issuer" in fields:
        document.issuer = DocumentIssuer(data.issuer) if data.issuer else None
    if "issue_date" in fields:
        document.issue_date = data.issue_date
    if "expiry_date" in fields:
        document.expiry_date = data.expiry_date
    if document.issue_date and document.expiry_date and document.expiry_date < document.issue_date:
        message = "The expiry date can't be before the issue date."
        raise AppError(422, "VALIDATION_ERROR", message, {"expiry_date": message})
    document.updated_at = now_utc()
    audit_service.record(
        db,
        "trade.exporter_document_updated",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={"fields": sorted(fields)},
    )
    return document


async def remove(db: AsyncSession, user: User, document_id: uuid.UUID, ip: str | None) -> None:
    """Hides the document from the Document Center; its versions and shares stay on record,
    but a removed document can no longer be downloaded through a share."""
    document = await own_document(db, user, document_id, for_update=True)
    if document.removed_at is not None:
        return
    document.removed_at = now_utc()
    document.removed_by = user.id
    audit_service.record(
        db,
        "trade.exporter_document_removed",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={"type": document.document_type.value},
    )


async def download(
    db: AsyncSession,
    user: User,
    document_id: uuid.UUID,
    version_id: uuid.UUID | None,
    ip: str | None,
) -> tuple[bytes, TradeDocumentVersion]:
    document = await own_document(db, user, document_id)
    version = await db.scalar(
        select(TradeDocumentVersion).where(
            TradeDocumentVersion.document_id == document.id,
            TradeDocumentVersion.id == (version_id or document.current_version_id),
        )
    )
    if version is None:
        raise _not_found("Document version")
    data = await read_file(version.storage_key)
    audit_service.record(
        db,
        "trade.document_downloaded",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="trade_document",
        entity_id=document.id,
        details={"version": version.version, "reader_role": user.role.value},
    )
    return data, version


async def verification_history(
    db: AsyncSession, user: User, document_id: uuid.UUID
) -> list[VerificationOut]:
    document = await own_document(db, user, document_id)
    rows = list(
        await db.scalars(
            select(DocumentVerification)
            .join(TradeDocumentVersion, TradeDocumentVersion.id == DocumentVerification.version_id)
            .where(TradeDocumentVersion.document_id == document.id)
            .order_by(DocumentVerification.recorded_at.desc())
        )
    )
    return [verification_out(v) for v in rows]


# ---- AI Check ---------------------------------------------------------------------------------


def _possibly_missing(
    types: set[TradeDocumentType], categories: list[DocumentCategory]
) -> list[str]:
    out = []
    for category in categories:
        for group in _TYPICAL[category]:
            if not types & set(group):
                labels = " or ".join(TRADE_DOCUMENT_LABELS[t] for t in group)
                out.append(f"{labels} — may be required, depending on the trade terms.")
    return out


async def start_check(
    db: AsyncSession, user: User, data: AiCheckIn, ip: str | None
) -> VerificationRun:
    request = await exporter_order(db, user, data.import_request_id, for_update=True)
    if await _running_run(db, user, request.id) is not None:
        raise AppError(409, "VERIFICATION_RUNNING", "An AI Check of this order is already running.")
    engine = trade_service.verification_engine()
    if engine is None:
        raise AppError(
            503, "AI_SERVICE_NOT_CONFIGURED", jobs.NOT_CONFIGURED["document_verification"]
        )
    categories = [DocumentCategory(c) for c in dict.fromkeys(data.categories)]
    own = list(
        await db.scalars(
            _own_query(user, request.id)
            .where(
                TradeDocument.category.in_(categories),
                TradeDocument.current_version_id.is_not(None),
            )
            .order_by(TradeDocument.created_at)
        )
    )
    received = (
        await db.execute(
            select(DocumentShare, TradeDocument)
            .join(TradeDocument, TradeDocument.id == DocumentShare.document_id)
            .where(
                DocumentShare.import_request_id == request.id,
                DocumentShare.recipient_id == user.id,
                TradeDocument.removed_at.is_(None),
                TradeDocument.category.in_(categories),
                _live_share(),
            )
        )
    ).all()
    if not own and not received:
        raise AppError(
            409,
            "NO_ELIGIBLE_DOCUMENTS",
            "Upload or receive at least one document for this order before running AI Check.",
        )
    versions = {
        v.id: v
        for v in await db.scalars(
            select(TradeDocumentVersion).where(
                TradeDocumentVersion.id.in_(
                    [d.current_version_id for d in own] + [s.version_id for s, _ in received]
                )
            )
        )
    }
    items: list[dict[str, Any]] = []
    for d in own:
        v = versions[d.current_version_id] if d.current_version_id else None
        if v is None:
            continue
        items.append(
            {
                "version_id": str(v.id),
                "document_id": str(d.id),
                "type": d.document_type.value,
                "label": TRADE_DOCUMENT_LABELS[d.document_type],
                "category": d.category.value,
                "source": "Uploaded by you",
                "filename": v.original_filename,
                "version": v.version,
            }
        )
    seen = {i["version_id"] for i in items}
    for share, d in received:
        if share.version_id is None:  # pragma: no cover - joined on version_id
            continue
        v = versions[share.version_id]
        if str(v.id) in seen:
            continue
        seen.add(str(v.id))
        items.append(
            {
                "version_id": str(v.id),
                "document_id": str(d.id),
                "type": d.document_type.value,
                "label": TRADE_DOCUMENT_LABELS[d.document_type],
                "category": d.category.value,
                "source": f"Received from {share.sender_company}",
                "filename": v.original_filename,
                "version": v.version,
            }
        )
    types = {d.document_type for d in own} | {d.document_type for _, d in received}
    run = VerificationRun(
        import_request_id=request.id,
        owner_id=user.id,
        requested_by=user.id,
        status=VerificationRunStatus.PROCESSING,
        engine=local_engine.ENGINE_NAME if engine == "local" else "external",
        categories=[c.value for c in categories],
        items=items,
        possibly_missing=_possibly_missing(types, categories),
    )
    db.add(run)
    await db.flush()
    if engine == "local":
        verifications = [
            DocumentVerification(
                version_id=d.current_version_id,
                status=VerificationResult.PROCESSING,
                engine=local_engine.ENGINE_NAME,
                requested_by=user.id,
                run_id=run.id,
            )
            for d in own
        ]
        db.add_all(verifications)
        await db.flush()
        job = await jobs.enqueue(
            db,
            # The same job kind and runner as the importer's verification.
            AiJobKind.DOCUMENT_VERIFICATION,
            user,
            entity_type="verification_run",
            entity_id=run.id,
            payload={
                "engine": jobs.LOCAL,
                "import_request_id": str(request.id),
                "run_id": str(run.id),
                "targets": [
                    {
                        "document_id": str(d.id),
                        "version_id": str(d.current_version_id),
                        "verification_id": str(check.id),
                    }
                    for d, check in zip(own, verifications, strict=True)
                ],
                "context": [i["version_id"] for i in items],
            },
            ip=ip,
        )
        run.ai_job_id = job.id
        for created in verifications:
            created.ai_job_id = job.id
    else:
        # The external service checks one document at a time; received documents can only
        # take part in the built-in cross-document checks.
        for d in own:
            job = await trade_service._queue_verification(db, user, d, ip)
            verification = await db.scalar(
                select(DocumentVerification).where(DocumentVerification.ai_job_id == job.id)
            )
            if verification is not None:
                verification.run_id = run.id
    audit_service.record(
        db,
        "trade.ai_check_started",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="verification_run",
        entity_id=run.id,
        details={
            "import_request": request.reference,
            "documents": len(items),
            "categories": run.categories,
            "engine": run.engine,
        },
    )
    return run


async def _refresh(db: AsyncSession, run: VerificationRun) -> None:
    """External-engine runs finish when each of their per-document verifications has."""
    if run.status is not VerificationRunStatus.PROCESSING or run.engine != "external":
        return
    rows = list(
        await db.scalars(select(DocumentVerification).where(DocumentVerification.run_id == run.id))
    )
    if any(r.status is VerificationResult.PROCESSING for r in rows):
        return
    run.results = {
        str(r.version_id): {
            "status": r.status.value,
            "identified_document_type": r.identified_document_type,
            "issues": r.issues,
            "extracted_fields": r.extracted_fields,
            "notes": r.notes,
        }
        for r in rows
    }
    run.status = VerificationRunStatus.COMPLETED
    run.finished_at = now_utc()


def _run_out(run: VerificationRun) -> AiCheckRunOut:
    items = []
    summary = {"verified": 0, "discrepancies": 0, "needs_review": 0, "failed": 0}
    for item in run.items:
        result = run.results.get(item["version_id"])
        if result is None:
            status = (
                "PROCESSING"
                if run.status is VerificationRunStatus.PROCESSING
                else "CHECK_FAILED"
                if run.status is VerificationRunStatus.FAILED
                else "PENDING_MANUAL_REVIEW"
            )
        else:
            status = _FROM_RESULT[VerificationResult(result["status"])]
        if status == "VERIFIED":
            summary["verified"] += 1
        elif status == "DISCREPANCY_FOUND":
            summary["discrepancies"] += 1
        elif status == "PENDING_MANUAL_REVIEW":
            summary["needs_review"] += 1
        elif status == "CHECK_FAILED":
            summary["failed"] += 1
        notes = list(result.get("notes", [])) if result else []
        if result is None and run.status is VerificationRunStatus.COMPLETED:
            notes.append("This document was not checked by the connected AI service.")
        items.append(
            AiCheckItemOut(
                version_id=uuid.UUID(item["version_id"]),
                document_id=uuid.UUID(item["document_id"]),
                label=item["label"],
                category=item["category"],
                source_label=item["source"],
                filename=item["filename"],
                version=int(item["version"]),
                status=status,
                status_label=STATUS_LABELS[status],
                identified_document_type=result.get("identified_document_type") if result else None,
                issues=list(result.get("issues", [])) if result else [],
                extracted_fields=dict(result.get("extracted_fields", {})) if result else {},
                notes=notes,
            )
        )
    return AiCheckRunOut(
        id=run.id,
        import_request_id=run.import_request_id,
        status=run.status.value,
        status_label=RUN_STATUS_LABELS[run.status],
        engine=run.engine,
        categories=list(run.categories),
        items=items,
        possibly_missing=list(run.possibly_missing),
        summary=AiCheckSummary(**summary),
        error_message=run.error_message,
        created_at=run.created_at,
        finished_at=run.finished_at,
        disclaimer=DISCLAIMER,
    )


async def get_run(db: AsyncSession, user: User, run_id: uuid.UUID) -> AiCheckRunOut:
    require_exporter(user)
    run = await db.scalar(
        select(VerificationRun).where(
            VerificationRun.id == run_id, VerificationRun.owner_id == user.id
        )
    )
    if run is None:
        raise _not_found("AI Check")
    await _refresh(db, run)
    return _run_out(run)


async def list_runs(db: AsyncSession, user: User, request_id: uuid.UUID) -> list[AiCheckRunOut]:
    request = await exporter_order(db, user, request_id)
    runs = list(
        await db.scalars(
            select(VerificationRun)
            .where(
                VerificationRun.import_request_id == request.id,
                VerificationRun.owner_id == user.id,
            )
            .order_by(VerificationRun.created_at.desc())
            .limit(50)
        )
    )
    for run in runs:
        await _refresh(db, run)
    return [_run_out(r) for r in runs]


def run_out(run: VerificationRun) -> AiCheckRunOut:
    return _run_out(run)
