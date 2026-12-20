"""Annual renewal and re-verification of business registration documents, for any
registered business (importer, exporter, C&F agent). Order documents are not handled here."""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Header, Response, UploadFile, status

from app.core.deps import Client, CurrentUser, DbSession
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.schemas.application import PaymentOut
from app.schemas.exporter import (
    RenewalIn,
    RenewalOverviewOut,
    RenewalPayIn,
    SubmissionOut,
    SubmissionPatchIn,
)
from app.services import renewal_service

router = APIRouter(prefix="/renewals", tags=["renewals"])


async def _out(db: DbSession, submission: object) -> SubmissionOut:
    return (await renewal_service.submissions_out(db, [submission]))[0]  # type: ignore[list-item]


@router.get("", response_model=RenewalOverviewOut)
async def overview(user: CurrentUser, db: DbSession) -> RenewalOverviewOut:
    return await renewal_service.overview(db, user)


@router.post("", response_model=SubmissionOut, status_code=status.HTTP_201_CREATED)
async def start(data: RenewalIn, user: CurrentUser, db: DbSession, client: Client) -> SubmissionOut:
    enforce("renewal_write", ["20/minute"], str(user.id))
    return await _out(db, await renewal_service.create(db, user, data, client.ip))


@router.get("/{submission_id}", response_model=SubmissionOut)
async def get(submission_id: uuid.UUID, user: CurrentUser, db: DbSession) -> SubmissionOut:
    return await _out(db, await renewal_service.own(db, user, submission_id))


@router.patch("/{submission_id}", response_model=SubmissionOut)
async def patch(
    submission_id: uuid.UUID, data: SubmissionPatchIn, user: CurrentUser, db: DbSession
) -> SubmissionOut:
    return await _out(db, await renewal_service.patch(db, user, submission_id, data))


@router.post("/{submission_id}/documents", response_model=SubmissionOut)
async def upload(
    submission_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    client: Client,
    file: Annotated[UploadFile, File()],
) -> SubmissionOut:
    enforce("renewal_upload", ["20/minute"], str(user.id))
    return await _out(db, await renewal_service.upload(db, user, submission_id, file, client.ip))


@router.get("/{submission_id}/documents", response_class=Response)
async def download(submission_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    data, submission = await renewal_service.read(db, user, submission_id)
    return attachment(
        data,
        submission.content_type or "application/octet-stream",
        submission.original_filename or "document",
    )


@router.post("/{submission_id}/payments", response_model=PaymentOut)
async def pay(
    submission_id: uuid.UUID,
    data: RenewalPayIn,
    user: CurrentUser,
    db: DbSession,
    client: Client,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PaymentOut:
    enforce("renewal_payment", ["10/minute"], str(user.id))
    payment = await renewal_service.pay(db, user, submission_id, data, idempotency_key, client.ip)
    return PaymentOut.from_payment(payment)


@router.post("/{submission_id}/submit", response_model=SubmissionOut)
async def submit(
    submission_id: uuid.UUID, user: CurrentUser, db: DbSession, client: Client
) -> SubmissionOut:
    return await _out(db, await renewal_service.submit(db, user, submission_id, client.ip))
