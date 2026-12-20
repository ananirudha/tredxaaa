"""Business-level registration documents after approval: validity, annual renewal and
administrator-requested re-verification.

- Business Verification (application_service) handles the initial registration; its
  documents stay exactly as they were approved.
- A renewal is a new submission (renewed document file, issue and expiry dates, fee) for one
  document kind; an administrator approves or rejects it. Uploading never renews anything by
  itself. On approval the application's current licence dates follow the renewed document;
  the previous expiry stays on the submission.
- A re-verification asks for ONE document kind, chosen by the administrator with a reason.
  The business stays verified while it is reviewed; nothing is decided automatically.
- Order documents are never involved: those live in the Document Centers.
"""

import re
import uuid
from datetime import date

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.db import after_commit
from app.models import (
    OPEN_SUBMISSION_STATUSES,
    ApplicationStatus,
    BusinessApplication,
    BusinessDocumentSubmission,
    DocumentKind,
    Payment,
    PaymentPurpose,
    PaymentStatus,
    SubmissionPurpose,
    SubmissionStatus,
    User,
)
from app.models.enums import SELF_REGISTER_ROLES
from app.schemas.application import DISPLAY_TO_PAYMENT_METHOD, PaymentOut
from app.schemas.common import BUSINESS_DOCUMENT_LABELS, role_display
from app.schemas.exporter import (
    AdminSubmissionOut,
    AdminSubmissionPage,
    BusinessDocumentOut,
    RenewalIn,
    RenewalOverviewOut,
    RenewalPayIn,
    ReverificationIn,
    SubmissionFileOut,
    SubmissionOut,
    SubmissionPatchIn,
)
from app.services import activity_service, audit_service, notification_service, settings_service
from app.services.payments import get_provider
from app.services.storage import get_storage
from app.services.uploads import read_file, store_upload

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
RENEWABLE = (DocumentKind.LICENCE, DocumentKind.TRADE_LICENCE)
STATUS_LABELS = {
    SubmissionStatus.REQUESTED: "Requested by Tradexa",
    SubmissionStatus.DRAFT: "Draft",
    SubmissionStatus.SUBMITTED: "Renewal submitted",
    SubmissionStatus.UNDER_REVIEW: "Under review",
    SubmissionStatus.APPROVED: "Approved",
    SubmissionStatus.REJECTED: "Rejected",
}
PURPOSE_LABELS = {
    SubmissionPurpose.RENEWAL: "Annual renewal",
    SubmissionPurpose.REVERIFICATION: "Re-verification",
}
VALIDITY_LABELS = {
    "ACTIVE": "Active",
    "EXPIRING_SOON": "Expiring soon",
    "EXPIRED": "Expired",
    "RENEWED": "Renewed",
    "RENEWAL_SUBMITTED": "Renewal submitted",
    "UNDER_REVIEW": "Under review",
    "REJECTED": "Renewal rejected",
    "NOT_RECORDED": "Expiry date not recorded",
    "NO_EXPIRY": "Does not expire",
}


def _not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "Submission not found.")


def _label(kind: DocumentKind, user: User | None = None) -> str:
    return BUSINESS_DOCUMENT_LABELS[kind]


async def _application(
    db: AsyncSession, user: User, *, for_update: bool = False
) -> BusinessApplication:
    if user.role not in SELF_REGISTER_ROLES:
        raise AppError(403, "FORBIDDEN", "Renewals are for registered businesses.")
    stmt = select(BusinessApplication).where(BusinessApplication.user_id == user.id)
    if for_update:
        stmt = stmt.with_for_update()
    application = await db.scalar(stmt)
    if application is None:
        raise AppError(409, "NOT_REGISTERED", "Complete your business registration first.")
    return application


async def _fee(db: AsyncSession) -> tuple[int, str]:
    return int(
        await settings_service.get(db, "renewal_fee_minor")
    ), get_settings().REGISTRATION_FEE_CURRENCY


async def _payments(db: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Payment]]:
    out: dict[uuid.UUID, list[Payment]] = {}
    if ids:
        for p in await db.scalars(
            select(Payment).where(Payment.submission_id.in_(ids)).order_by(Payment.created_at)
        ):
            out.setdefault(p.submission_id, []).append(p)  # type: ignore[arg-type]
    return out


def _paid(payments: list[Payment]) -> bool:
    return any(p.status is PaymentStatus.SUCCEEDED for p in payments)


def _submission_out(
    s: BusinessDocumentSubmission, payments: list[Payment], fee: int, currency: str
) -> SubmissionOut:
    editable = s.status in (SubmissionStatus.DRAFT, SubmissionStatus.REQUESTED)
    needs_fee = s.purpose is SubmissionPurpose.RENEWAL and fee > 0
    paid = _paid(payments)
    complete = s.storage_key is not None and (
        s.purpose is SubmissionPurpose.REVERIFICATION or (s.issue_date and s.expiry_date)
    )
    return SubmissionOut(
        id=s.id,
        purpose=s.purpose.value,
        purpose_label=PURPOSE_LABELS[s.purpose],
        document_kind=s.document_kind.value,
        label=_label(s.document_kind),
        status=s.status.value,
        status_label="Renewed"
        if s.status is SubmissionStatus.APPROVED and s.purpose is SubmissionPurpose.RENEWAL
        else STATUS_LABELS[s.status],
        reason=s.reason,
        document_number=s.document_number,
        issue_date=s.issue_date,
        expiry_date=s.expiry_date,
        previous_expiry_date=s.previous_expiry_date,
        file=SubmissionFileOut(
            filename=s.original_filename or "document",
            size=s.size_bytes or 0,
            content_type=s.content_type or "application/octet-stream",
            uploaded_at=s.uploaded_at or s.updated_at,
        )
        if s.storage_key
        else None,
        fee=fee if s.purpose is SubmissionPurpose.RENEWAL else 0,
        currency=currency,
        paid=paid,
        payments=[PaymentOut.from_payment(p) for p in payments],
        submitted_at=s.submitted_at,
        reviewed_at=s.reviewed_at,
        review_note=s.review_note,
        created_at=s.created_at,
        can_edit=editable,
        can_pay=editable and needs_fee and not paid,
        can_submit=editable and bool(complete) and (paid or not needs_fee),
    )


async def submissions_out(
    db: AsyncSession, rows: list[BusinessDocumentSubmission]
) -> list[SubmissionOut]:
    fee, currency = await _fee(db)
    payments = await _payments(db, [r.id for r in rows])
    return [_submission_out(r, payments.get(r.id, []), fee, currency) for r in rows]


def _validity(
    kind: DocumentKind,
    number: str | None,
    issue: date | None,
    expiry: date | None,
    submissions: list[BusinessDocumentSubmission],
    warn_days: int,
) -> BusinessDocumentOut:
    mine = [
        s for s in submissions if s.document_kind is kind and s.purpose is SubmissionPurpose.RENEWAL
    ]
    open_one = next((s for s in mine if s.status in OPEN_SUBMISSION_STATUSES), None)
    approved = next((s for s in mine if s.status is SubmissionStatus.APPROVED), None)
    last = mine[0] if mine else None
    days = (expiry - now_utc().date()).days if expiry else None
    if kind not in RENEWABLE:
        status = "NO_EXPIRY"
    elif open_one is not None and open_one.status in (
        SubmissionStatus.SUBMITTED,
        SubmissionStatus.UNDER_REVIEW,
    ):
        status = (
            "RENEWAL_SUBMITTED" if open_one.status is SubmissionStatus.SUBMITTED else "UNDER_REVIEW"
        )
    elif days is None:
        status = "NOT_RECORDED"
    elif days < 0:
        status = "EXPIRED"
    elif days <= warn_days:
        status = "EXPIRING_SOON"
    elif last is not None and last.status is SubmissionStatus.REJECTED and open_one is None:
        status = (
            "REJECTED" if approved is None or last.created_at > approved.created_at else "RENEWED"
        )
    elif approved is not None:
        status = "RENEWED"
    else:
        status = "ACTIVE"
    label = VALIDITY_LABELS[status]
    if days is not None and status in ("ACTIVE", "RENEWED", "EXPIRING_SOON"):
        label = f"{label} · {days} day{'s' if days != 1 else ''} remaining"
    elif status == "EXPIRED" and days is not None:
        label = f"Expired {-days} day{'s' if days != -1 else ''} ago"
    return BusinessDocumentOut(
        kind=kind.value,
        label=_label(kind),
        document_number=number,
        issue_date=issue,
        expiry_date=expiry,
        days_remaining=days,
        status=status,
        status_label=label,
        renewable=kind in RENEWABLE and open_one is None,
        open_submission_id=open_one.id if open_one else None,
    )


async def _documents(
    db: AsyncSession,
    application: BusinessApplication,
    submissions: list[BusinessDocumentSubmission],
) -> list[BusinessDocumentOut]:
    days = await settings_service.get(db, "renewal_reminder_days")
    warn = max(days) if days else 30
    trade = next(
        (
            s
            for s in submissions
            if s.document_kind is DocumentKind.TRADE_LICENCE
            and s.purpose is SubmissionPurpose.RENEWAL
            and s.status is SubmissionStatus.APPROVED
        ),
        None,
    )
    return [
        _validity(
            DocumentKind.LICENCE,
            application.licence_number,
            application.licence_issue_date,
            application.licence_expiry_date,
            submissions,
            warn,
        ),
        _validity(
            DocumentKind.TRADE_LICENCE,
            (trade.document_number if trade else None) or application.trade_licence_number,
            trade.issue_date if trade else None,
            trade.expiry_date if trade else None,
            submissions,
            warn,
        ),
        _validity(DocumentKind.ETIN, application.etin_number, None, None, submissions, warn),
        _validity(DocumentKind.BIN, application.bin_vat_number, None, None, submissions, warn),
    ]


async def _own_submissions(db: AsyncSession, user: User) -> list[BusinessDocumentSubmission]:
    return list(
        await db.scalars(
            select(BusinessDocumentSubmission)
            .where(BusinessDocumentSubmission.user_id == user.id)
            .order_by(BusinessDocumentSubmission.created_at.desc())
        )
    )


async def overview(db: AsyncSession, user: User) -> RenewalOverviewOut:
    application = await _application(db, user)
    submissions = await _own_submissions(db, user)
    fee, currency = await _fee(db)
    return RenewalOverviewOut(
        business_verified=application.status is ApplicationStatus.APPROVED,
        company=application.company_name,
        documents=await _documents(db, application, submissions),
        submissions=await submissions_out(db, submissions),
        fee=fee,
        currency=currency,
        reminder_days=list(await settings_service.get(db, "renewal_reminder_days")),
    )


async def expiring_documents(db: AsyncSession, user: User) -> list[BusinessDocumentOut]:
    application = await db.scalar(
        select(BusinessApplication).where(BusinessApplication.user_id == user.id)
    )
    if application is None or application.status is not ApplicationStatus.APPROVED:
        return []
    documents = await _documents(db, application, await _own_submissions(db, user))
    return [d for d in documents if d.status in ("EXPIRING_SOON", "EXPIRED")]


async def create(
    db: AsyncSession, user: User, data: RenewalIn, ip: str | None
) -> BusinessDocumentSubmission:
    application = await _application(db, user, for_update=True)
    if application.status is not ApplicationStatus.APPROVED:
        raise AppError(
            409, "NOT_VERIFIED", "Renewals are available once your business is verified."
        )
    kind = DocumentKind(data.document_kind)
    existing = await db.scalar(
        select(BusinessDocumentSubmission.id).where(
            BusinessDocumentSubmission.user_id == user.id,
            BusinessDocumentSubmission.purpose == SubmissionPurpose.RENEWAL,
            BusinessDocumentSubmission.document_kind == kind,
            BusinessDocumentSubmission.status.in_(OPEN_SUBMISSION_STATUSES),
        )
    )
    if existing is not None:
        raise AppError(409, "RENEWAL_OPEN", "A renewal of this document is already in progress.")
    documents = {
        d.kind: d for d in await _documents(db, application, await _own_submissions(db, user))
    }
    submission = BusinessDocumentSubmission(
        user_id=user.id,
        application_id=application.id,
        purpose=SubmissionPurpose.RENEWAL,
        document_kind=kind,
        status=SubmissionStatus.DRAFT,
        document_number=data.document_number or None,
        issue_date=data.issue_date,
        expiry_date=data.expiry_date,
        previous_expiry_date=documents[kind.value].expiry_date,
    )
    db.add(submission)
    await db.flush()
    audit_service.record(
        db,
        "renewal.created",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
        details={"kind": kind.value},
    )
    return submission


async def own(
    db: AsyncSession, user: User, submission_id: uuid.UUID, *, for_update: bool = False
) -> BusinessDocumentSubmission:
    stmt = select(BusinessDocumentSubmission).where(
        BusinessDocumentSubmission.id == submission_id,
        BusinessDocumentSubmission.user_id == user.id,
    )
    if for_update:
        stmt = stmt.with_for_update()
    submission = await db.scalar(stmt)
    if submission is None:
        raise _not_found()
    return submission


def _editable(submission: BusinessDocumentSubmission) -> None:
    if submission.status not in (SubmissionStatus.DRAFT, SubmissionStatus.REQUESTED):
        raise AppError(409, "SUBMISSION_LOCKED", "This submission is with Tradexa for review.")


async def patch(
    db: AsyncSession, user: User, submission_id: uuid.UUID, data: SubmissionPatchIn
) -> BusinessDocumentSubmission:
    submission = await own(db, user, submission_id, for_update=True)
    _editable(submission)
    fields = data.model_fields_set
    if "document_number" in fields:
        submission.document_number = data.document_number or None
    if "issue_date" in fields:
        submission.issue_date = data.issue_date
    if "expiry_date" in fields:
        submission.expiry_date = data.expiry_date
    if (
        submission.issue_date
        and submission.expiry_date
        and submission.expiry_date <= submission.issue_date
    ):
        message = "The expiry date must be after the issue date."
        raise AppError(422, "VALIDATION_ERROR", message, {"expiry_date": message})
    return submission


async def upload(
    db: AsyncSession, user: User, submission_id: uuid.UUID, file: UploadFile, ip: str | None
) -> BusinessDocumentSubmission:
    submission = await own(db, user, submission_id, for_update=True)
    _editable(submission)
    stored = await store_upload(
        db,
        file,
        key_prefix=f"renewals/{user.id}/{submission.document_kind.value.lower()}",
        max_bytes=get_settings().MAX_DOCUMENT_BYTES,
    )
    old = submission.storage_key
    if old:

        async def remove_old() -> None:
            await get_storage().delete(old)

        after_commit(db, remove_old)
    submission.storage_key = stored.key
    submission.original_filename = stored.filename
    submission.content_type = stored.content_type
    submission.size_bytes = stored.size
    submission.sha256 = stored.sha256
    submission.uploaded_at = now_utc()
    audit_service.record(
        db,
        "renewal.document_uploaded",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
        details={
            "kind": submission.document_kind.value,
            "size": stored.size,
            "sha256": stored.sha256,
        },
    )
    return submission


async def pay(
    db: AsyncSession,
    user: User,
    submission_id: uuid.UUID,
    data: RenewalPayIn,
    idempotency_key: str | None,
    ip: str | None,
) -> Payment:
    settings = get_settings()
    if idempotency_key is not None and not _IDEMPOTENCY_KEY.match(idempotency_key):
        raise AppError(
            400, "BAD_REQUEST", "The Idempotency-Key header must be 1-64 letters, digits or - _ . :"
        )
    if data.simulate_failure and settings.PAYMENT_PROVIDER != "mock":
        raise AppError(400, "BAD_REQUEST", "simulate_failure is only available in test mode.")
    submission = await own(db, user, submission_id, for_update=True)
    payments = (await _payments(db, [submission.id])).get(submission.id, [])
    if idempotency_key is not None:
        repeated = next((p for p in payments if p.idempotency_key == idempotency_key), None)
        if repeated is not None:
            return repeated
    if submission.purpose is not SubmissionPurpose.RENEWAL:
        raise AppError(409, "NO_FEE", "Re-verification has no fee.")
    _editable(submission)
    if _paid(payments):
        raise AppError(409, "ALREADY_PAID", "The renewal fee has already been paid.")
    fee, currency = await _fee(db)
    if fee <= 0:
        raise AppError(409, "NO_FEE", "There is no renewal fee to pay right now.")
    provider = get_provider(settings, simulate_failure=data.simulate_failure)
    payment = Payment(
        purpose=PaymentPurpose.RENEWAL,
        submission_id=submission.id,
        payer_id=user.id,
        is_test=provider.name == "mock",
        method=DISPLAY_TO_PAYMENT_METHOD[data.method],
        status=PaymentStatus.PENDING,
        amount_minor=fee,
        currency=currency,
        provider=provider.name,
        idempotency_key=idempotency_key,
    )
    db.add(payment)
    await db.flush()
    result = await provider.charge(payment, submission)
    payment.status = result.status
    payment.provider_ref = result.provider_ref
    payment.failure_reason = result.failure_reason
    if result.status is PaymentStatus.SUCCEEDED:
        payment.paid_at = now_utc()
    audit_service.record(
        db,
        "renewal.payment_succeeded"
        if result.status is PaymentStatus.SUCCEEDED
        else "renewal.payment_failed"
        if result.status is PaymentStatus.FAILED
        else "renewal.payment_started",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="payment",
        entity_id=payment.id,
        details={
            "submission_id": str(submission.id),
            "method": payment.method.value,
            "amount_minor": payment.amount_minor,
            "currency": payment.currency,
            "provider": payment.provider,
            "is_test": payment.is_test,
        },
    )
    return payment


async def submit(
    db: AsyncSession, user: User, submission_id: uuid.UUID, ip: str | None
) -> BusinessDocumentSubmission:
    submission = await own(db, user, submission_id, for_update=True)
    _editable(submission)
    out = (await submissions_out(db, [submission]))[0]
    if submission.storage_key is None:
        raise AppError(409, "DOCUMENT_MISSING", f"Upload the {out.label} first.")
    if submission.purpose is SubmissionPurpose.RENEWAL:
        if not (submission.issue_date and submission.expiry_date):
            raise AppError(
                409, "DATES_MISSING", "Enter the issue and expiry dates of the renewed document."
            )
        if out.fee > 0 and not out.paid:
            raise AppError(409, "PAYMENT_REQUIRED", "Pay the renewal fee before submitting.")
    submission.status = SubmissionStatus.SUBMITTED
    submission.submitted_at = now_utc()
    audit_service.record(
        db,
        "renewal.submitted",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
        details={"kind": submission.document_kind.value, "purpose": submission.purpose.value},
    )
    company = await db.scalar(
        select(BusinessApplication.company_name).where(
            BusinessApplication.id == submission.application_id
        )
    )
    await notification_service.notify_admins(
        db,
        "renewal_submitted",
        f"{PURPOSE_LABELS[submission.purpose]} submitted",
        f"{company or 'A business'} submitted its {out.label}.",
        link={"page": "AdminVerification", "action": f"submission:{submission.id}"},
        entity_type="business_document_submission",
        entity_id=submission.id,
        event_key="submitted",
    )
    activity_service.record(
        db,
        [user.id],
        "renewal_submitted",
        f"{PURPOSE_LABELS[submission.purpose]} submitted",
        f"{out.label} sent to Tradexa for review.",
        status="Submitted",
        link={"page": "Renewal"},
        entity_type="business_document_submission",
        entity_id=submission.id,
    )
    return submission


async def read(
    db: AsyncSession, user: User, submission_id: uuid.UUID
) -> tuple[bytes, BusinessDocumentSubmission]:
    submission = await own(db, user, submission_id)
    if submission.storage_key is None:
        raise _not_found()
    return await read_file(submission.storage_key), submission


# ---- administrators -------------------------------------------------------------------------


async def admin_queue(
    db: AsyncSession, status: str | None, purpose: str | None, page: int, size: int
) -> AdminSubmissionPage:
    stmt = select(BusinessDocumentSubmission)
    if status and status.upper() in SubmissionStatus.__members__:
        stmt = stmt.where(BusinessDocumentSubmission.status == SubmissionStatus(status.upper()))
    if purpose and purpose.upper() in SubmissionPurpose.__members__:
        stmt = stmt.where(BusinessDocumentSubmission.purpose == SubmissionPurpose(purpose.upper()))
    total = int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(
        await db.scalars(
            stmt.order_by(
                BusinessDocumentSubmission.submitted_at.desc().nulls_last(),
                BusinessDocumentSubmission.created_at.desc(),
            )
            .limit(size)
            .offset((page - 1) * size)
        )
    )
    return AdminSubmissionPage(items=await admin_out(db, rows), total=total, page=page, size=size)


async def admin_out(
    db: AsyncSession, rows: list[BusinessDocumentSubmission]
) -> list[AdminSubmissionOut]:
    base = await submissions_out(db, rows)
    info = (
        {
            a.id: (a.company_name, a.account_type)
            for a in await db.scalars(
                select(BusinessApplication).where(
                    BusinessApplication.id.in_({r.application_id for r in rows})
                )
            )
        }
        if rows
        else {}
    )
    out = []
    for row, item in zip(rows, base, strict=True):
        company, account_type = info.get(row.application_id, (None, None))
        out.append(
            AdminSubmissionOut(
                **item.model_dump(),
                user_id=row.user_id,
                company=company or "Business",
                account_type=role_display(account_type) if account_type else "",
            )
        )
    return out


async def admin_get(
    db: AsyncSession, submission_id: uuid.UUID, *, for_update: bool = False
) -> BusinessDocumentSubmission:
    stmt = select(BusinessDocumentSubmission).where(BusinessDocumentSubmission.id == submission_id)
    if for_update:
        stmt = stmt.with_for_update()
    submission = await db.scalar(stmt)
    if submission is None:
        raise _not_found()
    return submission


async def admin_file(
    db: AsyncSession, admin: User, submission_id: uuid.UUID, ip: str | None
) -> tuple[bytes, BusinessDocumentSubmission]:
    submission = await admin_get(db, submission_id)
    if submission.storage_key is None:
        raise _not_found()
    audit_service.record(
        db,
        "admin.renewal_document_downloaded",
        actor_id=admin.id,
        target_user_id=submission.user_id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
    )
    return await read_file(submission.storage_key), submission


async def start_review(
    db: AsyncSession, admin: User, submission_id: uuid.UUID, ip: str | None
) -> BusinessDocumentSubmission:
    submission = await admin_get(db, submission_id, for_update=True)
    if submission.status is not SubmissionStatus.SUBMITTED:
        raise AppError(409, "NOT_SUBMITTED", "Only a submitted document can be taken into review.")
    submission.status = SubmissionStatus.UNDER_REVIEW
    audit_service.record(
        db,
        "admin.renewal_review_started",
        actor_id=admin.id,
        target_user_id=submission.user_id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
    )
    return submission


async def decide(
    db: AsyncSession,
    admin: User,
    submission_id: uuid.UUID,
    approve: bool,
    note: str,
    ip: str | None,
) -> BusinessDocumentSubmission:
    submission = await admin_get(db, submission_id, for_update=True)
    if submission.status not in (SubmissionStatus.SUBMITTED, SubmissionStatus.UNDER_REVIEW):
        raise AppError(409, "NOT_SUBMITTED", "This submission isn't waiting for a decision.")
    if not approve and not note:
        message = "Explain why the document was rejected."
        raise AppError(422, "VALIDATION_ERROR", message, {"note": message})
    submission.status = SubmissionStatus.APPROVED if approve else SubmissionStatus.REJECTED
    submission.reviewed_at = now_utc()
    submission.reviewed_by = admin.id
    submission.review_note = note or None
    label = _label(submission.document_kind)
    if approve and submission.purpose is SubmissionPurpose.RENEWAL:
        application = await db.get(
            BusinessApplication, submission.application_id, with_for_update=True
        )
        if application is not None:
            if submission.document_kind is DocumentKind.LICENCE:
                application.licence_issue_date = submission.issue_date
                application.licence_expiry_date = submission.expiry_date
                if submission.document_number:
                    application.licence_number = submission.document_number
            elif submission.document_number:
                application.trade_licence_number = submission.document_number
    audit_service.record(
        db,
        "admin.renewal_approved" if approve else "admin.renewal_rejected",
        actor_id=admin.id,
        target_user_id=submission.user_id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
        details={
            "kind": submission.document_kind.value,
            "purpose": submission.purpose.value,
            "previous_expiry": submission.previous_expiry_date,
            "new_expiry": submission.expiry_date,
        },
    )
    purpose = PURPOSE_LABELS[submission.purpose].lower()
    title = (
        f"{label} renewal approved"
        if approve and submission.purpose is SubmissionPurpose.RENEWAL
        else f"{label} {purpose} {'approved' if approve else 'rejected'}"
    )
    body = (
        f"Valid until {submission.expiry_date.isoformat()}."
        if approve and submission.expiry_date
        else note or ""
    )
    await notification_service.notify(
        db,
        [submission.user_id],
        "renewal_decision",
        title,
        body,
        link={"page": "Renewal"},
        entity_type="business_document_submission",
        entity_id=submission.id,
        event_key=submission.status.value,
    )
    activity_service.record(
        db,
        [submission.user_id],
        "renewal_decided",
        title,
        body,
        status="Approved" if approve else "Rejected",
        link={"page": "Renewal"},
        entity_type="business_document_submission",
        entity_id=submission.id,
    )
    return submission


async def request_reverification(
    db: AsyncSession, admin: User, user_id: uuid.UUID, data: ReverificationIn, ip: str | None
) -> BusinessDocumentSubmission:
    target = await db.get(User, user_id)
    if target is None or target.role not in SELF_REGISTER_ROLES:
        raise AppError(404, "NOT_FOUND", "Business not found.")
    application = await db.scalar(
        select(BusinessApplication).where(BusinessApplication.user_id == user_id)
    )
    if application is None or application.status is not ApplicationStatus.APPROVED:
        raise AppError(409, "NOT_VERIFIED", "Only a verified business can be asked to re-verify.")
    kind = DocumentKind(data.document_kind)
    existing = await db.scalar(
        select(BusinessDocumentSubmission.id).where(
            BusinessDocumentSubmission.user_id == user_id,
            BusinessDocumentSubmission.purpose == SubmissionPurpose.REVERIFICATION,
            BusinessDocumentSubmission.document_kind == kind,
            BusinessDocumentSubmission.status.in_(OPEN_SUBMISSION_STATUSES),
        )
    )
    if existing is not None:
        raise AppError(
            409, "REVERIFICATION_OPEN", "A re-verification of this document is already open."
        )
    submission = BusinessDocumentSubmission(
        user_id=user_id,
        application_id=application.id,
        purpose=SubmissionPurpose.REVERIFICATION,
        document_kind=kind,
        status=SubmissionStatus.REQUESTED,
        reason=data.reason,
        requested_by=admin.id,
    )
    db.add(submission)
    await db.flush()
    audit_service.record(
        db,
        "admin.reverification_requested",
        actor_id=admin.id,
        target_user_id=user_id,
        ip=ip,
        entity_type="business_document_submission",
        entity_id=submission.id,
        details={"kind": kind.value},
    )
    await notification_service.notify(
        db,
        [user_id],
        "reverification_requested",
        f"Please re-verify your {_label(kind)}",
        data.reason,
        link={"page": "Renewal"},
        entity_type="business_document_submission",
        entity_id=submission.id,
        event_key="requested",
    )
    return submission


# ---- reminders (periodic) ---------------------------------------------------------------------


async def send_reminders(db: AsyncSession) -> int:
    """Remind businesses before a renewable document expires, once per configured interval
    (deduplicated by the notification's unique key), and once when it has expired."""
    intervals = sorted(int(d) for d in await settings_service.get(db, "renewal_reminder_days"))
    today = now_utc().date()
    sent = 0
    applications = list(
        await db.scalars(
            select(BusinessApplication).where(
                BusinessApplication.status == ApplicationStatus.APPROVED
            )
        )
    )
    if not applications:
        return 0
    submissions: dict[uuid.UUID, list[BusinessDocumentSubmission]] = {}
    for s in await db.scalars(
        select(BusinessDocumentSubmission)
        .where(BusinessDocumentSubmission.purpose == SubmissionPurpose.RENEWAL)
        .order_by(BusinessDocumentSubmission.created_at.desc())
    ):
        submissions.setdefault(s.user_id, []).append(s)
    for application in applications:
        mine = submissions.get(application.user_id, [])
        trade = next(
            (
                s
                for s in mine
                if s.document_kind is DocumentKind.TRADE_LICENCE
                and s.status is SubmissionStatus.APPROVED
            ),
            None,
        )
        for kind, expiry in (
            (DocumentKind.LICENCE, application.licence_expiry_date),
            (DocumentKind.TRADE_LICENCE, trade.expiry_date if trade else None),
        ):
            if expiry is None:
                continue
            if any(s.document_kind is kind and s.status in OPEN_SUBMISSION_STATUSES for s in mine):
                continue  # a renewal is already under way
            days = (expiry - today).days
            label = _label(kind)
            if days < 0:
                key, title = f"{kind.value}:{expiry}:expired", f"Your {label} has expired"
                body = f"It expired on {expiry.isoformat()}. Submit the renewed document."
            else:
                due = next((d for d in intervals if days <= d), None)
                if due is None:
                    continue
                key = f"{kind.value}:{expiry}:{due}"
                title = f"Your {label} expires in {days} day{'s' if days != 1 else ''}"
                body = f"It expires on {expiry.isoformat()}. Renew it from Annual Renewal."
            sent += await notification_service.notify(
                db,
                [application.user_id],
                "renewal_reminder",
                title,
                body,
                link={"page": "Renewal"},
                entity_type="business_application",
                entity_id=application.id,
                event_key=key,
            )
    return sent
