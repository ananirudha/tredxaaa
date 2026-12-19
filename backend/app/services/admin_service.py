"""Verification queue actions for administrators."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    ApplicationStatus,
    BusinessApplication,
    DocumentKind,
    User,
    VerificationStatus,
)
from app.models.enums import STAFF_ROLES
from app.schemas.application import AdminApplicationOut, PaymentOut
from app.services import application_service, audit_service, email_service
from app.services.application_service import StoredFile


async def _target(db: AsyncSession, user_id: uuid.UUID) -> User:
    user = await db.get(User, user_id, with_for_update=True)
    if user is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    if user.role in STAFF_ROLES:
        raise AppError(409, "INVALID_STATUS", "Staff accounts are not reviewed.")
    return user


async def approve(db: AsyncSession, admin: User, user_id: uuid.UUID, ip: str | None) -> User:
    user = await _target(db, user_id)
    if user.verification_status is not VerificationStatus.PENDING_VERIFICATION:
        raise AppError(
            409, "INVALID_STATUS", "Only applications pending verification can be approved."
        )
    application = await application_service.get_application(db, user.id, for_update=True)
    if application is None or application.status is not ApplicationStatus.SUBMITTED:
        raise AppError(
            409,
            "APPLICATION_NOT_SUBMITTED",
            "This applicant hasn't submitted their application yet.",
        )
    user.verification_status = VerificationStatus.APPROVED
    application.status = ApplicationStatus.APPROVED
    application.reviewed_at = now_utc()
    application.reviewed_by = admin.id
    audit_service.record(
        db,
        "admin.user_approved",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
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
    return user


async def reject(
    db: AsyncSession, admin: User, user_id: uuid.UUID, reason: str, ip: str | None
) -> User:
    user = await _target(db, user_id)
    previous = VerificationStatus(user.verification_status)
    if previous not in (VerificationStatus.PENDING_VERIFICATION, VerificationStatus.APPROVED):
        raise AppError(
            409, "INVALID_STATUS", "Only pending or approved applications can be rejected."
        )
    user.verification_status = VerificationStatus.REJECTED
    application = await application_service.get_application(db, user.id, for_update=True)
    if application is not None:
        application.status = ApplicationStatus.REJECTED
        application.review_note = reason
        application.reviewed_at = now_utc()
        application.reviewed_by = admin.id
    from app.services.auth_service import revoke_all_sessions

    await revoke_all_sessions(db, user.id)
    audit_service.record(
        db,
        "admin.user_rejected",
        actor_id=admin.id,
        target_user_id=user.id,
        ip=ip,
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
    return user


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


async def get_application(db: AsyncSession, user_id: uuid.UUID) -> AdminApplicationOut:
    application = await _application_of(db, user_id)
    base = application_service.to_out(application)
    return AdminApplicationOut(
        **base.model_dump(exclude={"documents", "payment"}),
        documents=base.documents,
        payment=base.payment,
        user_id=application.user_id,
        reviewed_by=application.reviewed_by,
        payments=[PaymentOut.from_payment(p) for p in application.payments],
        created_at=application.created_at,
        updated_at=application.updated_at,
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
        details={"application_id": str(application.id), "kind": kind.value},
    )
    return stored
