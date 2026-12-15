"""Consent, the processing queue and the worker step that reads one document.

Rules:
- Nothing is sent to the AI provider without the company's active consent and a configured key.
- Withdrawing consent cancels queued work. Results already stored are kept.
- Processing never sets a document to VERIFIED. Verification compares documents (Phase 6).
- Errors are stored as short codes. Document text never goes to logs or the audit log.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.models import (
    AiConsent,
    Document,
    DocumentExtraction,
    DocumentProcessingJob,
    DocumentType,
    DocumentVersion,
    JobStatus,
    ProcessingStatus,
    Readability,
    User,
)
from app.services import activity, audit
from app.services.ai_provider import PROVIDER_NAME, ProviderError, get_extractor
from app.services.extraction_fields import FIELD_LABELS, fields_for
from app.services.storage import StorageError, get_storage

logger = logging.getLogger("tradexa.ai")

POLICY_VERSION = "2026-12"
POLICY_TEXT = (
    "When AI processing is on, Tradexa sends each document your team uploads to Anthropic, our AI "
    "provider, so it can read the document and pick out details such as document numbers, parties, "
    "amounts, quantities and ports. The results are saved with the document for your team. AI can "
    "misread documents: results are shown as read from the document, not as verified, and they do "
    "not replace review by you or your C&F agent. You can turn AI processing off at any time; "
    "documents already processed keep their results."
)

ACTIVE_JOB_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING)


def now() -> datetime:
    return datetime.now(UTC)


# ---------- consent ----------


def active_consent(db: Session, company_id: uuid.UUID) -> AiConsent | None:
    return db.scalar(
        select(AiConsent)
        .where(AiConsent.company_id == company_id, AiConsent.withdrawn_at.is_(None))
        .order_by(AiConsent.granted_at.desc())
        .limit(1)
    )


def status(db: Session, principal: Principal) -> dict:
    consent = active_consent(db, principal.company_id)
    granted_by = db.get(User, consent.granted_by_user_id) if consent and consent.granted_by_user_id else None
    return {
        "configured": get_settings().ai_configured,
        "provider": "Anthropic",
        "policy_version": POLICY_VERSION,
        "policy_text": POLICY_TEXT,
        "consent": (
            {
                "granted_at": consent.granted_at,
                "granted_by": granted_by.full_name if granted_by else None,
                "policy_version": consent.policy_version,
                "current": consent.policy_version == POLICY_VERSION,
            }
            if consent
            else None
        ),
    }


def grant_consent(db: Session, principal: Principal, policy_version: str, meta: RequestMeta) -> None:
    if policy_version != POLICY_VERSION:
        raise AppError(409, "policy_changed", "The AI processing terms have changed. Please read them again.")
    current = active_consent(db, principal.company_id)
    if current and current.policy_version == POLICY_VERSION:
        return
    if current:
        current.withdrawn_at = now()
        current.withdrawn_by_user_id = principal.user.id
    db.add(
        AiConsent(
            company_id=principal.company_id,
            policy_version=POLICY_VERSION,
            granted_by_user_id=principal.user.id,
            granted_at=now(),
        )
    )
    audit.record(
        db,
        "ai.consent_granted",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        details={"policy_version": POLICY_VERSION},
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="ai.consent_granted",
        description="AI document processing turned on",
        principal=principal,
    )
    db.commit()


def withdraw_consent(db: Session, principal: Principal, meta: RequestMeta) -> int:
    """Turns AI processing off and cancels queued work. Returns how many jobs were cancelled."""
    current = active_consent(db, principal.company_id)
    if current is None:
        raise AppError(409, "no_consent", "AI processing is already off.")
    current.withdrawn_at = now()
    current.withdrawn_by_user_id = principal.user.id
    cancelled = _cancel_queued(
        db, DocumentProcessingJob.company_id == principal.company_id, "consent_withdrawn"
    )
    audit.record(
        db,
        "ai.consent_withdrawn",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        details={"cancelled_jobs": cancelled},
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="ai.consent_withdrawn",
        description="AI document processing turned off",
        principal=principal,
    )
    db.commit()
    return cancelled


def _cancel_queued(db: Session, condition, code: str) -> int:
    jobs = db.scalars(
        select(DocumentProcessingJob).where(condition, DocumentProcessingJob.status == JobStatus.QUEUED)
    ).all()
    for job in jobs:
        job.status = JobStatus.CANCELLED
        job.error_code = code
        job.finished_at = now()
        _set_processing(db, job, ProcessingStatus.UPLOADED)
    return len(jobs)


# ---------- queue ----------


def _set_processing(db: Session, job: DocumentProcessingJob, value: ProcessingStatus) -> None:
    version = db.get(DocumentVersion, job.document_version_id)
    doc = db.get(Document, job.document_id)
    if version is not None:
        version.processing_status = value
    if doc is not None and doc.current_version_id == job.document_version_id:
        doc.processing_status = value


def has_current_consent(db: Session, company_id: uuid.UUID) -> bool:
    """Consent counts only for the current terms: when the terms change, owners agree again."""
    consent = active_consent(db, company_id)
    return consent is not None and consent.policy_version == POLICY_VERSION


def can_process(db: Session, company_id: uuid.UUID) -> bool:
    return get_settings().ai_configured and has_current_consent(db, company_id)


def queue_version(
    db: Session, company_id: uuid.UUID, doc: Document, version_id: uuid.UUID, user_id: uuid.UUID | None
) -> DocumentProcessingJob:
    """Adds a job inside the caller's transaction. Callers check consent first."""
    _cancel_queued(
        db,
        (DocumentProcessingJob.document_id == doc.id)
        & (DocumentProcessingJob.document_version_id != version_id),
        "superseded",
    )
    job = DocumentProcessingJob(
        company_id=company_id,
        document_id=doc.id,
        document_version_id=version_id,
        status=JobStatus.QUEUED,
        run_after=now(),
        requested_by_user_id=user_id,
    )
    db.add(job)
    db.flush()
    _set_processing(db, job, ProcessingStatus.QUEUED)
    return job


def queue_if_allowed(db: Session, principal: Principal, doc: Document, version_id: uuid.UUID) -> bool:
    """Called after an upload. Queues processing only when it is configured and consented to."""
    if not can_process(db, principal.company_id):
        return False
    queue_version(db, principal.company_id, doc, version_id, principal.user.id)
    return True


def request_processing(db: Session, principal: Principal, document_id: uuid.UUID, meta: RequestMeta) -> None:
    doc = db.scalar(
        select(Document)
        .where(
            Document.id == document_id,
            Document.company_id == principal.company_id,
            Document.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if doc is None or doc.current_version_id is None:
        raise not_found("Document")
    if not get_settings().ai_configured:
        raise AppError(
            503, "ai_not_configured", "AI document processing is not switched on for this server yet."
        )
    if not has_current_consent(db, principal.company_id):
        raise AppError(409, "ai_consent_required", "Your account owner needs to turn on AI processing first.")
    running = db.scalar(
        select(DocumentProcessingJob).where(
            DocumentProcessingJob.document_version_id == doc.current_version_id,
            DocumentProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
        )
    )
    if running is not None:
        raise AppError(409, "already_queued", "This document is already being processed.")
    queue_version(db, principal.company_id, doc, doc.current_version_id, principal.user.id)
    audit.record(
        db,
        "document.processing_requested",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="document",
        target_id=doc.id,
    )
    db.commit()


# ---------- worker ----------


def claim_next(db: Session) -> DocumentProcessingJob | None:
    """Takes the oldest due job. SKIP LOCKED lets several workers run safely."""
    job = db.scalar(
        select(DocumentProcessingJob)
        .where(DocumentProcessingJob.status == JobStatus.QUEUED, DocumentProcessingJob.run_after <= now())
        .order_by(DocumentProcessingJob.run_after)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.started_at = now()
    job.attempts += 1
    _set_processing(db, job, ProcessingStatus.PROCESSING)
    db.commit()
    return job


def _finish(db: Session, job: DocumentProcessingJob, status: JobStatus, code: str | None = None) -> None:
    job.status = status
    job.error_code = code
    job.finished_at = now()


def run_job(db: Session, job: DocumentProcessingJob) -> None:
    settings = get_settings()
    doc = db.get(Document, job.document_id)
    version = db.get(DocumentVersion, job.document_version_id)
    # Re-check everything at run time: consent may be withdrawn or the file replaced while queued.
    if doc is None or version is None or doc.deleted_at is not None:
        _finish(db, job, JobStatus.CANCELLED, "document_removed")
        db.commit()
        return
    if doc.current_version_id != version.id:
        _finish(db, job, JobStatus.CANCELLED, "superseded")
        version.processing_status = ProcessingStatus.UPLOADED
        db.commit()
        return
    if not can_process(db, job.company_id):
        _finish(
            db,
            job,
            JobStatus.CANCELLED,
            "consent_withdrawn" if settings.ai_configured else "ai_not_configured",
        )
        _set_processing(db, job, ProcessingStatus.UPLOADED)
        db.commit()
        return

    declared = db.get(DocumentType, doc.document_type_id)
    declared_code = declared.code if declared else "UNCLASSIFIED"
    type_codes = [
        code
        for code in db.scalars(select(DocumentType.code).where(DocumentType.is_active.is_(True)))
        if code not in ("UNCLASSIFIED", "VERIFICATION_REPORT")
    ]
    try:
        data = get_storage().get(version.storage_key)
        result = get_extractor().extract(
            data=data,
            mime_type=version.mime_type,
            declared_type=declared.name if declared else "Unclassified document",
            type_codes=type_codes,
            field_keys=fields_for(declared_code),
        )
    except StorageError:
        _finish(db, job, JobStatus.FAILED, "file_missing")
        _set_processing(db, job, ProcessingStatus.FAILED)
        db.commit()
        return
    except ProviderError as err:
        logger.warning(
            "Document processing failed: job=%s code=%s attempt=%s", job.id, err.code, job.attempts
        )
        if err.retryable and job.attempts < settings.ai_max_attempts:
            job.status = JobStatus.QUEUED
            job.error_code = err.code
            job.run_after = now() + timedelta(seconds=30 * 2 ** (job.attempts - 1))
            _set_processing(db, job, ProcessingStatus.QUEUED)
        else:
            _finish(db, job, JobStatus.FAILED, err.code)
            _set_processing(db, job, ProcessingStatus.FAILED)
        db.commit()
        return

    existing = db.scalar(
        select(DocumentExtraction).where(DocumentExtraction.document_version_id == version.id)
    )
    if existing is not None:
        db.delete(existing)
        db.flush()
    db.add(
        DocumentExtraction(
            company_id=job.company_id,
            document_version_id=version.id,
            provider=PROVIDER_NAME,
            model=result.model,
            detected_type=result.detected_type,
            readability=Readability(result.readability),
            fields=[f.__dict__ for f in result.fields],
            notes=result.notes,
            provider_request_id=result.request_id,
        )
    )
    unreadable = result.readability == Readability.UNREADABLE
    _finish(db, job, JobStatus.SUCCEEDED)
    _set_processing(db, job, ProcessingStatus.REQUIRES_REUPLOAD if unreadable else ProcessingStatus.PROCESSED)
    activity.record(
        db,
        company_id=job.company_id,
        event_type="document.processed",
        description=(
            f"{declared.name if declared else 'Document'} could not be read; a clearer copy is needed"
            if unreadable
            else f"{declared.name if declared else 'Document'} read by AI: {len(result.fields)} details found"
        ),
        actor_label="Tradexa AI",
        shipment_id=doc.shipment_id,
        target_type="document",
        target_id=doc.id,
        notify=("HIGH", "Document could not be read") if unreadable else None,
    )
    db.commit()
    from app.services import verification

    verification.reverify(db, doc.shipment_id, "document_processed")


def process_due_jobs(db: Session, limit: int = 10) -> int:
    count = 0
    while count < limit:
        job = claim_next(db)
        if job is None:
            break
        run_job(db, job)
        count += 1
    return count


def recover_stuck_jobs(db: Session, older_than_minutes: int = 30) -> int:
    """Puts RUNNING jobs from a crashed worker back in the queue."""
    cutoff = now() - timedelta(minutes=older_than_minutes)
    result = db.execute(
        update(DocumentProcessingJob)
        .where(DocumentProcessingJob.status == JobStatus.RUNNING, DocumentProcessingJob.started_at < cutoff)
        .values(status=JobStatus.QUEUED, run_after=now())
    )
    db.commit()
    return result.rowcount or 0


# ---------- reading results ----------


def extraction_for(db: Session, principal: Principal, document_id: uuid.UUID) -> dict:
    doc = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.company_id == principal.company_id,
            Document.deleted_at.is_(None),
        )
    )
    if doc is None or doc.current_version_id is None:
        raise not_found("Document")
    job = db.scalar(
        select(DocumentProcessingJob)
        .where(DocumentProcessingJob.document_version_id == doc.current_version_id)
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(1)
    )
    extraction = db.scalar(
        select(DocumentExtraction).where(DocumentExtraction.document_version_id == doc.current_version_id)
    )
    declared = db.get(DocumentType, doc.document_type_id)
    suggested = None
    if extraction and extraction.detected_type and declared and extraction.detected_type != declared.code:
        suggested_type = db.scalar(select(DocumentType).where(DocumentType.code == extraction.detected_type))
        if suggested_type:
            suggested = {"code": suggested_type.code, "name": suggested_type.name}
    return {
        "document_id": doc.id,
        "version_id": doc.current_version_id,
        "job": (
            {
                "status": job.status,
                "attempts": job.attempts,
                "error_code": job.error_code,
                "updated_at": job.updated_at,
            }
            if job
            else None
        ),
        "extraction": (
            {
                "model": extraction.model,
                "created_at": extraction.created_at,
                "readability": extraction.readability,
                "detected_type": extraction.detected_type,
                "suggested_type": suggested,
                "fields": [{**f, "label": FIELD_LABELS.get(f["key"], f["key"])} for f in extraction.fields],
                "notes": extraction.notes,
            }
            if extraction
            else None
        ),
    }
