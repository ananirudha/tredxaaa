"""AI jobs: created QUEUED in the request's transaction, run after commit (a background task,
or inline in tests), finished as SUCCEEDED, FAILED or TIMED_OUT. Results are validated
before anything is stored; a failed job stores nothing but its sanitised error."""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from typing import Any

import anyio
import anyio.to_thread
import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.rate_limit import enforce
from app.core.security import now_utc
from app.db import after_commit
from app.models import (
    AiJob,
    AiJobKind,
    AiJobStatus,
    AuditOutcome,
    BillOfEntryDraft,
    BusinessApplication,
    CnfAssignment,
    DocumentCorrection,
    DocumentVerification,
    DraftKind,
    HumanReviewRequest,
    HumanReviewStatus,
    ImportRequest,
    Payment,
    PaymentStatus,
    Shipment,
    TradeDocument,
    TradeDocumentType,
    TradeDocumentVersion,
    User,
    VerificationResult,
    VerificationRun,
    VerificationRunStatus,
)
from app.models.enums import IMPORTER_DOCUMENT_TYPES, DocumentParty
from app.schemas.common import PORT_LABELS, TRADE_DOCUMENT_LABELS
from app.services import activity_service, audit_service, notification_service, settings_service
from app.services.ai import client
from app.services.ai.client import ServiceError, ServiceName, ServiceTimeout
from app.services.trade_constants import BOE_FIELDS
from app.services.uploads import read_file
from app.services.verification import engine as local_engine

log = structlog.get_logger(__name__)

SERVICE_FOR_KIND: dict[AiJobKind, ServiceName] = {
    AiJobKind.DOCUMENT_VERIFICATION: "document_verification",
    AiJobKind.CORRECTION_SUGGEST: "document_verification",
    AiJobKind.CORRECTION_CONFIRM: "document_verification",
    AiJobKind.HUMAN_REVIEW_QUOTE: "human_review",
    AiJobKind.HUMAN_REVIEW_REQUEST: "human_review",
    AiJobKind.HUMAN_REVIEW_STATUS: "human_review",
    AiJobKind.BILL_OF_ENTRY_DRAFT: "bill_of_entry",
}
NOT_CONFIGURED = {
    "document_verification": "The AI document verification service is not connected yet.",
    "human_review": "Paid human review is not available yet.",
    "bill_of_entry": "The AI Bill of Entry service is not connected yet.",
}
# Jobs whose payload has engine=local run Tradexa's built-in checks instead of an HTTP call.
LOCAL = "local"
FAILURE_ALERT_COUNT = 5
FAILURE_ALERT_WINDOW = timedelta(minutes=15)

_pending: set[asyncio.Task[None]] = set()


def require_configured(service: ServiceName) -> None:
    if client.endpoint(service) is None:
        raise AppError(503, "AI_SERVICE_NOT_CONFIGURED", NOT_CONFIGURED[service])


async def enqueue(
    db: AsyncSession,
    kind: AiJobKind,
    user: User,
    *,
    entity_type: str,
    entity_id: uuid.UUID,
    payload: dict[str, Any],
    attempt: int = 1,
    retry_of: uuid.UUID | None = None,
    ip: str | None = None,
) -> AiJob:
    service = SERVICE_FOR_KIND[kind]
    if payload.get("engine") != LOCAL:
        require_configured(service)
    limit = await settings_service.get(db, "ai_rate_limit_per_minute")
    enforce("ai", [f"{limit}/minute"], f"user:{user.id}")
    job = AiJob(
        kind=kind,
        status=AiJobStatus.QUEUED,
        service=service,
        requested_by=user.id,
        entity_type=entity_type,
        entity_id=str(entity_id),
        payload=payload,
        attempt=attempt,
        retry_of=retry_of,
        queued_at=now_utc(),
    )
    db.add(job)
    await db.flush()
    audit_service.record(
        db,
        "ai.job_queued",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="ai_job",
        entity_id=job.id,
        details={
            "kind": kind.value,
            "service": service,
            "attempt": attempt,
            "on": f"{entity_type}:{entity_id}",
        },
    )
    schedule(db, job.id)
    return job


def schedule(db: AsyncSession, job_id: uuid.UUID) -> None:
    async def start() -> None:
        if get_settings().AI_JOBS_INLINE:
            await run(job_id)
            return
        task = asyncio.create_task(run(job_id))
        _pending.add(task)
        task.add_done_callback(_pending.discard)

    after_commit(db, start)


# ---- execution ------------------------------------------------------------------------------


@dataclass
class Prepared:
    method: str
    path: str = ""
    json: Any = None
    data: dict[str, str] | None = None
    files: list[tuple[str, tuple[str, bytes, str]]] | None = field(default=None, repr=False)
    # Validates the body and stores the result; may return a follow-up call.
    apply: Callable[[AsyncSession, AiJob, Any], Awaitable["Prepared | None"]] | None = None


def _session() -> AsyncSession:
    from app import db as app_db  # looked up at call time: tests swap SessionLocal

    return app_db.SessionLocal()


async def run(job_id: uuid.UUID) -> None:
    async with _session() as session:
        job = await session.get(AiJob, job_id, with_for_update=True)
        if job is None or job.status is not AiJobStatus.QUEUED:
            return
        job.status = AiJobStatus.RUNNING
        job.started_at = now_utc()
        is_local = job.payload.get("engine") == LOCAL
        await session.commit()
    started = time.monotonic()
    if is_local:
        await _run_local(job_id, started)
        return
    http_status: int | None = None
    try:
        async with _session() as session:
            job = await session.get(AiJob, job_id)
            if job is None:  # pragma: no cover - guarded above
                raise RuntimeError("job is missing")
            timeout = float(await settings_service.get(session, "ai_timeout_seconds"))
            prepared: Prepared | None = await PREPARE[job.kind](session, job)
        while prepared is not None:
            http_status, body = await client.call(
                SERVICE_FOR_KIND[job.kind],
                prepared.method,
                prepared.path,
                timeout=timeout,
                json=prepared.json,
                data=prepared.data,
                files=prepared.files,
            )
            async with _session() as session:
                job = await session.get(AiJob, job_id, with_for_update=True)
                if job is None:  # pragma: no cover - guarded above
                    raise RuntimeError("job is missing")
                next_step = await prepared.apply(session, job, body) if prepared.apply else None
                if next_step is None:
                    _finish(job, AiJobStatus.SUCCEEDED, started, http_status)
                    _audit_finish(session, job)
                await session.commit()
            prepared = next_step
    except ServiceError as exc:
        await _fail(job_id, exc, started)
    except Exception as exc:  # never let a background task die silently
        log.error("ai_job_crashed", job_id=str(job_id), error_type=type(exc).__name__)
        await _fail(job_id, ServiceError("INTERNAL_ERROR", "The job failed unexpectedly."), started)


def _finish(job: AiJob, status: AiJobStatus, started: float, http_status: int | None) -> None:
    job.status = status
    job.finished_at = now_utc()
    job.duration_ms = int((time.monotonic() - started) * 1000)
    job.http_status = http_status


def _audit_finish(session: AsyncSession, job: AiJob) -> None:
    audit_service.record(
        session,
        "ai.job_finished",
        target_user_id=job.requested_by,
        entity_type="ai_job",
        entity_id=job.id,
        outcome=AuditOutcome.SUCCESS
        if job.status is AiJobStatus.SUCCEEDED
        else AuditOutcome.FAILURE,
        details={
            "kind": job.kind.value,
            "status": job.status.value,
            "duration_ms": job.duration_ms,
            "http_status": job.http_status,
            "error_code": job.error_code,
        },
    )


async def _fail(job_id: uuid.UUID, exc: ServiceError, started: float) -> None:
    async with _session() as session:
        job = await session.get(AiJob, job_id, with_for_update=True)
        if job is None or job.status is not AiJobStatus.RUNNING:
            return
        status = AiJobStatus.TIMED_OUT if isinstance(exc, ServiceTimeout) else AiJobStatus.FAILED
        _finish(job, status, started, exc.http_status)
        job.error_code = exc.code[:64]
        job.error_message = exc.message
        await ON_FAILURE.get(job.kind, _nothing)(session, job)
        _audit_finish(session, job)
        await _alert_if_failing(session, job.service)
        await session.commit()


async def _nothing(session: AsyncSession, job: AiJob) -> None:
    return None


async def _alert_if_failing(session: AsyncSession, service: str) -> None:
    since = now_utc() - FAILURE_ALERT_WINDOW
    failures = await session.scalar(
        select(func.count()).where(
            AiJob.service == service,
            AiJob.status.in_([AiJobStatus.FAILED, AiJobStatus.TIMED_OUT]),
            AiJob.finished_at >= since,
        )
    )
    if (failures or 0) >= FAILURE_ALERT_COUNT:
        label = client.SERVICE_LABELS.get(service, service)  # type: ignore[call-overload]
        await notification_service.notify_admins(
            session,
            "ai_service_failing",
            f"{label} is failing",
            f"{failures} jobs failed in the last 15 minutes.",
            link={"page": "AdminAI"},
            entity_type="ai_service",
            entity_id=service,
            event_key=now_utc().strftime("%Y%m%d%H"),  # at most one alert per service per hour
        )


async def timeout_stale_jobs() -> int:
    """At startup: jobs a previous process left running are marked TIMED_OUT."""
    cutoff = now_utc() - timedelta(minutes=get_settings().AI_STALE_JOB_MINUTES)
    async with _session() as session:
        result = await session.execute(
            update(AiJob)
            .where(
                AiJob.status.in_([AiJobStatus.RUNNING, AiJobStatus.QUEUED]),
                func.coalesce(AiJob.started_at, AiJob.queued_at) < cutoff,
            )
            .values(
                status=AiJobStatus.TIMED_OUT,
                finished_at=now_utc(),
                error_code="STALE",
                error_message="The server restarted before the job finished. Try again.",
            )
            .returning(AiJob.id)
        )
        ids = list(result.scalars())
        if ids:
            await session.execute(
                update(DocumentVerification)
                .where(
                    DocumentVerification.ai_job_id.in_(ids),
                    DocumentVerification.status == VerificationResult.PROCESSING,
                )
                .values(status=VerificationResult.FAILED)
            )
        await session.commit()
        return len(ids)


# ---- per-kind preparation and result handling ----------------------------------------------


async def _version_context(
    session: AsyncSession, version_id: uuid.UUID
) -> tuple[TradeDocumentVersion, TradeDocument, ImportRequest]:
    version = await session.get(TradeDocumentVersion, version_id)
    if version is None:
        raise ServiceError("NOT_FOUND", "The document version no longer exists.")
    document = await session.get(TradeDocument, version.document_id)
    if document is None:  # pragma: no cover - guarded above
        raise RuntimeError("document is missing")
    request = await session.get(ImportRequest, document.import_request_id)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    return version, document, request


async def _prepare_verification(session: AsyncSession, job: AiJob) -> Prepared:
    version, document, request = await _version_context(
        session, uuid.UUID(job.payload["version_id"])
    )
    data = await read_file(version.storage_key)

    async def apply(s: AsyncSession, j: AiJob, body: Any) -> Prepared | None:
        parsed = client.parse_verification(body)
        verification = await s.get(DocumentVerification, uuid.UUID(j.payload["verification_id"]))
        if verification is None:  # pragma: no cover - guarded above
            raise RuntimeError("verification is missing")
        verification.status = VerificationResult(parsed["status"])
        verification.issues = parsed["issues"]
        verification.missing_documents = parsed["missingDocuments"]
        verification.external_verification_id = parsed["verificationId"]
        verification.identified_document_type = parsed["identifiedDocumentType"]
        verification.recorded_at = now_utc()
        return None

    return Prepared(
        "POST",
        data={
            "documentType": TRADE_DOCUMENT_LABELS[document.document_type],
            "documentId": str(document.id),
            "importRequestId": request.reference,
        },
        files=[("file", (version.original_filename, data, version.content_type))],
        apply=apply,
    )


def _verification_ids(payload: dict[str, Any]) -> list[uuid.UUID]:
    if "targets" in payload:
        return [uuid.UUID(t["verification_id"]) for t in payload["targets"]]
    return [uuid.UUID(payload["verification_id"])]


async def _verification_fail(session: AsyncSession, job: AiJob) -> None:
    for verification_id in _verification_ids(job.payload):
        verification = await session.get(DocumentVerification, verification_id)
        if verification is not None and verification.status is VerificationResult.PROCESSING:
            verification.status = VerificationResult.FAILED
    if "run_id" in job.payload:
        run = await session.get(VerificationRun, uuid.UUID(job.payload["run_id"]))
        if run is not None and run.status is VerificationRunStatus.PROCESSING:
            run.status = VerificationRunStatus.FAILED
            run.error_message = job.error_message or "The AI Check didn't finish."
            run.finished_at = now_utc()


async def _issue_context(
    session: AsyncSession, job: AiJob
) -> tuple[DocumentVerification, dict[str, Any], TradeDocument, ImportRequest]:
    verification = await session.get(
        DocumentVerification, uuid.UUID(job.payload["verification_id"])
    )
    if verification is None:  # pragma: no cover - guarded above
        raise RuntimeError("verification is missing")
    issue = next(i for i in verification.issues if i["id"] == job.payload["issue_id"])
    _, document, request = await _version_context(session, verification.version_id)
    return verification, issue, document, request


async def _prepare_suggest(session: AsyncSession, job: AiJob) -> Prepared:
    verification, issue, document, request = await _issue_context(session, job)

    async def apply(s: AsyncSession, j: AiJob, body: Any) -> Prepared | None:
        j.result = client.parse_suggestion(body)
        return None

    return Prepared(
        "POST",
        "/corrections/suggest",
        json={
            "documentId": str(document.id),
            "verificationId": verification.external_verification_id,
            "issueId": issue["id"],
            "extractedValue": issue.get("extractedValue"),
            "expectedValue": issue.get("expectedValue"),
            "importRequestId": request.reference,
        },
        apply=apply,
    )


async def _prepare_confirm(session: AsyncSession, job: AiJob) -> Prepared:
    verification, issue, document, request = await _issue_context(session, job)
    suggestion = job.payload["suggestion"]

    async def apply(s: AsyncSession, j: AiJob, body: Any) -> Prepared | None:
        client.parse_confirmation(body)
        _record_correction(s, j, verification, issue, request, suggestion)
        return None

    return Prepared(
        "POST",
        "/corrections/confirm",
        json={
            "documentId": str(document.id),
            "verificationId": verification.external_verification_id,
            "issueId": issue["id"],
            "originalValue": suggestion["originalValue"],
            "suggestedValue": suggestion["suggestedValue"],
            "importRequestId": request.reference,
        },
        apply=apply,
    )


def _record_correction(
    s: AsyncSession,
    j: AiJob,
    verification: DocumentVerification,
    issue: dict[str, Any],
    request: ImportRequest,
    suggestion: dict[str, str],
) -> None:
    """Append-only: the correction sits next to the AI result; the file is never touched."""
    s.add(
        DocumentCorrection(
            verification_id=verification.id,
            issue_id=issue["id"],
            original_value=suggestion["originalValue"],
            suggested_value=suggestion["suggestedValue"],
            explanation=suggestion["explanation"],
            ai_job_id=j.id,
            confirmed_by=j.requested_by,
        )
    )
    audit_service.record(
        s,
        "trade.correction_confirmed",
        actor_id=j.requested_by,
        target_user_id=j.requested_by,
        entity_type="document_verification",
        entity_id=verification.id,
        details={"issue_id": issue["id"], "import_request": request.reference},
    )


async def _apply_review(s: AsyncSession, j: AiJob, review: HumanReviewRequest, body: Any) -> None:
    parsed = client.parse_review(body)
    previous = review.status
    review.external_review_id = parsed["id"]
    review.status = HumanReviewStatus(parsed["status"])
    review.reviewer_name = parsed["reviewer"]
    review.comments = parsed["comments"]
    review.corrected_result = parsed["correctedResult"]
    if previous is not review.status:
        audit_service.record(
            s,
            "trade.human_review_updated",
            target_user_id=review.requested_by,
            entity_type="human_review",
            entity_id=review.id,
            details={"from": previous.value, "to": review.status.value},
        )
        await notification_service.notify(
            s,
            [review.requested_by],
            "human_review_update",
            f"Human review: {parsed['status'].replace('_', ' ').lower()}",
            parsed["comments"] or "",
            link={"page": "Documents"},
            entity_type="human_review",
            entity_id=review.id,
            event_key=review.status.value,
        )


async def _prepare_review_request(session: AsyncSession, job: AiJob) -> Prepared:
    review = await session.get(HumanReviewRequest, uuid.UUID(job.payload["review_id"]))
    if review is None:  # pragma: no cover - guarded above
        raise RuntimeError("review is missing")
    _, document, request = await _version_context(session, review.document_version_id)
    payment = await session.scalar(
        select(Payment).where(
            Payment.human_review_request_id == review.id,
            Payment.status == PaymentStatus.SUCCEEDED,
        )
    )
    verification = (
        await session.get(DocumentVerification, review.verification_id)
        if review.verification_id
        else None
    )
    review_id, fee, currency = review.id, review.fee_minor, review.currency
    payment_ref = payment.provider_ref if payment else None
    issue_id = review.issue_id

    async def after_quote(s: AsyncSession, j: AiJob, body: Any) -> Prepared | None:
        quote_id = client.parse_quote(body)

        async def after_request(s2: AsyncSession, j2: AiJob, body2: Any) -> Prepared | None:
            current = await s2.get(HumanReviewRequest, review_id)
            if current is None:  # pragma: no cover - guarded above
                raise RuntimeError("current is missing")
            await _apply_review(s2, j2, current, body2)
            return None

        return Prepared(
            "POST",
            "/requests",
            json={
                "documentId": str(document.id),
                "issueId": issue_id,
                "importRequestId": request.reference,
                "verificationId": verification.external_verification_id if verification else None,
                "quoteId": quote_id,
                "paid": True,
                "paymentReference": payment_ref,
                "fee": fee / 100,
                "currency": currency,
            },
            apply=after_request,
        )

    return Prepared(
        "POST",
        "/quote",
        json={"documentId": str(document.id), "issueId": issue_id},
        apply=after_quote,
    )


async def _prepare_review_status(session: AsyncSession, job: AiJob) -> Prepared:
    review = await session.get(HumanReviewRequest, uuid.UUID(job.payload["review_id"]))
    if review is None or not review.external_review_id:  # pragma: no cover
        raise RuntimeError("review is missing")
    review_id = review.id

    async def apply(s: AsyncSession, j: AiJob, body: Any) -> Prepared | None:
        current = await s.get(HumanReviewRequest, review_id)
        if current is None:  # pragma: no cover - guarded above
            raise RuntimeError("current is missing")
        await _apply_review(s, j, current, body)
        return None

    from urllib.parse import quote

    return Prepared("GET", f"/requests/{quote(review.external_review_id, safe='')}", apply=apply)


async def _prepare_bill_of_entry(session: AsyncSession, job: AiJob) -> Prepared:
    assignment = await session.get(CnfAssignment, uuid.UUID(job.payload["assignment_id"]))
    if assignment is None:  # pragma: no cover - guarded above
        raise RuntimeError("assignment is missing")
    request = await session.get(ImportRequest, assignment.import_request_id)
    if request is None:  # pragma: no cover - guarded above
        raise RuntimeError("request is missing")
    based_on = job.payload["based_on"]
    files = []
    documents = []
    for item in based_on:
        version = await session.get(TradeDocumentVersion, uuid.UUID(item["versionId"]))
        if version is None:
            raise ServiceError("NOT_FOUND", "A document version no longer exists.")
        status = await session.scalar(
            select(DocumentVerification.status)
            .where(DocumentVerification.version_id == version.id)
            .order_by(DocumentVerification.recorded_at.desc())
            .limit(1)
        )
        documents.append({**item, "verificationStatus": status.value if status else None})
        files.append(
            (
                "files",
                (
                    version.original_filename,
                    await read_file(version.storage_key),
                    version.content_type,
                ),
            )
        )
    assignment_id = assignment.id

    reference = request.reference

    async def apply(s: AsyncSession, j: AiJob, body: Any) -> Prepared | None:
        parsed = client.parse_bill_of_entry(body, BOE_FIELDS)
        await _store_bill_of_entry(s, j, assignment_id, reference, based_on, parsed)
        return None

    return Prepared(
        "POST",
        data={
            "importRequestId": request.reference,
            "caseId": str(assignment.id),
            "documents": json.dumps(documents),
        },
        files=files,
        apply=apply,
    )


async def _store_bill_of_entry(
    s: AsyncSession,
    j: AiJob,
    assignment_id: uuid.UUID,
    reference: str,
    based_on: list[dict[str, Any]],
    parsed: dict[str, Any],
) -> None:
    """Store a parsed draft (external service or built-in) as the next AI_DRAFT version."""
    locked = await s.get(CnfAssignment, assignment_id, with_for_update=True)
    if locked is None:  # pragma: no cover - guarded above
        raise RuntimeError("locked is missing")
    finalized = await s.scalar(
        select(func.count()).where(
            BillOfEntryDraft.assignment_id == assignment_id,
            BillOfEntryDraft.kind == DraftKind.FINALIZED,
        )
    )
    if finalized:
        raise ServiceError("DRAFT_ALREADY_FINALIZED", "The Bill of Entry was finalized meanwhile.")
    version = (
        await s.scalar(
            select(func.max(BillOfEntryDraft.version)).where(
                BillOfEntryDraft.assignment_id == assignment_id
            )
        )
        or 0
    ) + 1
    draft = BillOfEntryDraft(
        assignment_id=assignment_id,
        version=version,
        kind=DraftKind.AI_DRAFT,
        fields=parsed["fields"],
        missing_information=parsed["missingInformation"],
        inconsistencies=parsed["inconsistencies"],
        based_on=based_on,
        ai_job_id=j.id,
        external_draft_id=parsed["draftId"],
        created_by=j.requested_by,
    )
    s.add(draft)
    await s.flush()
    audit_service.record(
        s,
        "trade.bill_of_entry_created",
        actor_id=j.requested_by,
        entity_type="assignment",
        entity_id=assignment_id,
        details={"version": version, "kind": "AI_DRAFT"},
    )
    if j.requested_by is not None:
        missing = len(parsed["missingInformation"] or [])
        await notification_service.notify(
            s,
            [j.requested_by],
            "boe_draft_ready",
            f"Bill of Entry draft v{version} is ready for {reference}",
            f"{missing} field(s) still pending. Review and edit it before any submission."
            if missing
            else "Review and edit it before any submission.",
            link={"page": "Clearance", "id": str(assignment_id)},
            entity_type="assignment",
            entity_id=assignment_id,
            event_key=f"boe-draft-{version}",
        )


PREPARE: dict[AiJobKind, Callable[[AsyncSession, AiJob], Awaitable[Prepared]]] = {
    AiJobKind.DOCUMENT_VERIFICATION: _prepare_verification,
    AiJobKind.CORRECTION_SUGGEST: _prepare_suggest,
    AiJobKind.CORRECTION_CONFIRM: _prepare_confirm,
    AiJobKind.HUMAN_REVIEW_REQUEST: _prepare_review_request,
    AiJobKind.HUMAN_REVIEW_STATUS: _prepare_review_status,
    AiJobKind.BILL_OF_ENTRY_DRAFT: _prepare_bill_of_entry,
}
ON_FAILURE: dict[AiJobKind, Callable[[AsyncSession, AiJob], Awaitable[None]]] = {
    AiJobKind.DOCUMENT_VERIFICATION: _verification_fail,
}


# ---- built-in (local) jobs ---------------------------------------------------------------------


async def _run_local(job_id: uuid.UUID, started: float) -> None:
    try:
        async with _session() as session:
            job = await session.get(AiJob, job_id)
            if job is None:  # pragma: no cover - guarded in run()
                raise RuntimeError("job is missing")
            kind, payload = job.kind, dict(job.payload)
        results: dict[str, local_engine.DocResult] = {}
        if kind is AiJobKind.DOCUMENT_VERIFICATION:
            results = await _local_verification(payload)
        elif kind is AiJobKind.BILL_OF_ENTRY_DRAFT:
            ids = [item["versionId"] for item in payload["based_on"]]
            results = await _run_engine(await _context_inputs(ids), set(ids))
        async with _session() as session:
            job = await session.get(AiJob, job_id, with_for_update=True)
            if job is None or job.status is not AiJobStatus.RUNNING:
                return
            if kind is AiJobKind.DOCUMENT_VERIFICATION:
                await _store_local_results(session, payload, results)
            elif kind is AiJobKind.BILL_OF_ENTRY_DRAFT:
                await _local_bill_of_entry(session, job, results)
            else:
                await LOCAL_RUNNERS[kind](session, job)
            _finish(job, AiJobStatus.SUCCEEDED, started, None)
            _audit_finish(session, job)
            await session.commit()
    except ServiceError as exc:
        await _fail(job_id, exc, started)
    except Exception as exc:  # never let a background task die silently
        log.error("ai_job_crashed", job_id=str(job_id), error_type=type(exc).__name__)
        await _fail(job_id, ServiceError("INTERNAL_ERROR", "The job failed unexpectedly."), started)


async def _local_verification(
    payload: dict[str, Any],
) -> dict[str, local_engine.DocResult]:
    """Reads every current file of the request (the context for cross-document checks),
    then runs the engine in a worker thread, outside any database transaction."""
    request_id = uuid.UUID(payload["import_request_id"])
    targets = {t["version_id"] for t in payload["targets"]}
    if "context" in payload:  # an exporter AI Check: exactly the versions that take part
        return await _run_engine(await _context_inputs(payload["context"]), set(payload["context"]))
    async with _session() as session:
        rows = list(
            (
                await session.execute(
                    select(TradeDocument, TradeDocumentVersion)
                    .join(
                        TradeDocumentVersion,
                        TradeDocumentVersion.id == TradeDocument.current_version_id,
                    )
                    .where(
                        TradeDocument.import_request_id == request_id,
                        TradeDocument.party == DocumentParty.IMPORTER,
                        TradeDocument.removed_at.is_(None),
                    )
                    .order_by(TradeDocument.created_at)
                )
            ).all()
        )
        missing = targets - {str(version.id) for _, version in rows}
        if missing:  # replaced while queued: still verify the version that was asked for
            rows += list(
                (
                    await session.execute(
                        select(TradeDocument, TradeDocumentVersion)
                        .join(TradeDocument, TradeDocument.id == TradeDocumentVersion.document_id)
                        .where(TradeDocumentVersion.id.in_([uuid.UUID(m) for m in missing]))
                    )
                ).all()
            )
        items = []
        for document, version in rows:
            try:
                data = await read_file(version.storage_key)
            except AppError:
                if str(version.id) in targets:
                    raise ServiceError(
                        "FILE_MISSING", f"The file {version.original_filename} is missing."
                    ) from None
                continue
            items.append(
                local_engine.DocInput(
                    key=str(version.id),
                    kind=engine_kind(document.document_type),
                    filename=version.original_filename,
                    data=data,
                    content_type=version.content_type,
                )
            )
    return await _run_engine(items, targets)


# Exporter document types the built-in checks read like a known type; anything else is kept
# for a person to review rather than read with the wrong labels.
_ENGINE_KIND = {
    TradeDocumentType.LC_AMENDMENT: TradeDocumentType.LETTER_OF_CREDIT,
    TradeDocumentType.LC_AMENDMENT_ADVICE: TradeDocumentType.LETTER_OF_CREDIT,
    TradeDocumentType.EXPORT_LC_ADVICE: TradeDocumentType.LETTER_OF_CREDIT,
}


def engine_kind(kind: TradeDocumentType) -> TradeDocumentType:
    if kind in IMPORTER_DOCUMENT_TYPES:
        return kind
    return _ENGINE_KIND.get(kind, TradeDocumentType.OTHER)


async def _context_inputs(version_ids: list[str]) -> list[local_engine.DocInput]:
    async with _session() as session:
        rows = (
            await session.execute(
                select(TradeDocument, TradeDocumentVersion)
                .join(TradeDocument, TradeDocument.id == TradeDocumentVersion.document_id)
                .where(TradeDocumentVersion.id.in_([uuid.UUID(v) for v in version_ids]))
                .order_by(TradeDocument.created_at)
            )
        ).all()
        items = []
        for document, version in rows:
            try:
                data = await read_file(version.storage_key)
            except AppError:
                raise ServiceError(
                    "FILE_MISSING", f"The file {version.original_filename} is missing."
                ) from None
            items.append(
                local_engine.DocInput(
                    key=str(version.id),
                    kind=engine_kind(document.document_type),
                    filename=version.original_filename,
                    data=data,
                    content_type=version.content_type,
                )
            )
    return items


async def _run_engine(
    items: list[local_engine.DocInput], targets: set[str]
) -> dict[str, local_engine.DocResult]:
    timeout = get_settings().LOCAL_VERIFICATION_TIMEOUT_SECONDS
    try:
        with anyio.fail_after(timeout):
            return await anyio.to_thread.run_sync(
                partial(local_engine.verify, items, targets, now_utc().date()),
                abandon_on_cancel=True,
            )
    except TimeoutError:
        raise ServiceTimeout(
            "TIMEOUT", f"Verification didn't finish within {timeout:.0f} seconds."
        ) from None


async def _store_local_results(
    session: AsyncSession, payload: dict[str, Any], results: dict[str, local_engine.DocResult]
) -> None:
    for target in payload["targets"]:
        verification = await session.get(DocumentVerification, uuid.UUID(target["verification_id"]))
        result = results.get(target["version_id"])
        if verification is None or result is None:  # pragma: no cover - guarded above
            raise RuntimeError("verification is missing")
        verification.status = result.status
        verification.issues = result.issues
        verification.identified_document_type = result.identified_type
        verification.extracted_fields = result.extracted
        verification.notes = result.notes
        verification.missing_documents = []
        verification.engine = local_engine.ENGINE_NAME
        verification.recorded_at = now_utc()
    if "run_id" in payload:
        await _finish_run(session, uuid.UUID(payload["run_id"]), results)


_OTHER_NOTE = "Documents of type Other aren't checked automatically."


async def _finish_run(
    session: AsyncSession, run_id: uuid.UUID, results: dict[str, local_engine.DocResult]
) -> None:
    """Store every participating version's outcome on the run, then tell its owner."""
    run = await session.get(VerificationRun, run_id, with_for_update=True)
    if run is None or run.status is not VerificationRunStatus.PROCESSING:
        return
    stored: dict[str, Any] = {}
    for item in run.items:
        result = results.get(item["version_id"])
        if result is None:
            continue
        notes = [
            f"{item['label']} isn't read field by field automatically yet, so it needs a "
            "person to review it."
            if note == _OTHER_NOTE and item["type"] != TradeDocumentType.OTHER.value
            else note
            for note in result.notes
        ]
        stored[item["version_id"]] = {
            "status": result.status.value,
            "identified_document_type": result.identified_type,
            "issues": result.issues,
            "extracted_fields": result.extracted,
            "notes": notes,
        }
    run.results = stored
    run.status = VerificationRunStatus.COMPLETED
    run.finished_at = now_utc()
    request = await session.get(ImportRequest, run.import_request_id)
    reference = request.reference if request else ""
    discrepancies = sum(
        1 for r in stored.values() if r["status"] == VerificationResult.ISSUES_FOUND.value
    )
    link = {"page": "Documents", "id": str(run.import_request_id), "action": f"run:{run.id}"}
    if discrepancies:
        title = "AI discrepancy detected"
        body = (
            f"The AI Check of order {reference} found discrepancies in {discrepancies} "
            f"document{'s' if discrepancies != 1 else ''}."
        )
    else:
        title = "AI verification completed"
        body = f"The AI Check of {len(stored)} document(s) of order {reference} is complete."
    await notification_service.notify(
        session,
        [run.owner_id],
        "ai_check_completed",
        title,
        body,
        link=link,
        entity_type="verification_run",
        entity_id=run.id,
        event_key="finished",
    )
    activity_service.record(
        session,
        [run.owner_id],
        "ai_discrepancy" if discrepancies else "ai_check_completed",
        title,
        body,
        reference=reference,
        status="Discrepancy found" if discrepancies else "Completed",
        link=link,
        entity_type="verification_run",
        entity_id=run.id,
    )


async def _local_suggest(session: AsyncSession, job: AiJob) -> None:
    _, issue, document, _ = await _issue_context(session, job)
    suggestion = local_engine.suggestion_for(issue, TRADE_DOCUMENT_LABELS[document.document_type])
    if suggestion is None:
        raise ServiceError(
            "NO_SUGGESTION",
            "Tradexa only suggests a value that another uploaded document shows, and none does "
            "for this issue. Upload a corrected document or request human verification.",
        )
    job.result = suggestion


async def _local_confirm(session: AsyncSession, job: AiJob) -> None:
    verification, issue, _, request = await _issue_context(session, job)
    _record_correction(session, job, verification, issue, request, job.payload["suggestion"])


async def _local_bill_of_entry(
    session: AsyncSession, job: AiJob, results: dict[str, local_engine.DocResult]
) -> None:
    """Built-in drafter: fields from the documents' extracted values (importer documents and
    exporter documents shared with the agent), falling back to the order on record."""
    from app.services import boe_builder, sharing_service  # imported here: no import cycle

    assignment = await session.get(CnfAssignment, uuid.UUID(job.payload["assignment_id"]))
    if assignment is None:  # pragma: no cover - guarded when queued
        raise RuntimeError("assignment is missing")
    request = await session.get(ImportRequest, assignment.import_request_id)
    if request is None:  # pragma: no cover - guarded when queued
        raise RuntimeError("request is missing")
    based_on: list[dict[str, Any]] = job.payload["based_on"]
    docs = []
    for item in based_on:
        kind = TradeDocumentType(item["documentType"]) if item.get("documentType") else None
        if kind is None:  # pragma: no cover - drafts queued before documentType was recorded
            continue
        party = " (exporter)" if item.get("party") == DocumentParty.EXPORTER.value else ""
        docs.append(
            boe_builder.SourceDoc(item["versionId"], engine_kind(kind), item["type"] + party)
        )
    fallbacks = await _boe_fallbacks(session, request, sharing_service)
    body = boe_builder.build(docs, results, fallbacks)
    parsed = client.parse_bill_of_entry(body, BOE_FIELDS)
    await _store_bill_of_entry(session, job, assignment.id, request.reference, based_on, parsed)


async def _boe_fallbacks(
    session: AsyncSession, request: ImportRequest, sharing_service: Any
) -> dict[str, Any]:
    """Values on record (order, shipment, business profiles), each named as its source."""
    from app.services.boe_builder import Fallback

    order, profile, shipment_src = "Order record", "Business profile on Tradexa", "Shipment details"
    out: dict[str, Fallback] = {}

    def put(key: str, value: str | None, source: str) -> None:
        if value and value.strip():
            out[key] = Fallback(value.strip(), source)

    importer_app = await session.scalar(
        select(BusinessApplication).where(BusinessApplication.user_id == request.importer_id)
    )
    importer = await session.get(User, request.importer_id)
    put(
        "importerName",
        (importer_app.company_name if importer_app else None)
        or (importer.company_name if importer else None),
        profile,
    )
    if importer_app:
        put("importerBin", importer_app.bin_vat_number, profile)
        put(
            "importerAddress",
            ", ".join(
                p for p in (importer_app.address, importer_app.city, importer_app.country) if p
            ),
            profile,
        )
    parties = await sharing_service.order_parties(session, request)
    if parties.exporter_id:
        exporter_app = await session.scalar(
            select(BusinessApplication).where(BusinessApplication.user_id == parties.exporter_id)
        )
        exporter = await session.get(User, parties.exporter_id)
        put(
            "exporterName",
            (exporter_app.company_name if exporter_app else None)
            or (exporter.company_name if exporter else None),
            profile,
        )
        if exporter_app:
            put(
                "exporterAddress",
                ", ".join(
                    p for p in (exporter_app.address, exporter_app.city, exporter_app.country) if p
                ),
                profile,
            )
            put("countryOfExport", exporter_app.country, profile)
    put("customsOffice", PORT_LABELS.get(request.port_of_entry), order)
    put("countryOfOrigin", request.origin_country, order)
    put("hsCode", request.hs_code, order)
    put("goodsDescription", request.title, order)
    if request.quantity is not None:
        put("quantity", f"{request.quantity} {request.unit or ''}".strip(), order)
    shipment = await session.scalar(
        select(Shipment).where(Shipment.import_request_id == request.id)
    )
    if shipment:
        put("billOfLadingNumber", shipment.bill_of_lading_number, shipment_src)
        put("portOfLoading", shipment.port_of_loading, shipment_src)
        put(
            "vesselVoyage",
            " / ".join(p for p in (shipment.vessel_name, shipment.voyage_number) if p),
            shipment_src,
        )
    return out


LOCAL_RUNNERS: dict[AiJobKind, Callable[[AsyncSession, AiJob], Awaitable[None]]] = {
    AiJobKind.CORRECTION_SUGGEST: _local_suggest,
    AiJobKind.CORRECTION_CONFIRM: _local_confirm,
}


# ---- user-facing ----------------------------------------------------------------------------


async def get_own(db: AsyncSession, user: User, job_id: uuid.UUID) -> AiJob:
    job = await db.scalar(select(AiJob).where(AiJob.id == job_id, AiJob.requested_by == user.id))
    if job is None:
        raise AppError(404, "NOT_FOUND", "Job not found.")
    return job


async def retry(db: AsyncSession, user: User, job_id: uuid.UUID, ip: str | None) -> AiJob:
    """The user's retry of a failed job: a new job row with attempt + 1."""
    job = await get_own(db, user, job_id)
    if job.status not in (AiJobStatus.FAILED, AiJobStatus.TIMED_OUT):
        raise AppError(409, "JOB_NOT_RETRYABLE", "Only failed jobs can be retried.")
    newer = await db.scalar(select(AiJob.id).where(AiJob.retry_of == job.id))
    if newer is not None:
        raise AppError(409, "JOB_NOT_RETRYABLE", "This job has already been retried.")
    payload = dict(job.payload)
    created: list[DocumentVerification] = []
    if job.kind is AiJobKind.DOCUMENT_VERIFICATION:
        targets = payload.get("targets") or [{"version_id": payload["version_id"]}]
        new_targets = []
        for target in targets:
            verification = DocumentVerification(
                version_id=uuid.UUID(target["version_id"]),
                status=VerificationResult.PROCESSING,
                engine=local_engine.ENGINE_NAME if payload.get("engine") == LOCAL else "external",
                requested_by=user.id,
            )
            db.add(verification)
            created.append(verification)
            new_targets.append({**target, "verification_id": None})
        await db.flush()
        for target, verification in zip(new_targets, created, strict=True):
            target["verification_id"] = str(verification.id)
        if "targets" in payload:
            payload["targets"] = new_targets
        else:
            payload["verification_id"] = new_targets[0]["verification_id"]
    new_job = await enqueue(
        db,
        job.kind,
        user,
        entity_type=job.entity_type or "",
        entity_id=uuid.UUID(job.entity_id) if job.entity_id else uuid.uuid4(),
        payload=payload,
        attempt=job.attempt + 1,
        retry_of=job.id,
        ip=ip,
    )
    for verification in created:
        verification.ai_job_id = new_job.id
    return new_job
