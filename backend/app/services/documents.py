"""Document Center: uploads, versions, private downloads, requirements and readiness.

File contents are never logged. Audit entries record sizes and types, not file names or contents.
"""

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.core.pagination import Page, apply_keyset, encode_cursor
from app.core.security import create_file_token
from app.models import (
    Document,
    DocumentCategory,
    DocumentRequirementRule,
    DocumentType,
    DocumentVersion,
    EventSource,
    MilestoneStatus,
    ProcessingStatus,
    RequirementLevel,
    RequirementSource,
    Shipment,
    ShipmentDocumentRequirement,
    TimelineStage,
    User,
    VerificationStatus,
)
from app.schemas.documents import (
    DocumentCategoryOut,
    DocumentOut,
    DocumentTypeOut,
    DocumentTypesResponse,
    DocumentVersionOut,
    DownloadLink,
    ReadinessOut,
    RequirementOut,
    UpdateDocumentRequest,
    UpdateRequirementRequest,
    UploadResult,
)
from app.services import activity, ai_processing, audit
from app.services import shipments as shipment_service
from app.services.storage import get_storage

UNCLASSIFIED = "UNCLASSIFIED"
# Categories whose documents Tradexa produces itself (Phase 6); importers cannot upload into them.
SYSTEM_CATEGORIES = frozenset({"VERIFICATION_REPORTS"})

ALLOWED = {
    "application/pdf": (b"%PDF-", {".pdf"}),
    "image/jpeg": (b"\xff\xd8\xff", {".jpg", ".jpeg"}),
    "image/png": (b"\x89PNG\r\n\x1a\n", {".png"}),
}

READINESS_FORMULA = (
    "readiness = needed documents that are processed AND verified / needed documents. "
    "Needed = REQUIRED, plus CONDITIONAL unless the importer confirmed the condition does not apply. "
    "OPTIONAL and NOT_APPLICABLE documents are not counted."
)

_ATTENTION_PROCESSING = {ProcessingStatus.FAILED, ProcessingStatus.REQUIRES_REUPLOAD}
_ATTENTION_VERIFICATION = {VerificationStatus.MISMATCH_DETECTED, VerificationStatus.NEEDS_REVIEW}


def now() -> datetime:
    return datetime.now(UTC)


# ---------- validation ----------


@dataclass
class CheckedFile:
    filename: str
    data: bytes
    mime_type: str
    sha256: str


def clean_filename(name: str | None) -> str:
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip().strip(".")
    if not base:
        base = "document"
    if len(base) > 200:
        stem, dot, ext = base.rpartition(".")
        base = (stem[:190] + dot + ext[:9]) if dot else base[:200]
    return base


async def read_and_check(upload: UploadFile) -> CheckedFile:
    settings = get_settings()
    limit = settings.max_upload_mb * 1024 * 1024
    filename = clean_filename(upload.filename)
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    chunks: list[bytes] = []
    size = 0
    while chunk := await upload.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            raise AppError(
                413,
                "file_too_large",
                f"Files can be up to {settings.max_upload_mb} MB.",
                {"filename": filename},
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise AppError(422, "empty_file", "The file is empty.", {"filename": filename})
    detected = next((mime for mime, (magic, _) in ALLOWED.items() if data.startswith(magic)), None)
    if detected is None or ext not in ALLOWED[detected][1]:
        raise AppError(
            415,
            "unsupported_file_type",
            "Upload a PDF, JPG, JPEG or PNG file. The file's contents must match its extension.",
            {"filename": filename},
        )
    return CheckedFile(
        filename=filename, data=data, mime_type=detected, sha256=hashlib.sha256(data).hexdigest()
    )


# ---------- types ----------


def list_types(db: Session) -> DocumentTypesResponse:
    categories = db.scalars(
        select(DocumentCategory)
        .where(DocumentCategory.is_active.is_(True))
        .order_by(DocumentCategory.position)
    ).all()
    types = db.scalars(
        select(DocumentType)
        .where(DocumentType.is_active.is_(True))
        .options(selectinload(DocumentType.category))
        .order_by(DocumentType.position)
    ).all()
    return DocumentTypesResponse(
        categories=[DocumentCategoryOut.model_validate(c) for c in categories],
        types=[
            DocumentTypeOut(
                code=t.code,
                name=t.name,
                category=t.category.code,
                typical_issuer=t.typical_issuer,
                uploadable=t.category.code not in SYSTEM_CATEGORIES,
            )
            for t in types
        ],
    )


def get_type(db: Session, code: str | None) -> DocumentType:
    code = (code or UNCLASSIFIED).strip().upper()
    doc_type = db.scalar(
        select(DocumentType)
        .where(DocumentType.code == code, DocumentType.is_active.is_(True))
        .options(selectinload(DocumentType.category))
    )
    if doc_type is None:
        raise AppError(422, "unknown_document_type", "Choose a document type from the list.")
    if doc_type.category.code in SYSTEM_CATEGORIES:
        raise AppError(
            403, "system_document_type", "Tradexa creates these reports itself; they cannot be uploaded."
        )
    return doc_type


# ---------- output ----------


def _user_names(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: (u.full_name or u.email) for u in db.scalars(select(User).where(User.id.in_(ids)))}


def version_out(version: DocumentVersion, names: dict[uuid.UUID, str]) -> DocumentVersionOut:
    return DocumentVersionOut(
        id=version.id,
        version_number=version.version_number,
        original_filename=version.original_filename,
        mime_type=version.mime_type,
        size_bytes=version.size_bytes,
        sha256=version.sha256,
        uploaded_at=version.uploaded_at,
        uploaded_by=names.get(version.uploaded_by_user_id) if version.uploaded_by_user_id else None,
        processing_status=version.processing_status,
        verification_status=version.verification_status,
        superseded_at=version.superseded_at,
        change_note=version.change_note,
    )


def documents_out(db: Session, docs: list[Document]) -> list[DocumentOut]:
    names = _user_names(db, {d.current_version.uploaded_by_user_id for d in docs if d.current_version})
    return [
        DocumentOut(
            id=d.id,
            shipment_id=d.shipment_id,
            shipment_reference=d.shipment.reference,
            document_type=d.document_type.code,
            document_type_name=d.document_type.name,
            category=d.document_type.category.code,
            issuer=d.issuer,
            associated_party=d.associated_party,
            document_date=d.document_date,
            processing_status=d.processing_status,
            verification_status=d.verification_status,
            current_version=version_out(d.current_version, names) if d.current_version else None,
            version_count=len(d.versions),
            created_at=d.created_at,
            updated_at=d.updated_at,
        )
        for d in docs
    ]


def _doc_query():
    return select(Document).options(
        selectinload(Document.document_type).selectinload(DocumentType.category),
        selectinload(Document.current_version),
        selectinload(Document.versions),
        selectinload(Document.shipment),
    )


def get_owned(
    db: Session, principal: Principal, document_id: uuid.UUID, *, for_update: bool = False
) -> Document:
    stmt = _doc_query().where(
        Document.id == document_id, Document.company_id == principal.company_id, Document.deleted_at.is_(None)
    )
    if for_update:
        stmt = stmt.with_for_update(of=Document)
    doc = db.scalar(stmt)
    if doc is None:
        raise not_found("Document")
    return doc


def list_documents(
    db: Session,
    principal: Principal,
    *,
    shipment_id: uuid.UUID | None,
    category: str | None,
    document_type: str | None,
    processing_status: ProcessingStatus | None,
    verification_status: VerificationStatus | None,
    q: str | None,
    cursor: str | None,
    limit: int,
) -> Page[DocumentOut]:
    stmt = (
        _doc_query()
        .join(DocumentType, DocumentType.id == Document.document_type_id)
        .join(DocumentCategory, DocumentCategory.id == DocumentType.category_id)
        .join(Shipment, Shipment.id == Document.shipment_id)
        .where(Document.company_id == principal.company_id, Document.deleted_at.is_(None))
    )
    if shipment_id:
        stmt = stmt.where(Document.shipment_id == shipment_id)
    if category:
        stmt = stmt.where(DocumentCategory.code == category.upper())
    if document_type:
        stmt = stmt.where(DocumentType.code == document_type.upper())
    if processing_status:
        stmt = stmt.where(Document.processing_status == processing_status)
    if verification_status:
        stmt = stmt.where(Document.verification_status == verification_status)
    if q:
        pattern = f"%{q.strip().replace('%', r'\%').replace('_', r'\_')}%"
        has_file = (
            select(DocumentVersion.id)
            .where(
                DocumentVersion.document_id == Document.id, DocumentVersion.original_filename.ilike(pattern)
            )
            .exists()
        )
        stmt = stmt.where(
            or_(
                DocumentType.name.ilike(pattern),
                Shipment.reference.ilike(pattern),
                Document.issuer.ilike(pattern),
                Document.associated_party.ilike(pattern),
                has_file,
            )
        )
    rows = db.scalars(apply_keyset(stmt, Document.created_at, Document.id, cursor, limit)).all()
    has_more = len(rows) > limit
    rows = list(rows[:limit])
    next_cursor = encode_cursor(rows[-1].created_at, rows[-1].id) if has_more and rows else None
    return Page[DocumentOut](items=documents_out(db, rows), next_cursor=next_cursor)


def list_versions(db: Session, principal: Principal, document_id: uuid.UUID) -> list[DocumentVersionOut]:
    doc = get_owned(db, principal, document_id)
    names = _user_names(db, {v.uploaded_by_user_id for v in doc.versions})
    return [version_out(v, names) for v in sorted(doc.versions, key=lambda v: -v.version_number)]


# ---------- writing ----------


def _duplicate_in_shipment(db: Session, shipment_id: uuid.UUID, sha256: str) -> bool:
    return (
        db.scalar(
            select(func.count())
            .select_from(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(
                Document.shipment_id == shipment_id,
                Document.deleted_at.is_(None),
                DocumentVersion.sha256 == sha256,
                DocumentVersion.superseded_at.is_(None),
            )
        )
        > 0
    )


def _storage_key(company_id: uuid.UUID, shipment_id: uuid.UUID, version_id: uuid.UUID) -> str:
    # No file name in the key: names can carry personal or commercial details.
    return f"companies/{company_id}/shipments/{shipment_id}/{version_id}"


def _new_version(
    db: Session,
    principal: Principal,
    doc: Document,
    checked: CheckedFile,
    number: int,
    previous: DocumentVersion | None,
    note: str | None,
) -> DocumentVersion:
    version = DocumentVersion(
        id=uuid.uuid4(),
        document_id=doc.id,
        version_number=number,
        original_filename=checked.filename,
        mime_type=checked.mime_type,
        size_bytes=len(checked.data),
        sha256=checked.sha256,
        uploaded_by_user_id=principal.user.id,
        uploaded_at=now(),
        previous_version_id=previous.id if previous else None,
        change_note=note,
        details={},
    )
    version.storage_key = _storage_key(doc.company_id, doc.shipment_id, version.id)
    get_storage().put(version.storage_key, checked.data, checked.mime_type)
    db.add(version)
    db.flush()
    doc.current_version_id = version.id
    doc.processing_status = ProcessingStatus.UPLOADED
    doc.verification_status = VerificationStatus.NOT_VERIFIED
    return version


def _start_documents_review(db: Session, principal: Principal, shipment: Shipment) -> None:
    """The first upload starts the Documents review stage. Only verification can complete it."""
    stage = next(m for m in shipment.milestones if m.stage == TimelineStage.DOCUMENTS_REVIEW)
    if stage.status == MilestoneStatus.PENDING:
        shipment_service._set_milestone(
            db,
            stage,
            MilestoneStatus.IN_PROGRESS,
            note="Documents uploaded",
            source=EventSource.SYSTEM,
            actor_user_id=None,
            occurred_at=now(),
        )


async def upload_documents(
    db: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    files: list[UploadFile],
    document_type: str | None,
    meta: RequestMeta,
) -> list[UploadResult]:
    settings = get_settings()
    if not files:
        raise AppError(422, "no_files", "Choose at least one file to upload.")
    if len(files) > settings.max_files_per_upload:
        raise AppError(
            422, "too_many_files", f"Upload up to {settings.max_files_per_upload} files at a time."
        )
    shipment = shipment_service.get_owned(db, principal, shipment_id)
    shipment_service._ensure_editable(shipment)
    doc_type = get_type(db, document_type)

    results: list[UploadResult] = []
    created: list[uuid.UUID] = []
    for upload in files:
        name = clean_filename(upload.filename)
        try:
            checked = await read_and_check(upload)
            if _duplicate_in_shipment(db, shipment.id, checked.sha256):
                raise AppError(409, "duplicate_file", "This exact file is already uploaded to this shipment.")
        except AppError as err:
            results.append(
                UploadResult(filename=name, ok=False, error={"code": err.code, "message": err.message})
            )
            continue
        doc = Document(
            company_id=principal.company_id,
            shipment_id=shipment.id,
            document_type_id=doc_type.id,
            created_by_user_id=principal.user.id,
        )
        db.add(doc)
        db.flush()
        version = _new_version(db, principal, doc, checked, 1, None, None)
        ai_processing.queue_if_allowed(db, principal, doc, version.id)
        activity.record(
            db,
            company_id=principal.company_id,
            event_type="document.uploaded",
            description=f"{doc_type.name} uploaded to {shipment.reference}",
            principal=principal,
            shipment_id=shipment.id,
            target_type="document",
            target_id=doc.id,
        )
        audit.record(
            db,
            "document.uploaded",
            meta=meta,
            actor_user_id=principal.user.id,
            company_id=principal.company_id,
            target_type="document",
            target_id=doc.id,
            details={"type": doc_type.code, "mime": checked.mime_type, "size": len(checked.data)},
        )
        db.flush()
        created.append(doc.id)
        results.append(UploadResult(filename=name, ok=True))
    if created:
        _start_documents_review(db, principal, shipment)
    db.commit()

    docs = {
        d.id: d for d in documents_out(db, list(db.scalars(_doc_query().where(Document.id.in_(created)))))
    }
    ids = iter(created)
    for result in results:
        if result.ok:
            result.document = docs[next(ids)]
    return results


async def add_version(
    db: Session,
    principal: Principal,
    document_id: uuid.UUID,
    upload: UploadFile,
    note: str | None,
    meta: RequestMeta,
) -> DocumentOut:
    doc = get_owned(db, principal, document_id, for_update=True)
    shipment_service._ensure_editable(doc.shipment)
    checked = await read_and_check(upload)
    if doc.current_version and doc.current_version.sha256 == checked.sha256:
        raise AppError(409, "duplicate_file", "This file is the same as the current version.")
    if _duplicate_in_shipment(db, doc.shipment_id, checked.sha256):
        raise AppError(409, "duplicate_file", "This exact file is already uploaded to this shipment.")
    previous = doc.current_version
    number = max((v.version_number for v in doc.versions), default=0) + 1
    if previous is not None:
        previous.superseded_at = now()
    version = _new_version(db, principal, doc, checked, number, previous, (note or "").strip()[:1000] or None)
    ai_processing.queue_if_allowed(db, principal, doc, version.id)
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="document.version_added",
        description=f"Version {number} of {doc.document_type.name} uploaded to {doc.shipment.reference}",
        principal=principal,
        shipment_id=doc.shipment_id,
        target_type="document",
        target_id=doc.id,
    )
    audit.record(
        db,
        "document.version_added",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="document",
        target_id=doc.id,
        details={"version": number, "mime": checked.mime_type, "size": len(checked.data)},
    )
    db.commit()
    _reverify(db, doc.shipment_id, principal)
    db.expire_all()
    return documents_out(db, [get_owned(db, principal, document_id)])[0]


def _reverify(db: Session, shipment_id: uuid.UUID, principal: Principal) -> None:
    from app.services import verification

    verification.reverify(db, shipment_id, "document_changed", principal.user.id)


def update_document(
    db: Session, principal: Principal, document_id: uuid.UUID, body: UpdateDocumentRequest, meta: RequestMeta
) -> DocumentOut:
    doc = get_owned(db, principal, document_id, for_update=True)
    shipment_service._ensure_editable(doc.shipment)
    changes = body.model_dump(exclude_unset=True)
    if "document_type" in changes:
        new_type = get_type(db, changes.pop("document_type"))
        if new_type.id != doc.document_type_id:
            changes["document_type"] = new_type.code
            doc.document_type_id = new_type.id
            # A different type means different checks: any earlier result no longer applies.
            doc.verification_status = VerificationStatus.NOT_VERIFIED
    for field in ("issuer", "associated_party", "document_date"):
        if field in changes:
            setattr(doc, field, changes[field] or None)
    if changes:
        audit.record(
            db,
            "document.updated",
            meta=meta,
            actor_user_id=principal.user.id,
            company_id=principal.company_id,
            target_type="document",
            target_id=doc.id,
            details={"fields": sorted(changes)},
        )
    db.commit()
    if "document_type" in changes:
        _reverify(db, doc.shipment_id, principal)
    db.expire_all()
    return documents_out(db, [get_owned(db, principal, document_id)])[0]


def delete_document(db: Session, principal: Principal, document_id: uuid.UUID, meta: RequestMeta) -> None:
    """Soft delete: the document leaves the workspace; stored files are kept for the audit trail."""
    doc = get_owned(db, principal, document_id, for_update=True)
    shipment_service._ensure_editable(doc.shipment)
    doc.deleted_at = now()
    doc.deleted_by_user_id = principal.user.id
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="document.deleted",
        description=f"{doc.document_type.name} removed from {doc.shipment.reference}",
        principal=principal,
        shipment_id=doc.shipment_id,
        target_type="document",
        target_id=doc.id,
    )
    audit.record(
        db,
        "document.deleted",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="document",
        target_id=doc.id,
    )
    db.commit()
    _reverify(db, doc.shipment_id, principal)


# ---------- downloads ----------


def _owned_version(db: Session, principal: Principal, version_id: uuid.UUID) -> DocumentVersion:
    version = db.scalar(
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            DocumentVersion.id == version_id,
            Document.company_id == principal.company_id,
            Document.deleted_at.is_(None),
        )
    )
    if version is None:
        raise not_found("Document version")
    return version


def download_link(
    db: Session, principal: Principal, version_id: uuid.UUID, meta: RequestMeta
) -> DownloadLink:
    version = _owned_version(db, principal, version_id)
    seconds = get_settings().download_link_seconds
    url = get_storage().download_url(
        version.storage_key, version.original_filename, version.mime_type, seconds
    )
    if url is None:
        url = f"/api/v1/files/{create_file_token(version.id, seconds)}"
    audit.record(
        db,
        "document.download_link_created",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="document_version",
        target_id=version.id,
    )
    db.commit()
    return DownloadLink(url=url, expires_in=seconds, filename=version.original_filename)


def version_for_file_token(db: Session, version_id: uuid.UUID) -> DocumentVersion:
    version = db.scalar(
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentVersion.id == version_id, Document.deleted_at.is_(None))
    )
    if version is None:
        raise not_found("File")
    return version


# ---------- requirements and readiness ----------


def _rule_matches(rule: DocumentRequirementRule, shipment: Shipment) -> bool:
    for field, allowed in (rule.criteria or {}).items():
        value = getattr(shipment, field, None)
        if value is None or str(value).upper() not in {str(a).upper() for a in allowed}:
            return False
    return True


def ensure_requirements(db: Session, shipment: Shipment) -> list[ShipmentDocumentRequirement]:
    """Create the shipment's requirement rows from the default rules, once per document type."""
    existing = {
        r.document_type_id: r
        for r in db.scalars(
            select(ShipmentDocumentRequirement).where(ShipmentDocumentRequirement.shipment_id == shipment.id)
        )
    }
    rules = db.scalars(
        select(DocumentRequirementRule)
        .where(DocumentRequirementRule.is_active.is_(True))
        .order_by(DocumentRequirementRule.priority.desc())
    ).all()
    added = False
    for rule in rules:
        if rule.document_type_id in existing or not _rule_matches(rule, shipment):
            continue
        row = ShipmentDocumentRequirement(
            shipment_id=shipment.id,
            document_type_id=rule.document_type_id,
            requirement=rule.requirement,
            condition=rule.condition,
            rule_id=rule.id,
            set_by=RequirementSource.RULE,
        )
        db.add(row)
        existing[rule.document_type_id] = row
        added = True
    if added:
        db.flush()
    return list(existing.values())


def _is_needed(req: ShipmentDocumentRequirement) -> bool:
    if req.requirement == RequirementLevel.REQUIRED:
        return True
    if req.requirement == RequirementLevel.CONDITIONAL:
        return req.condition_applies is not False
    return False


def _state(docs: list[Document], needed: bool) -> str:
    if not docs:
        return "missing" if needed else "not_needed"
    if any(
        d.processing_status == ProcessingStatus.PROCESSED
        and d.verification_status == VerificationStatus.VERIFIED
        for d in docs
    ):
        return "ready"
    if any(
        d.processing_status in _ATTENTION_PROCESSING or d.verification_status in _ATTENTION_VERIFICATION
        for d in docs
    ):
        return "needs_attention"
    if any(d.processing_status in (ProcessingStatus.QUEUED, ProcessingStatus.PROCESSING) for d in docs):
        return "processing"
    return "uploaded"


def readiness(db: Session, principal: Principal, shipment_id: uuid.UUID) -> ReadinessOut:
    return compute_readiness(db, shipment_service.get_owned(db, principal, shipment_id))


def compute_readiness(db: Session, shipment: Shipment) -> ReadinessOut:
    reqs = ensure_requirements(db, shipment)
    db.commit()
    rules = {r.id: r for r in db.scalars(select(DocumentRequirementRule))}
    types = {
        t.id: t
        for t in db.scalars(
            select(DocumentType).options(selectinload(DocumentType.category)).order_by(DocumentType.position)
        )
    }
    docs = db.scalars(
        select(Document).where(Document.shipment_id == shipment.id, Document.deleted_at.is_(None))
    ).all()
    by_type: dict[uuid.UUID, list[Document]] = {}
    for d in docs:
        by_type.setdefault(d.document_type_id, []).append(d)

    out: list[RequirementOut] = []
    counts = {"needed": 0, "ready": 0, "uploaded": 0, "missing": 0, "attention": 0, "unconfirmed": 0, "na": 0}
    for req in sorted(reqs, key=lambda r: types[r.document_type_id].position):
        doc_type = types[req.document_type_id]
        needed = _is_needed(req)
        type_docs = by_type.get(req.document_type_id, [])
        state = _state(type_docs, needed)
        rule = rules.get(req.rule_id) if req.rule_id else None
        if needed:
            counts["needed"] += 1
            counts["ready"] += state == "ready"
            counts["uploaded"] += bool(type_docs)
            counts["missing"] += state == "missing"
            counts["attention"] += state == "needs_attention"
        if req.requirement == RequirementLevel.CONDITIONAL and req.condition_applies is None:
            counts["unconfirmed"] += 1
        if req.requirement == RequirementLevel.NOT_APPLICABLE or (
            req.requirement == RequirementLevel.CONDITIONAL and req.condition_applies is False
        ):
            counts["na"] += 1
        out.append(
            RequirementOut(
                document_type=doc_type.code,
                document_type_name=doc_type.name,
                category=doc_type.category.code,
                requirement=req.requirement,
                condition=req.condition,
                condition_applies=req.condition_applies,
                needed=needed,
                set_by=req.set_by,
                note=req.note,
                source=rule.source if rule else None,
                source_verified=rule.source_verified if rule else False,
                document_ids=[d.id for d in type_docs],
                state=state,
            )
        )
    needed = counts["needed"]
    return ReadinessOut(
        shipment_id=shipment.id,
        readiness_percent=(100 * counts["ready"] // needed) if needed else 0,
        upload_percent=(100 * counts["uploaded"] // needed) if needed else 0,
        needed=needed,
        ready=counts["ready"],
        uploaded=counts["uploaded"],
        missing=counts["missing"],
        needs_attention=counts["attention"],
        unconfirmed_conditions=counts["unconfirmed"],
        not_applicable=counts["na"],
        verification_available=True,
        formula=READINESS_FORMULA,
        requirements=out,
    )


def update_requirement(
    db: Session,
    principal: Principal,
    shipment_id: uuid.UUID,
    type_code: str,
    body: UpdateRequirementRequest,
    meta: RequestMeta,
) -> ReadinessOut:
    shipment = shipment_service.get_owned(db, principal, shipment_id, for_update=True)
    shipment_service._ensure_editable(shipment)
    doc_type = get_type(db, type_code)
    if doc_type.code == UNCLASSIFIED:
        raise AppError(422, "unknown_document_type", "Choose a document type from the list.")
    reqs = {r.document_type_id: r for r in ensure_requirements(db, shipment)}
    req = reqs.get(doc_type.id)
    changes = body.model_dump(exclude_unset=True)
    note = (changes.get("note") or "").strip() or None
    if not changes:
        raise AppError(409, "no_change", "Nothing to change.")
    if req is None:
        req = ShipmentDocumentRequirement(
            shipment_id=shipment.id,
            document_type_id=doc_type.id,
            requirement=RequirementLevel.OPTIONAL,
            set_by=RequirementSource.USER,
        )
        db.add(req)
    if "requirement" in changes and changes["requirement"] is not None:
        new_level = changes["requirement"]
        lowering = req.requirement == RequirementLevel.REQUIRED and new_level != RequirementLevel.REQUIRED
        if (lowering or new_level == RequirementLevel.NOT_APPLICABLE) and not note:
            raise AppError(
                422, "note_required", "Add a short note explaining why this document is not needed."
            )
        req.requirement = new_level
        req.set_by = RequirementSource.USER
        if new_level != RequirementLevel.CONDITIONAL:
            req.condition_applies = None
    if "condition_applies" in changes:
        if req.requirement != RequirementLevel.CONDITIONAL:
            raise AppError(409, "not_conditional", "Only conditional documents have a condition to confirm.")
        req.condition_applies = changes["condition_applies"]
    if note:
        req.note = note
    req.updated_by_user_id = principal.user.id
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="documents.requirement_updated",
        description=f"Checklist updated for {doc_type.name} on {shipment.reference}",
        principal=principal,
        shipment_id=shipment.id,
        target_type="shipment",
        target_id=shipment.id,
        details={"type": doc_type.code},
    )
    audit.record(
        db,
        "documents.requirement_updated",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="shipment",
        target_id=shipment.id,
        details={
            "type": doc_type.code,
            "requirement": req.requirement.value,
            "condition_applies": req.condition_applies,
        },
    )
    db.commit()
    _reverify(db, shipment.id, principal)
    return readiness(db, principal, shipment_id)
