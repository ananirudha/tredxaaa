from typing import Annotated

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile, status

from app.config import get_settings
from app.core.deps import Client, DbSession, require_roles
from app.core.errors import AppError
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.models import DocumentKind, Role, User
from app.schemas.application import (
    ApplicationOut,
    BusinessIn,
    LegalIn,
    PayIn,
    PaymentOut,
    PersonalIn,
    RequirementsOut,
    parse_document_kind,
)
from app.schemas.common import role_display
from app.services import application_service, settings_service

router = APIRouter(prefix="/applications", tags=["applications"])

# Staff accounts are never reviewed, so they have no application (403 FORBIDDEN).
Applicant = Annotated[User, Depends(require_roles("Importer", "Exporter", "C&F Agent"))]


def _kind(kind: str) -> DocumentKind:
    parsed = parse_document_kind(kind)
    if parsed is None:
        raise AppError(404, "NOT_FOUND", "Unknown document type.")
    return parsed


@router.get("/requirements", response_model=RequirementsOut)
async def requirements(db: DbSession) -> RequirementsOut:
    """Public: what each account type must upload, the fee and the review time."""
    values = await settings_service.get_many(
        db, "registration_required_documents", "registration_fee_minor", "review_sla_hours"
    )
    return RequirementsOut(
        required_documents={
            role_display(Role(code)): kinds
            for code, kinds in values["registration_required_documents"].items()
        },
        fee_amount=values["registration_fee_minor"],
        fee_currency=get_settings().REGISTRATION_FEE_CURRENCY,
        review_sla_hours=values["review_sla_hours"],
    )


@router.get("/me", response_model=ApplicationOut)
async def get_application(user: Applicant, db: DbSession, client: Client) -> ApplicationOut:
    application = await application_service.get_or_create(db, user, client.ip)
    return await application_service.to_out(db, application)


@router.put("/me/personal", response_model=ApplicationOut)
async def save_personal(
    data: PersonalIn, user: Applicant, db: DbSession, client: Client
) -> ApplicationOut:
    application = await application_service.editable(db, user, client.ip)
    application_service.save_personal(db, user, application, data, client.ip)
    return await application_service.to_out(db, application)


@router.put("/me/business", response_model=ApplicationOut)
async def save_business(
    data: BusinessIn, user: Applicant, db: DbSession, client: Client
) -> ApplicationOut:
    application = await application_service.editable(db, user, client.ip)
    application_service.save_business(db, user, application, data, client.ip)
    return await application_service.to_out(db, application)


@router.put("/me/legal", response_model=ApplicationOut)
async def save_legal(
    data: LegalIn, user: Applicant, db: DbSession, client: Client
) -> ApplicationOut:
    application = await application_service.editable(db, user, client.ip)
    application_service.save_legal(db, user, application, data, client.ip)
    return await application_service.to_out(db, application)


@router.post("/me/documents/{kind}", response_model=ApplicationOut)
async def upload_document(
    kind: str,
    file: Annotated[UploadFile, File()],
    user: Applicant,
    db: DbSession,
    client: Client,
) -> ApplicationOut:
    enforce("document_upload", ["20/minute"], f"user:{user.id}")
    document_kind = _kind(kind)
    application = await application_service.editable(db, user, client.ip)
    await application_service.upload_document(db, user, application, document_kind, file, client.ip)
    await db.flush()
    return await application_service.to_out(db, application)


@router.delete("/me/documents/{kind}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(kind: str, user: Applicant, db: DbSession, client: Client) -> Response:
    document_kind = _kind(kind)
    application = await application_service.editable(db, user, client.ip)
    await application_service.delete_document(db, user, application, document_kind, client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me/documents/{kind}", response_class=Response)
async def download_document(kind: str, user: Applicant, db: DbSession) -> Response:
    document_kind = _kind(kind)
    application = await application_service.get_application(db, user.id)
    if application is None:
        raise AppError(404, "NOT_FOUND", "This document hasn't been uploaded.")
    stored = await application_service.read_document(application, document_kind)
    return attachment(stored.data, stored.content_type, stored.filename)


@router.post("/me/payments", response_model=PaymentOut)
async def pay(
    data: PayIn,
    user: Applicant,
    db: DbSession,
    client: Client,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> PaymentOut:
    enforce("payment", ["10/minute"], f"user:{user.id}")
    payment = await application_service.pay(db, user, data, idempotency_key, client.ip)
    return PaymentOut.from_payment(payment)


@router.post("/me/submit", response_model=ApplicationOut)
async def submit(user: Applicant, db: DbSession, client: Client) -> ApplicationOut:
    application = await application_service.editable(db, user, client.ip)
    await application_service.submit(db, user, application, client.ip)
    return await application_service.to_out(db, application)
