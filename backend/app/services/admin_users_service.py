"""Administrator user directory and user detail."""

import uuid
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    ApplicationStatus,
    AuditLog,
    BusinessApplication,
    CnfAssignment,
    CnfReview,
    Complaint,
    ImportRequest,
    RefreshToken,
    Role,
    User,
    VerificationStatus,
)
from app.schemas.admin import (
    ActiveAssignmentOut,
    UserDetailOut,
    UserListQuery,
    UserRecordOut,
)
from app.schemas.common import role_from_display
from app.schemas.user import AdminUserOut, AdminUserPage
from app.services import admin_service
from app.services.admin_audit_service import audit_out, audit_rows
from app.services.application_service import completed_steps

SORTS: dict[str, tuple[Any, ...]] = {
    "created_at": (User.created_at.asc(),),
    "-created_at": (User.created_at.desc(),),
    "name": (User.first_name.asc(), User.last_name.asc()),
    "-name": (User.first_name.desc(), User.last_name.desc()),
    "last_login": (User.last_login_at.asc().nulls_first(),),
    "-last_login": (User.last_login_at.desc().nulls_last(),),
}


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _request_count() -> Any:
    return (
        select(func.count())
        .where(ImportRequest.importer_id == User.id)
        .correlate(User)
        .scalar_subquery()
    )


def _assignment_count() -> Any:
    return (
        select(func.count())
        .where(or_(CnfAssignment.agent_id == User.id, CnfAssignment.importer_id == User.id))
        .correlate(User)
        .scalar_subquery()
    )


async def list_users(db: AsyncSession, query: UserListQuery) -> AdminUserPage:
    stmt = select(User).outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
    if query.status:
        stmt = stmt.where(User.verification_status == VerificationStatus(query.status))
    if query.role:
        stmt = stmt.where(User.role == role_from_display(query.role))
    if query.account_status:
        stmt = stmt.where(User.account_status == AccountStatus(query.account_status))
    if query.application_status == "NONE":
        stmt = stmt.where(BusinessApplication.id.is_(None))
    elif query.application_status:
        stmt = stmt.where(BusinessApplication.status == ApplicationStatus(query.application_status))
    if query.registered_from:
        stmt = stmt.where(User.created_at >= datetime.combine(query.registered_from, time.min))
    if query.registered_to:
        end = datetime.combine(query.registered_to + timedelta(days=1), time.min)
        stmt = stmt.where(User.created_at < end)
    if query.q:
        pattern = _like(query.q)
        stmt = stmt.where(
            or_(
                User.email.ilike(pattern),
                User.first_name.ilike(pattern),
                User.last_name.ilike(pattern),
                User.company_name.ilike(pattern),
                User.phone.ilike(pattern),
                BusinessApplication.reference.ilike(pattern),
                BusinessApplication.licence_number.ilike(pattern),
            )
        )
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.add_columns(
            BusinessApplication.id,
            BusinessApplication.status,
            BusinessApplication.reference,
            _request_count(),
            _assignment_count(),
        )
        .order_by(*SORTS[query.sort], User.id)
        .offset((query.page - 1) * query.size)
        .limit(query.size)
    )
    items = [
        AdminUserOut.from_user(
            user,
            status,
            reference,
            application_id=app_id,
            import_request_count=requests or 0,
            assignment_count=assignments or 0,
        )
        for user, app_id, status, reference, requests, assignments in rows
    ]
    return AdminUserPage(items=items, total=total, page=query.page, size=query.size)


async def user_out(db: AsyncSession, user: User) -> AdminUserOut:
    application = await admin_service.application_summary(db, user.id)
    app = await db.scalar(
        select(BusinessApplication.id).where(BusinessApplication.user_id == user.id)
    )
    requests = await db.scalar(select(func.count()).where(ImportRequest.importer_id == user.id))
    assignments = await db.scalar(
        select(func.count()).where(
            or_(CnfAssignment.agent_id == user.id, CnfAssignment.importer_id == user.id)
        )
    )
    return AdminUserOut.from_user(
        user,
        *application,
        application_id=app,
        import_request_count=requests or 0,
        assignment_count=assignments or 0,
    )


async def user_detail(db: AsyncSession, user_id: uuid.UUID) -> UserDetailOut:
    user = await db.get(User, user_id)
    if user is None:
        raise AppError(404, "NOT_FOUND", "User not found.")
    application = await db.scalar(
        select(BusinessApplication).where(BusinessApplication.user_id == user.id)
    )
    app_info: dict[str, Any] | None = None
    documents: list[dict[str, Any]] = []
    history = []
    if application is not None:
        app_info = {
            "id": str(application.id),
            "reference": application.reference,
            "status": application.status.value,
            "company_name": application.company_name,
            "licence_number": application.licence_number,
            "licence_expiry_date": (
                application.licence_expiry_date.isoformat()
                if application.licence_expiry_date
                else None
            ),
            "submitted_at": application.submitted_at,
            "reviewed_at": application.reviewed_at,
            "completed_steps": completed_steps(application),
        }
        documents = [
            {
                "kind": d.kind.value,
                "filename": d.original_filename,
                "size_bytes": d.size_bytes,
                "uploaded_at": d.uploaded_at,
            }
            for d in application.documents
        ]
        history = await admin_service.history(db, application.id)

    sessions = await db.scalar(
        select(func.count(func.distinct(RefreshToken.family_id))).where(
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now_utc(),
        )
    )
    requests = await db.scalars(
        select(ImportRequest)
        .where(ImportRequest.importer_id == user.id)
        .order_by(ImportRequest.created_at.desc())
        .limit(50)
    )
    assignments = list(
        await db.scalars(
            select(CnfAssignment)
            .where(or_(CnfAssignment.agent_id == user.id, CnfAssignment.importer_id == user.id))
            .order_by(CnfAssignment.authorized_at.desc())
            .limit(50)
        )
    )
    refs = dict(
        (
            await db.execute(
                select(ImportRequest.id, ImportRequest.reference).where(
                    ImportRequest.id.in_([a.import_request_id for a in assignments])
                )
            )
        ).all()
    )
    active = [
        ActiveAssignmentOut(
            id=a.id,
            reference=refs.get(a.import_request_id, ""),
            importer_company=a.importer_company,
            status=a.status.value,
        )
        for a in assignments
        if a.agent_id == user.id and a.status.value in ("AWAITING_ACCEPTANCE", "ACCEPTED")
    ]
    review_filter = (
        CnfReview.agent_id == user.id
        if user.role is Role.CNF_AGENT
        else CnfReview.importer_id == user.id
    )
    reviews = await db.scalars(
        select(CnfReview).where(review_filter).order_by(CnfReview.created_at.desc()).limit(50)
    )
    complaints = await db.scalars(
        select(Complaint)
        .where(or_(Complaint.reporter_id == user.id, Complaint.against_user_id == user.id))
        .order_by(Complaint.created_at.desc())
        .limit(50)
    )
    audit = await audit_rows(
        db,
        select(AuditLog)
        .where(or_(AuditLog.actor_id == user.id, AuditLog.target_user_id == user.id))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(20),
    )
    return UserDetailOut(
        user=await user_out(db, user),
        application=app_info,
        documents=documents,
        history=history,
        active_sessions=sessions or 0,
        import_requests=[
            UserRecordOut(
                id=r.id,
                reference=r.reference,
                title=r.title,
                status=r.status.value,
                role="importer",
                created_at=r.created_at,
            )
            for r in requests
        ],
        assignments=[
            UserRecordOut(
                id=a.id,
                reference=refs.get(a.import_request_id, ""),
                title=a.agent_company if a.importer_id == user.id else a.importer_company,
                status=a.status.value,
                role="agent" if a.agent_id == user.id else "importer",
                created_at=a.authorized_at,
            )
            for a in assignments
        ],
        active_agent_assignments=active,
        reviews=[
            {
                "id": str(r.id),
                "rating": r.rating,
                "comment": r.comment,
                "hidden": r.hidden_at is not None,
                "created_at": r.created_at,
            }
            for r in reviews
        ],
        complaints=[
            {
                "id": str(c.id),
                "category": c.category.value,
                "status": c.status.value,
                "is_dispute": c.is_dispute,
                "filed_by_user": c.reporter_id == user.id,
                "created_at": c.created_at,
            }
            for c in complaints
        ],
        recent_audit=[audit_out(*row) for row in audit],
    )
