"""Administrator API. Every route requires an active Administrator account."""

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response

from app.config import get_settings
from app.core.deps import Administrator, Client, DbSession
from app.core.errors import AppError
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.models import Role
from app.schemas.admin import (
    AccountActionIn,
    AiJobQuery,
    ApplicationDetailOut,
    AuditPage,
    AuditQuery,
    ComplaintQuery,
    ComplaintStatusIn,
    NoteIn,
    OverviewOut,
    Paged,
    QueuePage,
    QueueQuery,
    ReportOut,
    RequestChangesIn,
    ReviewQuery,
    SettingOut,
    SettingUpdateIn,
    SystemOut,
    TradePage,
    TradeQuery,
    UserDetailOut,
    UserListQuery,
)
from app.schemas.application import AdminApplicationOut, parse_document_kind
from app.schemas.common import role_display
from app.schemas.exporter import (
    AdminSubmissionOut,
    AdminSubmissionPage,
    ReverificationIn,
    SubmissionDecisionIn,
)
from app.schemas.trade import ComplaintOut, ReviewOut
from app.schemas.user import AdminUserOut, AdminUserPage, RejectIn
from app.services import (
    account_service,
    admin_audit_service,
    admin_reports_service,
    admin_service,
    admin_trade_service,
    admin_users_service,
    assignment_service,
    audit_service,
    feedback_service,
    renewal_service,
    settings_service,
)
from app.services.ai import client as ai_client

router = APIRouter(prefix="/admin", tags=["admin"])

EXPORT_LIMITS = ["10/minute", "100/day"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---- overview -------------------------------------------------------------------------------


@router.get("/overview", response_model=OverviewOut)
async def overview(
    _: Administrator,
    db: DbSession,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> OverviewOut:
    return await admin_reports_service.overview(db, date_from, date_to)


# ---- users ----------------------------------------------------------------------------------


@router.get("/users", response_model=AdminUserPage)
async def list_users(
    _: Administrator, db: DbSession, query: Annotated[UserListQuery, Query()]
) -> AdminUserPage:
    return await admin_users_service.list_users(db, query)


@router.get("/users/{user_id}", response_model=UserDetailOut)
async def user_detail(user_id: uuid.UUID, _: Administrator, db: DbSession) -> UserDetailOut:
    return await admin_users_service.user_detail(db, user_id)


@router.post("/users/{user_id}/approve", response_model=AdminUserOut)
async def approve(
    user_id: uuid.UUID, admin: Administrator, db: DbSession, client: Client
) -> AdminUserOut:
    user = await admin_service.approve(db, admin, user_id, client.ip)
    return await admin_users_service.user_out(db, user)


@router.post("/users/{user_id}/reject", response_model=AdminUserOut)
async def reject(
    user_id: uuid.UUID, data: RejectIn, admin: Administrator, db: DbSession, client: Client
) -> AdminUserOut:
    user = await admin_service.reject(db, admin, user_id, data.reason, client.ip)
    return await admin_users_service.user_out(db, user)


@router.post("/users/{user_id}/suspend", response_model=AdminUserOut)
async def suspend(
    user_id: uuid.UUID, data: AccountActionIn, admin: Administrator, db: DbSession, client: Client
) -> AdminUserOut:
    user = await account_service.suspend(db, admin, user_id, data.reason, client.ip)
    return await admin_users_service.user_out(db, user)


@router.post("/users/{user_id}/reactivate", response_model=AdminUserOut)
async def reactivate(
    user_id: uuid.UUID, data: AccountActionIn, admin: Administrator, db: DbSession, client: Client
) -> AdminUserOut:
    user = await account_service.reactivate(db, admin, user_id, data.reason, client.ip)
    return await admin_users_service.user_out(db, user)


@router.post("/users/{user_id}/deactivate", response_model=AdminUserOut)
async def deactivate(
    user_id: uuid.UUID, data: AccountActionIn, admin: Administrator, db: DbSession, client: Client
) -> AdminUserOut:
    user = await account_service.deactivate(db, admin, user_id, data.reason, client.ip)
    return await admin_users_service.user_out(db, user)


@router.get("/users/{user_id}/application", response_model=AdminApplicationOut)
async def get_user_application(
    user_id: uuid.UUID, _: Administrator, db: DbSession
) -> AdminApplicationOut:
    return await admin_service.get_application(db, user_id)


@router.get("/users/{user_id}/application/documents/{kind}", response_class=Response)
async def download_user_document(
    user_id: uuid.UUID, kind: str, admin: Administrator, db: DbSession, client: Client
) -> Response:
    document_kind = parse_document_kind(kind)
    if document_kind is None:
        raise AppError(404, "NOT_FOUND", "Unknown document type.")
    stored = await admin_service.read_document(db, admin, user_id, document_kind, client.ip)
    return attachment(stored.data, stored.content_type, stored.filename)


# ---- business verification --------------------------------------------------------------------


@router.get("/applications", response_model=QueuePage)
async def queue(
    _: Administrator, db: DbSession, query: Annotated[QueueQuery, Query()]
) -> QueuePage:
    return await admin_service.queue(db, query)


@router.get("/applications/{application_id}", response_model=ApplicationDetailOut)
async def application_detail(
    application_id: uuid.UUID, _: Administrator, db: DbSession
) -> ApplicationDetailOut:
    return await admin_service.application_detail(db, application_id)


@router.post("/applications/{application_id}/request-changes", response_model=ApplicationDetailOut)
async def request_changes(
    application_id: uuid.UUID,
    data: RequestChangesIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> ApplicationDetailOut:
    await admin_service.request_changes(db, admin, application_id, data, client.ip)
    return await admin_service.application_detail(db, application_id)


@router.get("/applications/{application_id}/documents/{kind}", response_class=Response)
async def download_application_document(
    application_id: uuid.UUID, kind: str, admin: Administrator, db: DbSession, client: Client
) -> Response:
    document_kind = parse_document_kind(kind)
    if document_kind is None:
        raise AppError(404, "NOT_FOUND", "Unknown document type.")
    stored = await admin_service.read_document_by_application(
        db, admin, application_id, document_kind, client.ip
    )
    return attachment(stored.data, stored.content_type, stored.filename)


# ---- trades ---------------------------------------------------------------------------------


@router.get("/trades", response_model=TradePage)
async def trades(
    _: Administrator, db: DbSession, query: Annotated[TradeQuery, Query()]
) -> TradePage:
    return await admin_trade_service.list_trades(db, query)


@router.get("/trades/{request_id}")
async def trade_detail(request_id: uuid.UUID, _: Administrator, db: DbSession) -> dict[str, Any]:
    return await admin_trade_service.trade_detail(db, request_id)


@router.post("/trades/{request_id}/notes", status_code=204)
async def trade_note(
    request_id: uuid.UUID, data: NoteIn, admin: Administrator, db: DbSession, client: Client
) -> Response:
    await admin_trade_service.add_note(db, admin, request_id, data.note, client.ip)
    return Response(status_code=204)


@router.get("/documents/{document_id}/versions/{version_id}/file", response_class=Response)
async def trade_document(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    reason: Annotated[str, Query(min_length=3, max_length=500)],
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> Response:
    data, version = await admin_trade_service.read_document(
        db, admin, document_id, version_id, reason.strip(), client.ip
    )
    return attachment(data, version.content_type, version.original_filename)


@router.post("/assignments/{assignment_id}/cancel")
async def cancel_assignment(
    assignment_id: uuid.UUID,
    data: AccountActionIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> dict[str, Any]:
    assignment = await admin_trade_service.cancel_assignment(
        db, admin, assignment_id, data.reason, client.ip
    )
    detail = await assignment_service.assignment_detail(db, assignment, for_agent=False)
    return detail.model_dump()


# ---- complaints and reviews -------------------------------------------------------------------


@router.get("/complaints", response_model=Paged)
async def complaints(
    _: Administrator, db: DbSession, query: Annotated[ComplaintQuery, Query()]
) -> Paged:
    return await admin_trade_service.list_complaints(db, query)


@router.get("/complaints/{complaint_id}")
async def complaint_detail(
    complaint_id: uuid.UUID, _: Administrator, db: DbSession
) -> dict[str, Any]:
    return await admin_trade_service.complaint_detail(db, complaint_id)


@router.post("/complaints/{complaint_id}/assign", response_model=ComplaintOut)
async def assign_complaint(
    complaint_id: uuid.UUID, admin: Administrator, db: DbSession, client: Client
) -> ComplaintOut:
    return feedback_service.complaint_out(
        await feedback_service.assign_complaint(db, admin, complaint_id, client.ip)
    )


@router.post("/complaints/{complaint_id}/notes", response_model=ComplaintOut)
async def complaint_note(
    complaint_id: uuid.UUID, data: NoteIn, admin: Administrator, db: DbSession, client: Client
) -> ComplaintOut:
    return feedback_service.complaint_out(
        await feedback_service.add_complaint_note(db, admin, complaint_id, data.note, client.ip)
    )


@router.post("/complaints/{complaint_id}/status", response_model=ComplaintOut)
async def complaint_status(
    complaint_id: uuid.UUID,
    data: ComplaintStatusIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> ComplaintOut:
    complaint = await feedback_service.change_complaint_status(
        db, admin, complaint_id, data.status, data.note, client.ip
    )
    return feedback_service.complaint_out(complaint)


@router.get("/reviews", response_model=Paged)
async def reviews(_: Administrator, db: DbSession, query: Annotated[ReviewQuery, Query()]) -> Paged:
    return await admin_trade_service.list_reviews(db, query)


@router.post("/reviews/{review_id}/hide", response_model=ReviewOut)
async def hide_review(
    review_id: uuid.UUID, data: AccountActionIn, admin: Administrator, db: DbSession, client: Client
) -> ReviewOut:
    review = await feedback_service.hide_review(db, admin, review_id, data.reason, client.ip)
    return assignment_service.review_out(review)


@router.post("/reviews/{review_id}/restore", response_model=ReviewOut)
async def restore_review(
    review_id: uuid.UUID, admin: Administrator, db: DbSession, client: Client
) -> ReviewOut:
    review = await feedback_service.restore_review(db, admin, review_id, client.ip)
    return assignment_service.review_out(review)


# ---- reports --------------------------------------------------------------------------------


@router.get("/reports/{name}", response_model=ReportOut)
async def report(
    name: str,
    _: Administrator,
    db: DbSession,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> ReportOut:
    return await admin_reports_service.report(db, name, date_from, date_to)


@router.get("/reports/{name}/export", response_class=Response)
async def export_report(
    name: str,
    admin: Administrator,
    db: DbSession,
    client: Client,
    format: Literal["csv", "xlsx"] = "csv",
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
) -> Response:
    enforce("admin_export", EXPORT_LIMITS, f"user:{admin.id}")
    data = await admin_reports_service.report(db, name, date_from, date_to)
    audit_service.record(
        db,
        "admin.report_exported",
        actor_id=admin.id,
        ip=client.ip,
        entity_type="report",
        entity_id=name,
        details={"format": format, "from": data.date_from, "to": data.date_to},
    )
    filename = f"tradexa-{name}-{data.date_from}-{data.date_to}.{format}"
    if format == "xlsx":
        return attachment(admin_reports_service.to_xlsx(data), XLSX, filename)
    return attachment(admin_reports_service.to_csv(data), "text/csv; charset=utf-8", filename)


# ---- audit ----------------------------------------------------------------------------------


@router.get("/audit", response_model=AuditPage)
async def audit(
    _: Administrator, db: DbSession, query: Annotated[AuditQuery, Query()]
) -> AuditPage:
    return await admin_audit_service.list_events(db, query)


@router.get("/audit/actions", response_model=list[str])
async def audit_actions(_: Administrator, db: DbSession) -> list[str]:
    return await admin_audit_service.actions(db)


@router.get("/audit/export", response_class=Response)
async def audit_export(
    admin: Administrator, db: DbSession, client: Client, query: Annotated[AuditQuery, Query()]
) -> Response:
    enforce("admin_export", EXPORT_LIMITS, f"user:{admin.id}")
    data, count = await admin_audit_service.export_csv(db, query)
    audit_service.record(
        db,
        "admin.audit_exported",
        actor_id=admin.id,
        ip=client.ip,
        entity_type="audit",
        details={
            "rows": count,
            "filters": query.model_dump(mode="json", exclude_none=True, exclude={"page", "size"}),
        },
    )
    return attachment(data, "text/csv; charset=utf-8", "tradexa-audit-log.csv")


# ---- AI monitoring --------------------------------------------------------------------------


@router.get("/ai/status")
async def ai_status(_: Administrator, db: DbSession) -> list[dict[str, Any]]:
    return await admin_trade_service.ai_status(db)


@router.get("/ai/jobs", response_model=Paged)
async def ai_jobs(_: Administrator, db: DbSession, query: Annotated[AiJobQuery, Query()]) -> Paged:
    return await admin_trade_service.ai_jobs(db, query)


# ---- configuration --------------------------------------------------------------------------


@router.get("/settings", response_model=list[SettingOut])
async def list_settings(_: Administrator, db: DbSession) -> list[SettingOut]:
    return [SettingOut(**item) for item in await settings_service.list_all(db)]


@router.put("/settings/{key}", response_model=SettingOut)
async def update_setting(
    key: str, data: SettingUpdateIn, admin: Administrator, db: DbSession, client: Client
) -> SettingOut:
    item = await settings_service.update(
        db, admin, key, data.value, data.expected_updated_at, client.ip
    )
    return SettingOut(**item)


@router.get("/system", response_model=SystemOut)
async def system(_: Administrator) -> SystemOut:
    settings = get_settings()
    return SystemOut(
        environment=settings.ENV,
        payment_provider=settings.PAYMENT_PROVIDER,
        payment_provider_is_mock=settings.PAYMENT_PROVIDER == "mock",
        storage_backend=settings.STORAGE_BACKEND,
        email_sender=settings.MAIL_FROM,
        ai_services=[
            {
                "service": name,
                "label": label,
                "configured": ai_client.endpoint(name, settings) is not None,
                "health_check_configured": ai_client.health_url(name, settings) is not None,
            }
            for name, label in ai_client.SERVICE_LABELS.items()
        ],
        roles=[
            {"role": role_display(role), "staff": role in (Role.ADMINISTRATOR, Role.DEVELOPER)}
            for role in Role
        ],
        not_available=[
            {"item": "Refunds", "reason": "Refunds are not recorded on the platform yet."},
            {
                "item": "Several administrator levels",
                "reason": "There is a single Administrator role.",
            },
            {"item": "Real payment gateway", "reason": "Only the mock provider is integrated."},
        ],
        two_factor="Not enabled. Recommended for staff accounts before launch.",
    )


# ---- business document renewals and re-verification ---------------------------------------


@router.get("/renewals", response_model=AdminSubmissionPage)
async def renewals(
    _: Administrator,
    db: DbSession,
    status: str | None = None,
    purpose: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AdminSubmissionPage:
    return await renewal_service.admin_queue(db, status, purpose, page, size)


@router.get("/renewals/{submission_id}", response_model=AdminSubmissionOut)
async def renewal(submission_id: uuid.UUID, _: Administrator, db: DbSession) -> AdminSubmissionOut:
    submission = await renewal_service.admin_get(db, submission_id)
    return (await renewal_service.admin_out(db, [submission]))[0]


@router.get("/renewals/{submission_id}/file", response_class=Response)
async def renewal_file(
    submission_id: uuid.UUID, admin: Administrator, db: DbSession, client: Client
) -> Response:
    data, submission = await renewal_service.admin_file(db, admin, submission_id, client.ip)
    return attachment(
        data,
        submission.content_type or "application/octet-stream",
        submission.original_filename or "document",
    )


@router.post("/renewals/{submission_id}/start-review", response_model=AdminSubmissionOut)
async def renewal_start_review(
    submission_id: uuid.UUID, admin: Administrator, db: DbSession, client: Client
) -> AdminSubmissionOut:
    submission = await renewal_service.start_review(db, admin, submission_id, client.ip)
    return (await renewal_service.admin_out(db, [submission]))[0]


@router.post("/renewals/{submission_id}/approve", response_model=AdminSubmissionOut)
async def renewal_approve(
    submission_id: uuid.UUID,
    data: SubmissionDecisionIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> AdminSubmissionOut:
    submission = await renewal_service.decide(db, admin, submission_id, True, data.note, client.ip)
    return (await renewal_service.admin_out(db, [submission]))[0]


@router.post("/renewals/{submission_id}/reject", response_model=AdminSubmissionOut)
async def renewal_reject(
    submission_id: uuid.UUID,
    data: SubmissionDecisionIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> AdminSubmissionOut:
    submission = await renewal_service.decide(db, admin, submission_id, False, data.note, client.ip)
    return (await renewal_service.admin_out(db, [submission]))[0]


@router.post("/users/{user_id}/reverification", response_model=AdminSubmissionOut)
async def request_reverification(
    user_id: uuid.UUID,
    data: ReverificationIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> AdminSubmissionOut:
    submission = await renewal_service.request_reverification(db, admin, user_id, data, client.ip)
    return (await renewal_service.admin_out(db, [submission]))[0]
