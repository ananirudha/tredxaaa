"""Trade workflow endpoints for importers and exporters, the C&F directory, AI jobs,
human reviews and complaints. Every route requires an approved, active business account."""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Header, Query, Response, UploadFile, status

from app.config import get_settings
from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.models import IMPORTER_DOCUMENT_TYPES, ImportRequestStatus
from app.schemas.common import PORT_LABELS, TRADE_DOCUMENT_LABELS
from app.schemas.trade import (
    AgentPage,
    CancelIn,
    ComplaintIn,
    ComplaintOut,
    ConfirmCorrectionIn,
    DocumentListOut,
    DocumentValidationOut,
    ExporterOut,
    ExporterRequestOut,
    HumanReviewIn,
    HumanReviewOut,
    HumanReviewQuoteIn,
    HumanReviewQuoteOut,
    ImportRequestIn,
    ImportRequestOut,
    ImportRequestPatch,
    JobOut,
    LinkExporterIn,
    RequirementsOut,
    SubmitOut,
)
from app.services import assignment_service, feedback_service, settings_service, trade_service
from app.services.ai import client as ai_client
from app.services.ai import jobs
from app.services.verification import gemini
from app.services.verification.text import ocr_available

router = APIRouter(tags=["trade"])

UPLOAD_LIMITS = ["20/minute"]


@router.get("/import-requests/requirements", response_model=RequirementsOut)
async def requirements(db: DbSession) -> RequirementsOut:
    """Public: required shipment documents and what the AI services can do right now."""
    fee, currency = await trade_service.human_review_fee(db)
    required = await settings_service.required_trade_documents(db)
    engine = trade_service.verification_engine()
    return RequirementsOut(
        required_types=[TRADE_DOCUMENT_LABELS[t] for t in required],
        all_types=[TRADE_DOCUMENT_LABELS[t] for t in IMPORTER_DOCUMENT_TYPES],
        ports=list(PORT_LABELS.values()),
        max_file_bytes=get_settings().MAX_TRADE_DOCUMENT_BYTES,
        verification_available=engine is not None,
        verification_engine=engine,
        # Gemini reads scans and photos itself, so they don't need Tesseract when it is on.
        ocr_available=engine == "local" and (ocr_available() or gemini.enabled()),
        human_review_available=ai_client.endpoint("human_review") is not None,
        # Without an external service, Tradexa's built-in drafter prepares the draft.
        bill_of_entry_available=True,
        human_review_fee=fee,
        currency=currency,
    )


# ---- import requests ----------------------------------------------------------------------


@router.post(
    "/import-requests", response_model=ImportRequestOut, status_code=status.HTTP_201_CREATED
)
async def create_request(
    data: ImportRequestIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ImportRequestOut:
    request = await trade_service.create_request(db, user, data, client.ip)
    return await trade_service.request_out(db, request)


@router.get("/import-requests", response_model=list[ImportRequestOut])
async def list_requests(
    user: VerifiedBusiness,
    db: DbSession,
    status_filter: Annotated[ImportRequestStatus | None, Query(alias="status")] = None,
) -> list[ImportRequestOut]:
    return await trade_service.list_requests(db, user, status_filter)


@router.get("/import-requests/{request_id}", response_model=ImportRequestOut)
async def get_request(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> ImportRequestOut:
    return await trade_service.request_out(
        db, await trade_service.own_request(db, user, request_id)
    )


@router.patch("/import-requests/{request_id}", response_model=ImportRequestOut)
async def update_request(
    request_id: uuid.UUID,
    data: ImportRequestPatch,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ImportRequestOut:
    request = await trade_service.update_request(db, user, request_id, data, client.ip)
    return await trade_service.request_out(db, request)


@router.post("/import-requests/{request_id}/cancel", response_model=ImportRequestOut)
async def cancel_request(
    request_id: uuid.UUID, data: CancelIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ImportRequestOut:
    request = await trade_service.cancel_request(db, user, request_id, data.reason, client.ip)
    return await trade_service.request_out(db, request)


@router.post("/import-requests/{request_id}/exporter", response_model=ImportRequestOut)
async def link_exporter(
    request_id: uuid.UUID,
    data: LinkExporterIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ImportRequestOut:
    request = await trade_service.link_exporter(db, user, request_id, data.exporter_id, client.ip)
    return await trade_service.request_out(db, request)


@router.delete("/import-requests/{request_id}/exporter", response_model=ImportRequestOut)
async def unlink_exporter(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> ImportRequestOut:
    request = await trade_service.unlink_exporter(db, user, request_id, client.ip)
    return await trade_service.request_out(db, request)


@router.get("/exporters", response_model=list[ExporterOut])
async def exporters(
    _: VerifiedBusiness,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[ExporterOut]:
    return await trade_service.search_exporters(db, q)


# ---- documents ----------------------------------------------------------------------------


@router.post("/import-requests/{request_id}/documents", response_model=DocumentListOut)
async def upload_document(
    request_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    document_type: Annotated[str, Form(max_length=100)],
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    replace_document_id: Annotated[uuid.UUID | None, Form()] = None,
) -> DocumentListOut:
    enforce("trade_upload", UPLOAD_LIMITS, f"user:{user.id}")
    await trade_service.upload_document(
        db, user, request_id, document_type, file, replace_document_id, client.ip
    )
    await db.flush()
    return await trade_service.document_list(
        db, await trade_service.own_request(db, user, request_id)
    )


@router.get("/import-requests/{request_id}/documents", response_model=DocumentListOut)
async def list_documents(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> DocumentListOut:
    return await trade_service.document_list(
        db, await trade_service.own_request(db, user, request_id)
    )


@router.get(
    "/import-requests/{request_id}/documents/validation", response_model=DocumentValidationOut
)
async def validate_documents(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> DocumentValidationOut:
    """Whether every required document type has a stored file (Start AI Verification)."""
    return await trade_service.document_validation(
        db, await trade_service.own_request(db, user, request_id)
    )


@router.get("/documents/{document_id}/versions/{version_id}/file", response_class=Response)
async def download_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> Response:
    data, version = await trade_service.read_version(db, user, document_id, version_id, client.ip)
    return attachment(data, version.content_type, version.original_filename)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_document(
    document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    await trade_service.remove_document(db, user, document_id, client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/documents/{document_id}/verify", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED
)
async def verify_document(
    document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> JobOut:
    return JobOut.from_job(await trade_service.verify_document(db, user, document_id, client.ip))


@router.post("/import-requests/{request_id}/submit", response_model=SubmitOut)
async def submit_request(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> SubmitOut:
    request, queued = await trade_service.submit_request(db, user, request_id, client.ip)
    return SubmitOut(
        import_request=await trade_service.request_out(db, request),
        jobs=[JobOut.from_job(j) for j in queued],
    )


@router.post(
    "/verifications/{verification_id}/issues/{issue_id}/corrections/suggest",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def suggest_correction(
    verification_id: uuid.UUID, issue_id: str, user: VerifiedBusiness, db: DbSession, client: Client
) -> JobOut:
    job = await trade_service.suggest_correction(db, user, verification_id, issue_id, client.ip)
    return JobOut.from_job(job)


@router.post(
    "/verifications/{verification_id}/issues/{issue_id}/corrections/confirm",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def confirm_correction(
    verification_id: uuid.UUID,
    issue_id: str,
    data: ConfirmCorrectionIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> JobOut:
    job = await trade_service.confirm_correction(
        db, user, verification_id, issue_id, data.suggestion_job_id, client.ip
    )
    return JobOut.from_job(job)


# ---- AI jobs ------------------------------------------------------------------------------


@router.get("/ai-jobs/{job_id}", response_model=JobOut)
async def get_job(job_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> JobOut:
    return JobOut.from_job(await jobs.get_own(db, user, job_id))


@router.post("/ai-jobs/{job_id}/retry", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_job(
    job_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> JobOut:
    return JobOut.from_job(await jobs.retry(db, user, job_id, client.ip))


# ---- human review -----------------------------------------------------------------------------


@router.post("/human-reviews/quote", response_model=HumanReviewQuoteOut)
async def quote(
    data: HumanReviewQuoteIn, user: VerifiedBusiness, db: DbSession
) -> HumanReviewQuoteOut:
    jobs.require_configured("human_review")
    _, request = await trade_service.readable_document(db, user, data.document_id)
    if request.importer_id != user.id:
        await trade_service.own_request(db, user, request.id)  # 404 for anyone else
    fee, currency = await trade_service.human_review_fee(db)
    return HumanReviewQuoteOut(fee=fee, currency=currency)


@router.post("/human-reviews", response_model=HumanReviewOut, status_code=status.HTTP_201_CREATED)
async def request_review(
    data: HumanReviewIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> HumanReviewOut:
    enforce("payment", ["10/minute"], f"user:{user.id}")
    review = await trade_service.request_human_review(db, user, data, idempotency_key, client.ip)
    return trade_service.review_out(review)


@router.get("/human-reviews/{review_id}", response_model=HumanReviewOut)
async def get_review(review_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> HumanReviewOut:
    return trade_service.review_out(await trade_service.own_review(db, user, review_id))


@router.post(
    "/human-reviews/{review_id}/refresh",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def refresh_review(
    review_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> JobOut:
    return JobOut.from_job(await trade_service.refresh_review(db, user, review_id, client.ip))


# ---- C&F directory ----------------------------------------------------------------------------


@router.get("/cnf-agents", response_model=AgentPage)
async def agents(
    _: VerifiedBusiness,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=100)] = None,
    station: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 12,
) -> AgentPage:
    return await assignment_service.list_agents(db, q, station, page, size)


# ---- complaints -----------------------------------------------------------------------------


@router.post("/complaints", response_model=ComplaintOut, status_code=status.HTTP_201_CREATED)
async def create_complaint(
    data: ComplaintIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ComplaintOut:
    enforce("complaint", ["5/hour"], f"user:{user.id}")
    return feedback_service.complaint_out(
        await feedback_service.create_complaint(db, user, data, client.ip)
    )


@router.get("/complaints", response_model=list[ComplaintOut])
async def own_complaints(user: VerifiedBusiness, db: DbSession) -> list[ComplaintOut]:
    return await feedback_service.own_complaints(db, user)


# ---- exporter -------------------------------------------------------------------------------


@router.get("/exporter/import-requests", response_model=list[ExporterRequestOut])
async def exporter_requests(user: VerifiedBusiness, db: DbSession) -> list[ExporterRequestOut]:
    return await trade_service.exporter_requests(db, user)


@router.post(
    "/exporter/import-requests/{request_id}/confirm", status_code=status.HTTP_204_NO_CONTENT
)
async def confirm_link(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    await trade_service.answer_link(db, user, request_id, True, client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/exporter/import-requests/{request_id}/decline", status_code=status.HTTP_204_NO_CONTENT
)
async def decline_link(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    await trade_service.answer_link(db, user, request_id, False, client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
