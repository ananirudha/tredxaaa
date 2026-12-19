"""Business registration: the draft application, its steps, documents and submission."""

import hashlib
import re
import secrets
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import UploadFile
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.db import after_commit, on_rollback
from app.models import (
    ApplicationDocument,
    ApplicationReview,
    ApplicationStatus,
    BusinessApplication,
    DocumentKind,
    Payment,
    PaymentPurpose,
    PaymentStatus,
    ReviewDecision,
    Role,
    User,
)
from app.models.application import application_reference_seq
from app.models.enums import EDITABLE_APPLICATION_STATUSES
from app.schemas.application import (
    DISPLAY_TO_PAYMENT_METHOD,
    ApplicationOut,
    BusinessIn,
    ChangesRequestedOut,
    LegalIn,
    PayIn,
    PersonalIn,
)
from app.services import audit_service, email_service, notification_service, settings_service
from app.services.payments import get_provider
from app.services.storage import StorageError, StorageNotFound, get_storage

LOCKED_MESSAGE = "Your application has already been submitted."
REQUIRED_DOCUMENTS = (DocumentKind.LICENCE, DocumentKind.TRADE_LICENCE, DocumentKind.ETIN)

# Magic numbers: the server trusts file contents, not the file name or Content-Type.
_DOCUMENT_TYPES: tuple[tuple[bytes, str, str], ...] = (
    (b"%PDF-", "pdf", "application/pdf"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
)
_CHUNK = 64 * 1024


def _licence_short(role: Role) -> str:
    return "IRC" if role is Role.IMPORTER else "ERC"


def document_label(kind: DocumentKind, role: Role) -> str:
    if kind is DocumentKind.LICENCE:
        if role is Role.CNF_AGENT:
            return "C&F Agent Licence"
        return f"{_licence_short(role)} certificate"
    return {
        DocumentKind.TRADE_LICENCE: "Trade Licence",
        DocumentKind.ETIN: "e-TIN certificate",
        DocumentKind.BIN: "BIN certificate",
    }[kind]


# ---- loading -------------------------------------------------------------------


async def get_application(
    db: AsyncSession, user_id: Any, *, for_update: bool = False
) -> BusinessApplication | None:
    stmt = select(BusinessApplication).where(BusinessApplication.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return await db.scalar(stmt)


async def get_or_create(
    db: AsyncSession, user: User, ip: str | None, *, for_update: bool = False
) -> BusinessApplication:
    application = await get_application(db, user.id, for_update=for_update)
    if application is not None:
        return application
    # ON CONFLICT: two tabs opening the registration at once must not fail.
    created = await db.execute(
        insert(BusinessApplication)
        .values(
            id=uuid.uuid4(),
            user_id=user.id,
            account_type=user.role,
            status=ApplicationStatus.DRAFT,
            contact_name=user.full_name[:200] or None,
            contact_email=user.email,
            country="Bangladesh",
        )
        .on_conflict_do_nothing(index_elements=["user_id"])
        .returning(BusinessApplication.id)
    )
    if created.scalar_one_or_none() is not None:
        audit_service.record(
            db, "application.created", actor_id=user.id, target_user_id=user.id, ip=ip
        )
    application = await get_application(db, user.id, for_update=for_update)
    if application is None:  # pragma: no cover - the row exists after the upsert
        raise AppError(500, "INTERNAL_ERROR", "Your application could not be created.")
    return application


async def editable(db: AsyncSession, user: User, ip: str | None) -> BusinessApplication:
    """The user's application, locked for this transaction, while the applicant may edit it
    (a draft, or after an administrator asked for changes)."""
    application = await get_or_create(db, user, ip, for_update=True)
    if application.status not in EDITABLE_APPLICATION_STATUSES:
        raise AppError(409, "APPLICATION_LOCKED", LOCKED_MESSAGE)
    return application


# ---- completeness ----------------------------------------------------------------


def _model_errors(model: type[BaseModel], data: dict[str, Any]) -> dict[str, str]:
    try:
        model.model_validate(data)
    except ValidationError as exc:
        errors: dict[str, str] = {}
        for err in exc.errors():
            key = str(err["loc"][0]) if err["loc"] else "body"
            errors.setdefault(key, str(err["msg"]).removeprefix("Value error, "))
        return errors
    return {}


def business_role_errors(role: Role, data: BusinessIn | dict[str, Any]) -> dict[str, str]:
    phone = data.business_phone if isinstance(data, BusinessIn) else data.get("business_phone")
    if role is not Role.CNF_AGENT and not phone:
        return {"business_phone": "Enter the business contact number."}
    return {}


def legal_role_errors(role: Role, data: LegalIn) -> dict[str, str]:
    """Which legal fields are required depends on the account type (see RegistrationFlow)."""
    errors: dict[str, str] = {}
    if role is Role.CNF_AGENT:
        if not data.issuing_authority:
            errors["issuing_authority"] = "Enter the issuing authority."
        if data.licence_issue_date is None:
            errors["licence_issue_date"] = "Select the licence issue date."
        if data.licence_expiry_date is None:
            errors["licence_expiry_date"] = "Select the licence expiry date."
        if not data.customs_station:
            errors["customs_station"] = "Enter the customs station or jurisdiction."
        start, label = data.licence_issue_date, "licence expiry date"
    else:
        short = _licence_short(role)
        if data.licence_registration_date is None:
            errors["licence_registration_date"] = f"Select the {short} registration date."
        start, label = data.licence_registration_date, f"{short} expiry date"
    expiry = data.licence_expiry_date
    if expiry is not None and start is not None and expiry <= start:
        errors["licence_expiry_date"] = f"The {label} must be after the issue/registration date."
    return errors


def _personal_data(app: BusinessApplication) -> dict[str, Any]:
    return {
        "contact_name": app.contact_name or "",
        "contact_email": app.contact_email or "",
        "contact_phone": app.contact_phone or "",
        "designation": app.designation or "",
    }


def _business_data(app: BusinessApplication) -> dict[str, Any]:
    return {
        "company_name": app.company_name or "",
        "business_type": app.business_type or "",
        "address": app.address or "",
        "district": app.district or "",
        "city": app.city or "",
        "country": app.country or "",
        "business_phone": app.business_phone,
        "website": app.website,
    }


def _legal_data(app: BusinessApplication) -> dict[str, Any]:
    return {
        "licence_number": app.licence_number or "",
        "licence_registration_date": app.licence_registration_date,
        "licence_expiry_date": app.licence_expiry_date,
        "licence_issue_date": app.licence_issue_date,
        "issuing_authority": app.issuing_authority,
        "customs_station": app.customs_station,
        "trade_licence_number": app.trade_licence_number or "",
        "etin_number": app.etin_number or "",
        "bin_vat_number": app.bin_vat_number,
    }


def step_errors(
    app: BusinessApplication, required: Sequence[DocumentKind] = REQUIRED_DOCUMENTS
) -> dict[int, dict[str, str]]:
    """Field errors per step (2-5) for the stored values; an empty dict means complete."""
    role = Role(app.account_type)
    personal = _model_errors(PersonalIn, _personal_data(app))

    business_data = _business_data(app)
    business = _model_errors(BusinessIn, business_data)
    business = {**business_role_errors(role, business_data), **business}

    legal_data = _legal_data(app)
    legal = _model_errors(LegalIn, legal_data)
    if not legal:
        legal = legal_role_errors(role, LegalIn.model_validate(legal_data))

    present = {DocumentKind(d.kind) for d in app.documents}
    documents = {
        f"documents.{kind.value}": f"Upload the {document_label(kind, role)}."
        for kind in required
        if kind not in present
    }
    return {2: personal, 3: business, 4: legal, 5: documents}


def completed_steps(
    app: BusinessApplication, required: Sequence[DocumentKind] = REQUIRED_DOCUMENTS
) -> list[int]:
    return [step for step, errors in step_errors(app, required).items() if not errors]


async def required_documents(db: AsyncSession, app: BusinessApplication) -> list[DocumentKind]:
    return await settings_service.required_registration_documents(db, Role(app.account_type))


async def require_complete(db: AsyncSession, app: BusinessApplication) -> None:
    missing: dict[str, str] = {}
    for errors in step_errors(app, await required_documents(db, app)).values():
        missing.update(errors)
    if missing:
        raise AppError(
            409,
            "APPLICATION_INCOMPLETE",
            "Complete every registration step before continuing.",
            missing,
        )


def has_paid(app: BusinessApplication) -> bool:
    return any(p.status is PaymentStatus.SUCCEEDED for p in app.payments)


async def latest_review(db: AsyncSession, app: BusinessApplication) -> ApplicationReview | None:
    review: ApplicationReview | None = await db.scalar(
        select(ApplicationReview)
        .where(ApplicationReview.application_id == app.id)
        .order_by(ApplicationReview.created_at.desc())
        .limit(1)
    )
    return review


async def to_out(db: AsyncSession, app: BusinessApplication) -> ApplicationOut:
    settings = get_settings()
    values = await settings_service.get_many(db, "registration_fee_minor", "review_sla_hours")
    required = await required_documents(db, app)
    steps = completed_steps(app, required)
    changes = None
    if app.status is ApplicationStatus.CHANGES_REQUESTED:
        review = await latest_review(db, app)
        if review is not None and review.decision is ReviewDecision.CHANGES_REQUESTED:
            changes = ChangesRequestedOut(
                message=review.note or "",
                documents=[DocumentKind(k).value for k in review.requested_documents or []],
                steps=list(review.requested_steps or []),
                requested_at=review.created_at,
            )
    return ApplicationOut.build(
        app,
        completed_steps=steps,
        can_pay=(
            app.status is ApplicationStatus.DRAFT and steps == [2, 3, 4, 5] and not has_paid(app)
        ),
        fee_amount=values["registration_fee_minor"],
        fee_currency=settings.REGISTRATION_FEE_CURRENCY,
        required_documents=[k.value for k in required],
        review_sla_hours=values["review_sla_hours"],
        changes_requested=changes,
    )


# ---- steps ---------------------------------------------------------------------


def _record_step(
    db: AsyncSession, user: User, app: BusinessApplication, step: str, ip: str | None
) -> None:
    audit_service.record(
        db,
        "application.step_saved",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        details={"application_id": str(app.id), "step": step},
    )


def save_personal(
    db: AsyncSession, user: User, app: BusinessApplication, data: PersonalIn, ip: str | None
) -> None:
    app.contact_name = data.contact_name
    app.contact_email = data.contact_email
    app.contact_phone = data.contact_phone
    app.designation = data.designation
    _record_step(db, user, app, "personal", ip)


def _raise_fields(errors: dict[str, str]) -> None:
    if errors:
        raise AppError(422, "VALIDATION_ERROR", next(iter(errors.values())), errors)


def save_business(
    db: AsyncSession, user: User, app: BusinessApplication, data: BusinessIn, ip: str | None
) -> None:
    role = Role(app.account_type)
    _raise_fields(business_role_errors(role, data))
    app.company_name = data.company_name
    app.business_type = data.business_type
    app.address = data.address
    app.district = data.district
    app.city = data.city
    app.country = data.country
    # C&F agents are not asked for a business phone or website.
    is_agent = role is Role.CNF_AGENT
    app.business_phone = None if is_agent else data.business_phone
    app.website = None if is_agent else data.website
    _record_step(db, user, app, "business", ip)


def save_legal(
    db: AsyncSession, user: User, app: BusinessApplication, data: LegalIn, ip: str | None
) -> None:
    role = Role(app.account_type)
    _raise_fields(legal_role_errors(role, data))
    is_agent = role is Role.CNF_AGENT
    app.licence_number = data.licence_number
    app.licence_expiry_date = data.licence_expiry_date
    # Both shapes share the columns; keep only the fields this account type uses.
    app.licence_registration_date = None if is_agent else data.licence_registration_date
    app.licence_issue_date = data.licence_issue_date if is_agent else None
    app.issuing_authority = data.issuing_authority if is_agent else None
    app.customs_station = data.customs_station if is_agent else None
    app.trade_licence_number = data.trade_licence_number
    app.etin_number = data.etin_number
    app.bin_vat_number = data.bin_vat_number
    _record_step(db, user, app, "legal", ip)


# ---- documents -------------------------------------------------------------------


def _sniff(head: bytes) -> tuple[str, str] | None:
    for magic, ext, media_type in _DOCUMENT_TYPES:
        if head.startswith(magic):
            return ext, media_type
    return None


def sanitize_filename(name: str | None, ext: str) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = unicodedata.normalize("NFC", base)
    base = "".join(ch for ch in base if unicodedata.category(ch)[0] != "C")
    base = re.sub(r"[^\w .()\-]", "_", base).strip(" .")
    if not base:
        base = f"document.{ext}"
    if len(base) > 255:
        stem, dot, suffix = base.rpartition(".")
        base = (stem[: 250 - len(suffix)] + dot + suffix) if dot else base[:255]
    return base


@dataclass(frozen=True)
class StoredFile:
    data: bytes
    content_type: str
    filename: str


async def upload_document(
    db: AsyncSession,
    user: User,
    app: BusinessApplication,
    kind: DocumentKind,
    upload: UploadFile,
    ip: str | None,
) -> ApplicationDocument:
    limit = get_settings().MAX_DOCUMENT_BYTES
    head = await upload.read(8)
    if not head:
        message = "This file is empty. Choose another file."
        raise AppError(400, "EMPTY_DOCUMENT", message, {"file": message})
    detected = _sniff(head)
    if detected is None:
        message = "Choose a PDF, JPG or PNG file."
        raise AppError(415, "UNSUPPORTED_DOCUMENT_TYPE", message, {"file": message})
    ext, media_type = detected

    digest = hashlib.sha256(head)
    data = bytearray(head)
    while chunk := await upload.read(_CHUNK):
        if len(data) + len(chunk) > limit:
            message = "The file must be 10 MB or smaller."
            raise AppError(413, "DOCUMENT_TOO_LARGE", message, {"file": message})
        digest.update(chunk)
        data += chunk

    storage = get_storage()
    key = f"applications/{app.id}/{kind.value.lower()}-{secrets.token_hex(16)}.{ext}"
    await storage.put(key, bytes(data), media_type)

    async def remove_new() -> None:
        await storage.delete(key)

    on_rollback(db, remove_new)

    document = next((d for d in app.documents if d.kind is kind), None)
    old_key = document.storage_key if document else None
    if document is None:
        document = ApplicationDocument(application_id=app.id, kind=kind)
        app.documents.append(document)
    document.storage_key = key
    document.original_filename = sanitize_filename(upload.filename, ext)
    document.content_type = media_type
    document.size_bytes = len(data)
    document.sha256 = digest.hexdigest()
    document.uploaded_at = now_utc()

    if old_key:

        async def remove_old() -> None:
            await storage.delete(old_key)

        after_commit(db, remove_old)

    audit_service.record(
        db,
        "application.document_uploaded",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        details={
            "application_id": str(app.id),
            "kind": kind.value,
            "size": len(data),
            "sha256": document.sha256,
            "replaced": old_key is not None,
        },
    )
    return document


def _document(app: BusinessApplication, kind: DocumentKind) -> ApplicationDocument:
    document = next((d for d in app.documents if d.kind is kind), None)
    if document is None:
        raise AppError(404, "NOT_FOUND", "This document hasn't been uploaded.")
    return document


async def delete_document(
    db: AsyncSession, user: User, app: BusinessApplication, kind: DocumentKind, ip: str | None
) -> None:
    document = _document(app, kind)
    key = document.storage_key
    app.documents.remove(document)
    storage = get_storage()

    async def remove_file() -> None:
        await storage.delete(key)

    after_commit(db, remove_file)
    audit_service.record(
        db,
        "application.document_deleted",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        details={"application_id": str(app.id), "kind": kind.value},
    )


async def read_document(app: BusinessApplication, kind: DocumentKind) -> StoredFile:
    document = _document(app, kind)
    try:
        data = await get_storage().get(document.storage_key)
    except (StorageNotFound, StorageError):
        raise AppError(404, "NOT_FOUND", "This document is no longer available.") from None
    return StoredFile(data, document.content_type, document.original_filename)


# ---- submission ------------------------------------------------------------------


async def submit(
    db: AsyncSession, user: User, app: BusinessApplication, ip: str | None
) -> BusinessApplication:
    await require_complete(db, app)
    if not has_paid(app):
        raise AppError(
            409, "PAYMENT_REQUIRED", "Complete the registration payment before submitting."
        )
    if app.status is ApplicationStatus.CHANGES_REQUESTED:
        return await _resubmit(db, user, app, ip)
    now = now_utc()
    sequence = await db.scalar(select(application_reference_seq.next_value()))
    app.reference = f"TRX-{now.year}-{int(sequence or 0):06d}"
    app.status = ApplicationStatus.SUBMITTED
    app.submitted_at = now
    if not user.company_name and app.company_name:
        user.company_name = app.company_name
    if not user.phone and app.contact_phone:
        user.phone = app.contact_phone
    audit_service.record(
        db,
        "application.submitted",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        details={"application_id": str(app.id), "reference": app.reference},
    )
    email_service.queue(
        db,
        user.email,
        f"We received your Tradexa application ({app.reference})",
        "application_received.html",
        name=user.first_name,
        reference=app.reference,
    )
    await notification_service.notify_admins(
        db,
        "application_submitted",
        f"New application {app.reference}",
        f"{app.company_name or user.full_name} ({app.account_type.value.replace('_', ' ').title()})"
        " submitted a business application for review.",
        link={"page": "AdminVerification", "id": str(app.id)},
        entity_type="application",
        entity_id=app.id,
        event_key="submitted",
    )
    return app


async def _resubmit(
    db: AsyncSession, user: User, app: BusinessApplication, ip: str | None
) -> BusinessApplication:
    """Back into the queue with the same reference; the original payment still counts.

    Every document the administrator asked for must have been uploaded again since then.
    """
    request = await latest_review(db, app)
    if request is not None and request.decision is ReviewDecision.CHANGES_REQUESTED:
        role = Role(app.account_type)
        stale = {
            f"documents.{kind.value}": f"Upload a new {document_label(kind, role)}."
            for kind in (DocumentKind(k) for k in request.requested_documents or [])
            if not any(d.kind is kind and d.uploaded_at > request.created_at for d in app.documents)
        }
        if stale:
            raise AppError(
                409,
                "APPLICATION_INCOMPLETE",
                "Upload the documents our team asked for before submitting again.",
                stale,
            )
    now = now_utc()
    app.status = ApplicationStatus.SUBMITTED
    app.resubmitted_at = now
    review = ApplicationReview(
        application_id=app.id, decision=ReviewDecision.RESUBMITTED, reviewer_id=None
    )
    db.add(review)
    await db.flush()
    audit_service.record(
        db,
        "application.resubmitted",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="application",
        entity_id=app.id,
        details={"application_id": str(app.id), "reference": app.reference},
    )
    email_service.queue(
        db,
        user.email,
        f"We received your updated Tradexa application ({app.reference})",
        "application_received.html",
        name=user.first_name,
        reference=app.reference,
    )
    await notification_service.notify_admins(
        db,
        "application_resubmitted",
        f"Application {app.reference} resubmitted",
        f"{app.company_name or user.full_name} sent the additional information you asked for.",
        link={"page": "AdminVerification", "id": str(app.id)},
        entity_type="application",
        entity_id=app.id,
        event_key=f"resubmitted:{review.id}",
    )
    return app


# ---- payment ---------------------------------------------------------------------

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


async def pay(
    db: AsyncSession,
    user: User,
    data: PayIn,
    idempotency_key: str | None,
    ip: str | None,
) -> Payment:
    settings = get_settings()
    if idempotency_key is not None and not _IDEMPOTENCY_KEY.match(idempotency_key):
        message = "The Idempotency-Key header must be 1-64 letters, digits or - _ . :"
        raise AppError(400, "BAD_REQUEST", message)
    if data.simulate_failure and settings.PAYMENT_PROVIDER != "mock":
        raise AppError(400, "BAD_REQUEST", "simulate_failure is only available in test mode.")

    # Lock first, so a repeated key arriving concurrently sees the first request's payment.
    app = await get_or_create(db, user, ip, for_update=True)
    if idempotency_key is not None:
        repeated = next((p for p in app.payments if p.idempotency_key == idempotency_key), None)
        if repeated is not None:
            return repeated
    if app.status not in EDITABLE_APPLICATION_STATUSES:
        raise AppError(409, "APPLICATION_LOCKED", LOCKED_MESSAGE)
    if has_paid(app):
        raise AppError(409, "ALREADY_PAID", "The registration fee has already been paid.")
    await require_complete(db, app)

    provider = get_provider(settings, simulate_failure=data.simulate_failure)
    fee = await settings_service.get(db, "registration_fee_minor")
    payment = Payment(
        purpose=PaymentPurpose.REGISTRATION,
        application_id=app.id,
        payer_id=user.id,
        is_test=provider.name == "mock",
        method=DISPLAY_TO_PAYMENT_METHOD[data.method],
        status=PaymentStatus.PENDING,
        amount_minor=fee,  # from platform settings at charge time, never from the client
        currency=settings.REGISTRATION_FEE_CURRENCY,
        provider=provider.name,
        idempotency_key=idempotency_key,
    )
    app.payments.append(payment)
    await db.flush()

    result = await provider.charge(payment, app)
    payment.status = result.status
    payment.provider_ref = result.provider_ref
    payment.failure_reason = result.failure_reason
    if result.status is PaymentStatus.SUCCEEDED:
        payment.paid_at = now_utc()
    audit_service.record(
        db,
        "application.payment_succeeded"
        if result.status is PaymentStatus.SUCCEEDED
        else "application.payment_failed"
        if result.status is PaymentStatus.FAILED
        else "application.payment_started",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        details={
            "application_id": str(app.id),
            "payment_id": str(payment.id),
            "method": payment.method.value,
            "amount_minor": payment.amount_minor,
            "currency": payment.currency,
            "provider": payment.provider,
            "is_test": payment.is_test,
        },
        entity_type="payment",
        entity_id=payment.id,
    )
    await db.flush()
    if result.status is PaymentStatus.FAILED:
        failures = sum(1 for p in app.payments if p.status is PaymentStatus.FAILED)
        if failures == 3:
            await notification_service.notify_admins(
                db,
                "payment_failed_repeatedly",
                "Registration payment failed 3 times",
                f"{app.company_name or user.full_name} could not pay the registration fee.",
                link={"page": "AdminUsers", "id": str(user.id)},
                entity_type="application",
                entity_id=app.id,
                event_key="payment_failed:3",
            )
    return payment
