"""Business verification for administrators: queue, detail, decisions and documents.

Every decision locks the user and application rows, so two administrators acting at once
get one success and one 409 APPLICATION_ALREADY_DECIDED. Each decision appends an
ApplicationReview row, writes an audit row, emails the applicant and notifies them in-app.
"""

import uuid
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    ApplicationDocument,
    ApplicationReview,
    ApplicationStatus,
    BusinessApplication,
    DocumentKind,
    Payment,
    PaymentStatus,
    ReviewDecision,
    User,
    VerificationStatus,
)
from app.models.enums import STAFF_ROLES
from app.schemas.admin import (
    ApplicantOut,
    ApplicationDetailOut,
    HistoryOut,
    QueuePage,
    QueueQuery,
    QueueRow,
    RequestChangesIn,
)
from app.schemas.application import AdminApplicationOut, PaymentOut
from app.schemas.common import role_display, role_from_display
from app.services import application_service, audit_service, email_service, notification_service
from app.services.application_service import StoredFile
from app.services.document_extraction import get_extractor

DOCUMENT_NAMES = {
    DocumentKind.LICENCE: "Licence",
    DocumentKind.TRADE_LICENCE: "Trade licence",
    DocumentKind.ETIN: "e-TIN certificate",
    DocumentKind.BIN: "BIN / VAT certificate",
}
DECIDED_MESSAGE = "Another administrator has already decided this application. Refresh to see it."


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _start(day: date) -> datetime:
    return datetime.combine(day, time.min).astimezone()


async def _target(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    if user.role in STAFF_ROLES:
        raise AppError(409, "INVALID_STATUS", "Staff accounts are not reviewed.")
    return user


async def _locked(db: AsyncSession, user_id: uuid.UUID) -> tuple[User, BusinessApplication | None]:
    user = await _target(db, user_id)
    application = await application_service.get_application(db, user.id, for_update=True)
    return user, application


def _history(
    db: AsyncSession,
    application: BusinessApplication,
    decision: ReviewDecision,
    admin: User | None,
    note: str | None = None,
    documents: list[str] | None = None,
    steps: list[int] | None = None,
) -> None:
    db.add(
        ApplicationReview(
            application_id=application.id,
            decision=decision,
            note=note,
            requested_documents=documents,
            requested_steps=steps,
            reviewer_id=admin.id if admin else None,
        )
    )


async def approve(db: AsyncSession, admin: User, user_id: uuid.UUID, ip: str | None) -> User:
    user, application = await _locked(db, user_id)
    if application is not None and application.status in (
        ApplicationStatus.APPROVED,
        ApplicationStatus.REJECTED,
    ):
        raise AppError(409, "APPLICATION_ALREADY_DECIDED", DECIDED_MESSAGE)
    if application is None or application.status is not ApplicationStatus.SUBMITTED:
        raise AppError(
            409,
            "APPLICATION_NOT_SUBMITTED",
            "This applicant hasn't submitted their application yet.",
        )
    if user.verification_status is not VerificationStatus.PENDING_VERIFICATION:
        raise AppError(409, "APPLICATION_ALREADY_DECIDED", DECIDED_MESSAGE)
    user.verification_status = VerificationStatus.APPROVED
    application.status = ApplicationStatus.APPROVED
    application.reviewed_at = now_utc()
    application.reviewed_by = admin.id
    application.review_note = None
    _history(db, application, ReviewDecision.APPROVED, admin)
    audit_service.record(
        db,
        "admin.user_approved",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="application",
        entity_id=application.id,
        details={
            "from": "PENDING_VERIFICATION",
            "to": "APPROVED",
            "reference": application.reference,
        },
    )
    email_service.queue(
        db,
        user.email,
        "Your Tradexa Business Account Has Been Verified!",
        "approved.html",
        name=user.first_name,
    )
    await notification_service.notify(
        db,
        [user.id],
        "application_decision",
        "Your business account is verified",
        "You can now use every Tradexa feature for your account type.",
        link={"page": "Dashboard"},
        entity_type="application",
        entity_id=application.id,
        event_key=f"approved:{application.reviewed_at.isoformat()}",
    )
    return user


async def reject(
    db: AsyncSession, admin: User, user_id: uuid.UUID, reason: str, ip: str | None
) -> User:
    user, application = await _locked(db, user_id)
    previous = VerificationStatus(user.verification_status)
    if previous is VerificationStatus.REJECTED or (
        application is not None and application.status is ApplicationStatus.REJECTED
    ):
        raise AppError(409, "APPLICATION_ALREADY_DECIDED", DECIDED_MESSAGE)
    if previous not in (VerificationStatus.PENDING_VERIFICATION, VerificationStatus.APPROVED):
        raise AppError(
            409, "INVALID_STATUS", "Only pending or approved applications can be rejected."
        )
    user.verification_status = VerificationStatus.REJECTED
    if application is not None:
        application.status = ApplicationStatus.REJECTED
        application.review_note = reason
        application.reviewed_at = now_utc()
        application.reviewed_by = admin.id
        _history(db, application, ReviewDecision.REJECTED, admin, note=reason)
    from app.services.auth_service import revoke_all_sessions

    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db,
        "admin.user_rejected",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="application" if application else "user",
        entity_id=application.id if application else user.id,
        details={"from": previous.value, "to": "REJECTED", "reason": reason},
    )
    email_service.queue(
        db,
        user.email,
        "Update on your Tradexa business application",
        "rejected.html",
        name=user.first_name,
        reason=reason,
    )
    if application is not None:
        await notification_service.notify(
            db,
            [user.id],
            "application_decision",
            "Your business application was not approved",
            reason,
            entity_type="application",
            entity_id=application.id,
            event_key=f"rejected:{now_utc().isoformat()}",
        )
    return user


async def _application_by_id(
    db: AsyncSession, application_id: uuid.UUID, *, for_update: bool = False
) -> BusinessApplication:
    stmt = select(BusinessApplication).where(BusinessApplication.id == application_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    application = await db.scalar(stmt)
    if application is None:
        raise AppError(404, "NOT_FOUND", "Application not found.")
    return application


async def request_changes(
    db: AsyncSession,
    admin: User,
    application_id: uuid.UUID,
    data: RequestChangesIn,
    ip: str | None,
) -> BusinessApplication:
    """Send a submitted (or rejected) application back to the applicant for changes.

    Reopening a rejected application puts the account back to PENDING_VERIFICATION so the
    applicant can log in again and fix it."""
    found = await _application_by_id(db, application_id)
    user, application = await _locked(db, found.user_id)
    if application is None:  # pragma: no cover - guarded above
        raise RuntimeError("application is missing")
    if application.status is ApplicationStatus.CHANGES_REQUESTED:
        raise AppError(409, "APPLICATION_ALREADY_DECIDED", DECIDED_MESSAGE)
    if application.status not in (ApplicationStatus.SUBMITTED, ApplicationStatus.REJECTED):
        raise AppError(
            409,
            "INVALID_STATUS",
            "Changes can be requested only for submitted or rejected applications.",
        )
    previous = application.status
    documents = [d.value for d in data.documents]
    steps = sorted(set(data.steps) | ({5} if documents else set()))
    application.status = ApplicationStatus.CHANGES_REQUESTED
    application.review_note = data.message
    application.reviewed_at = now_utc()
    application.reviewed_by = admin.id
    user.verification_status = VerificationStatus.PENDING_VERIFICATION
    _history(
        db,
        application,
        ReviewDecision.CHANGES_REQUESTED,
        admin,
        note=data.message,
        documents=documents,
        steps=steps,
    )
    audit_service.record(
        db,
        "admin.changes_requested",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="application",
        entity_id=application.id,
        details={
            "from": previous.value,
            "to": "CHANGES_REQUESTED",
            "message": data.message,
            "documents": documents,
            "steps": steps,
        },
    )
    email_service.queue(
        db,
        user.email,
        "Action needed on your Tradexa business application",
        "changes_requested.html",
        name=user.first_name,
        reference=application.reference,
        message=data.message,
        documents=[DOCUMENT_NAMES[d] for d in data.documents],
    )
    await notification_service.notify(
        db,
        [user.id],
        "application_changes_requested",
        "Changes requested on your application",
        data.message,
        link={"page": "Registration"},
        entity_type="application",
        entity_id=application.id,
        event_key=f"changes:{application.reviewed_at.isoformat()}",
    )
    return application


# ---- reads ----------------------------------------------------------------------------------


async def application_summary(
    db: AsyncSession, user_id: uuid.UUID
) -> tuple[ApplicationStatus | None, str | None]:
    application = await application_service.get_application(db, user_id)
    if application is None:
        return None, None
    return ApplicationStatus(application.status), application.reference


async def _application_of(db: AsyncSession, user_id: uuid.UUID) -> BusinessApplication:
    application = await application_service.get_application(db, user_id)
    if application is None:
        raise AppError(404, "NOT_FOUND", "This user hasn't started an application.")
    return application


async def admin_out(db: AsyncSession, application: BusinessApplication) -> AdminApplicationOut:
    base = await application_service.to_out(db, application)
    return AdminApplicationOut(
        **base.model_dump(exclude={"documents", "payment", "changes_requested"}),
        documents=base.documents,
        payment=base.payment,
        changes_requested=base.changes_requested,
        user_id=application.user_id,
        reviewed_by=application.reviewed_by,
        payments=[PaymentOut.from_payment(p) for p in application.payments],
        created_at=application.created_at,
        updated_at=application.updated_at,
    )


async def get_application(db: AsyncSession, user_id: uuid.UUID) -> AdminApplicationOut:
    return await admin_out(db, await _application_of(db, user_id))


async def history(db: AsyncSession, application_id: uuid.UUID) -> list[HistoryOut]:
    rows = await db.execute(
        select(ApplicationReview, User.first_name, User.last_name)
        .outerjoin(User, User.id == ApplicationReview.reviewer_id)
        .where(ApplicationReview.application_id == application_id)
        .order_by(ApplicationReview.created_at.desc(), ApplicationReview.id)
    )
    return [
        HistoryOut(
            id=review.id,
            decision=review.decision.value,
            note=review.note,
            requested_documents=review.requested_documents or [],
            requested_steps=review.requested_steps or [],
            reviewer=f"{first} {last}".strip() if first else None,
            created_at=review.created_at,
        )
        for review, first, last in rows
    ]


async def application_detail(db: AsyncSession, application_id: uuid.UUID) -> ApplicationDetailOut:
    application = await _application_by_id(db, application_id)
    user = await db.get(User, application.user_id)
    if user is None:  # pragma: no cover - guarded above
        raise RuntimeError("user is missing")
    reviewer = await db.get(User, application.reviewed_by) if application.reviewed_by else None
    extraction = await get_extractor().extract(application)
    return ApplicationDetailOut(
        application=await admin_out(db, application),
        applicant=ApplicantOut(
            id=user.id,
            name=f"{user.first_name} {user.last_name}".strip(),
            email=user.email,
            phone=user.phone,
            role=role_display(user.role),
            verification_status=user.verification_status.value,
            account_status=user.account_status.value,
            created_at=user.created_at,
            last_login_at=user.last_login_at,
        ),
        history=await history(db, application.id),
        reviewer=f"{reviewer.first_name} {reviewer.last_name}".strip() if reviewer else None,
        extraction=extraction,
    )


async def read_document(
    db: AsyncSession, admin: User, user_id: uuid.UUID, kind: DocumentKind, ip: str | None
) -> StoredFile:
    application = await _application_of(db, user_id)
    stored = await application_service.read_document(application, kind)
    audit_service.record(
        db,
        "admin.document_viewed",
        actor_id=admin.id,
        target_user_id=user_id,
        ip=ip,
        entity_type="application",
        entity_id=application.id,
        details={"application_id": str(application.id), "kind": kind.value},
    )
    return stored


async def read_document_by_application(
    db: AsyncSession, admin: User, application_id: uuid.UUID, kind: DocumentKind, ip: str | None
) -> StoredFile:
    application = await _application_by_id(db, application_id)
    return await read_document(db, admin, application.user_id, kind, ip)


# ---- queue ----------------------------------------------------------------------------------


async def queue(db: AsyncSession, query: QueueQuery) -> QueuePage:
    applicant = aliased(User)
    reviewer = aliased(User)
    filters = []
    if query.q:
        pattern = _like(query.q)
        filters.append(
            or_(
                BusinessApplication.reference.ilike(pattern),
                BusinessApplication.company_name.ilike(pattern),
                BusinessApplication.licence_number.ilike(pattern),
                BusinessApplication.etin_number.ilike(pattern),
                applicant.email.ilike(pattern),
                applicant.first_name.ilike(pattern),
                applicant.last_name.ilike(pattern),
            )
        )
    if query.account_type:
        filters.append(BusinessApplication.account_type == role_from_display(query.account_type))
    if query.submitted_from:
        filters.append(BusinessApplication.submitted_at >= _start(query.submitted_from))
    if query.submitted_to:
        filters.append(
            BusinessApplication.submitted_at < _start(query.submitted_to + timedelta(days=1))
        )

    base = select(BusinessApplication).join(applicant, applicant.id == BusinessApplication.user_id)
    if filters:
        base = base.where(and_(*filters))
    count_rows = await db.execute(
        base.with_only_columns(BusinessApplication.status, func.count()).group_by(
            BusinessApplication.status
        )
    )
    counts = {s.value: 0 for s in ApplicationStatus}
    for status, n in count_rows:
        counts[ApplicationStatus(status).value] = n

    tab = ApplicationStatus(query.tab)
    stmt = base.where(BusinessApplication.status == tab)
    # Waiting longest first for work queues; most recent decision first for decided tabs.
    waiting = func.coalesce(BusinessApplication.resubmitted_at, BusinessApplication.submitted_at)
    if tab is ApplicationStatus.SUBMITTED:
        order = [waiting.asc().nulls_last(), BusinessApplication.id]
    elif tab is ApplicationStatus.DRAFT:
        order = [BusinessApplication.updated_at.desc(), BusinessApplication.id]
    else:
        order = [BusinessApplication.reviewed_at.desc().nulls_last(), BusinessApplication.id]

    doc_count = (
        select(func.count())
        .where(ApplicationDocument.application_id == BusinessApplication.id)
        .correlate(BusinessApplication)
        .scalar_subquery()
    )
    paid = (
        select(
            func.max(
                case(
                    (and_(Payment.status == PaymentStatus.SUCCEEDED, Payment.is_test), 2),
                    (Payment.status == PaymentStatus.SUCCEEDED, 3),
                    (Payment.status == PaymentStatus.FAILED, 1),
                    else_=0,
                )
            )
        )
        .where(Payment.application_id == BusinessApplication.id)
        .correlate(BusinessApplication)
        .scalar_subquery()
    )
    rows = await db.execute(
        stmt.add_columns(
            applicant.first_name,
            applicant.last_name,
            applicant.email,
            doc_count,
            paid,
            reviewer.first_name,
            reviewer.last_name,
        )
        .outerjoin(reviewer, reviewer.id == BusinessApplication.reviewed_by)
        .order_by(*order)
        .offset((query.page - 1) * query.size)
        .limit(query.size)
    )
    payment_names = {3: "PAID", 2: "TEST_PAID", 1: "FAILED", 0: "UNPAID", None: "UNPAID"}
    items = [
        QueueRow(
            id=app.id,
            user_id=app.user_id,
            reference=app.reference,
            company_name=app.company_name,
            account_type=role_display(app.account_type),
            applicant_name=f"{first} {last}".strip(),
            applicant_email=email,
            status=app.status.value,
            submitted_at=app.submitted_at,
            resubmitted_at=app.resubmitted_at,
            created_at=app.created_at,
            document_count=docs or 0,
            payment_status=payment_names[pay],
            last_reviewer=f"{r_first} {r_last}".strip() if r_first else None,
            reviewed_at=app.reviewed_at,
        )
        for app, first, last, email, docs, pay, r_first, r_last in rows
    ]
    return QueuePage(
        items=items, total=counts[tab.value], page=query.page, size=query.size, counts=counts
    )
