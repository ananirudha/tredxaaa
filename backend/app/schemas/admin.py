"""Administrator API schemas (users, verification queue, overview, audit, settings,
reports, trade monitoring, AI monitoring)."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.models import ComplaintStatus, DocumentKind
from app.schemas.application import AdminApplicationOut, ApplicationStatusName
from app.schemas.common import RoleDisplay, StrictModel
from app.schemas.user import AdminUserOut, StatusName

AccountStatusName = Literal["ACTIVE", "SUSPENDED", "DEACTIVATED"]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class DateRange(BaseModel):
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def _ordered(self) -> "DateRange":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("The start date must be on or before the end date.")
        return self


# ---- users ----------------------------------------------------------------------------------


class UserListQuery(BaseModel):
    status: StatusName | None = None
    role: RoleDisplay | None = None
    application_status: ApplicationStatusName | Literal["NONE"] | None = None
    account_status: AccountStatusName | None = None
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    registered_from: date | None = None
    registered_to: date | None = None
    sort: Literal["created_at", "-created_at", "name", "-name", "last_login", "-last_login"] = (
        "created_at"
    )
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)


class AccountActionIn(StrictModel):
    reason: Reason


class ActiveAssignmentOut(BaseModel):
    id: uuid.UUID
    reference: str
    importer_company: str
    status: str


class HistoryOut(BaseModel):
    id: uuid.UUID
    decision: str
    note: str | None
    requested_documents: list[str]
    requested_steps: list[int]
    reviewer: str | None
    created_at: datetime


class AuditEventOut(BaseModel):
    id: int
    created_at: datetime
    action: str
    outcome: str
    actor_id: uuid.UUID | None
    actor_name: str | None
    actor_role: RoleDisplay | None
    target_user_id: uuid.UUID | None
    target_name: str | None
    entity_type: str | None
    entity_id: str | None
    ip: str | None
    user_agent: str | None
    details: dict[str, Any]


class UserRecordOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    status: str
    role: str  # importer / exporter / agent
    created_at: datetime


class UserDetailOut(BaseModel):
    user: AdminUserOut
    application: dict[str, Any] | None
    documents: list[dict[str, Any]]
    history: list[HistoryOut]
    active_sessions: int
    import_requests: list[UserRecordOut]
    assignments: list[UserRecordOut]
    active_agent_assignments: list[ActiveAssignmentOut]
    reviews: list[dict[str, Any]]
    complaints: list[dict[str, Any]]
    recent_audit: list[AuditEventOut]


# ---- verification queue -----------------------------------------------------------------------


class QueueQuery(BaseModel):
    tab: Literal["SUBMITTED", "CHANGES_REQUESTED", "APPROVED", "REJECTED", "DRAFT"] = "SUBMITTED"
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    account_type: Literal["Importer", "Exporter", "C&F Agent"] | None = None
    submitted_from: date | None = None
    submitted_to: date | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)


class QueueRow(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    reference: str | None
    company_name: str | None
    account_type: RoleDisplay
    applicant_name: str
    applicant_email: str
    status: ApplicationStatusName
    submitted_at: datetime | None
    resubmitted_at: datetime | None
    created_at: datetime
    document_count: int
    payment_status: Literal["PAID", "TEST_PAID", "FAILED", "UNPAID"]
    last_reviewer: str | None
    reviewed_at: datetime | None


class QueuePage(BaseModel):
    items: list[QueueRow]
    total: int
    page: int
    size: int
    counts: dict[str, int]


class RequestChangesIn(StrictModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]
    documents: list[DocumentKind] = Field(default_factory=list, max_length=4)
    steps: list[int] = Field(default_factory=list, max_length=4)

    @field_validator("steps")
    @classmethod
    def _steps(cls, value: list[int]) -> list[int]:
        if any(step not in (2, 3, 4, 5) for step in value):
            raise ValueError("Steps are 2 (personal), 3 (business), 4 (legal) or 5 (documents).")
        return sorted(set(value))

    @field_validator("documents")
    @classmethod
    def _documents(cls, value: list[DocumentKind]) -> list[DocumentKind]:
        return list(dict.fromkeys(value))


class ApplicantOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    phone: str | None
    role: RoleDisplay
    verification_status: StatusName
    account_status: AccountStatusName
    created_at: datetime
    last_login_at: datetime | None


class ApplicationDetailOut(BaseModel):
    application: AdminApplicationOut
    applicant: ApplicantOut
    history: list[HistoryOut]
    reviewer: str | None
    extraction: dict[str, Any]


# ---- overview -------------------------------------------------------------------------------


class Unavailable(BaseModel):
    available: Literal[False] = False
    reason: str


class OverviewOut(BaseModel):
    date_from: date
    date_to: date
    users_by_role: dict[str, int]
    new_registrations: int
    new_registrations_by_role: dict[str, int]
    accounts: dict[str, int]
    applications: dict[str, int]
    oldest_waiting: list[dict[str, Any]]
    licences: dict[str, int]
    import_requests: dict[str, int]
    assignments: dict[str, int]
    exporter_links_pending: int
    complaints: dict[str, int]
    ai_jobs: dict[str, Any]
    payments: dict[str, Any]
    recent_admin_activity: list[AuditEventOut]


# ---- audit ----------------------------------------------------------------------------------


class AuditQuery(BaseModel):
    actor_id: uuid.UUID | None = None
    actor_role: RoleDisplay | None = None
    action: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    entity_type: Annotated[str, StringConstraints(max_length=50)] | None = None
    entity_id: Annotated[str, StringConstraints(max_length=64)] | None = None
    target_user_id: uuid.UUID | None = None
    outcome: Literal["SUCCESS", "FAILURE"] | None = None
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    page: int = Field(default=1, ge=1)
    size: int = Field(default=50, ge=1, le=200)

    model_config = {"populate_by_name": True}


class AuditPage(BaseModel):
    items: list[AuditEventOut]
    total: int
    page: int
    size: int


# ---- settings -------------------------------------------------------------------------------


class SettingOut(BaseModel):
    key: str
    label: str
    group: str
    help: str
    value: Any
    default: Any
    updated_at: datetime | None
    updated_by: uuid.UUID | None


class SettingUpdateIn(StrictModel):
    value: Any
    expected_updated_at: datetime | None = None


class SystemOut(BaseModel):
    environment: str
    payment_provider: str
    payment_provider_is_mock: bool
    storage_backend: str
    email_sender: str
    ai_services: list[dict[str, Any]]
    roles: list[dict[str, Any]]
    not_available: list[dict[str, str]]
    two_factor: str


# ---- reports --------------------------------------------------------------------------------


class ReportColumn(BaseModel):
    key: str
    label: str


class ReportTable(BaseModel):
    key: str
    title: str
    columns: list[ReportColumn]
    rows: list[dict[str, Any]]
    note: str | None = None


class ReportOut(BaseModel):
    report: str
    date_from: date
    date_to: date
    tables: list[ReportTable]
    summary: dict[str, Any] = Field(default_factory=dict)
    unavailable: list[dict[str, str]] = Field(default_factory=list)


# ---- trade monitoring -------------------------------------------------------------------------


class TradeQuery(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    importer_id: uuid.UUID | None = None
    exporter_id: uuid.UUID | None = None
    agent_id: uuid.UUID | None = None
    status: Literal["OPEN", "IN_CLEARANCE", "COMPLETED", "CANCELLED"] | None = None
    assignment_status: (
        Literal["NONE", "AWAITING_ACCEPTANCE", "ACCEPTED", "DECLINED", "COMPLETED", "CANCELLED"]
        | None
    ) = None
    port: Annotated[str, StringConstraints(max_length=50)] | None = None
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    has_open_complaint: bool | None = None
    flagged: bool | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)

    model_config = {"populate_by_name": True}


class TradeRow(BaseModel):
    id: uuid.UUID
    reference: str
    importer_id: uuid.UUID
    importer_company: str
    exporter: str | None
    exporter_status: str  # CONFIRMED / PENDING_CONFIRMATION / DECLINED / NOT_ON_TRADEXA / NONE
    agent_id: uuid.UUID | None
    agent_company: str | None
    title: str
    hs_code: str | None
    port: str
    status: str
    assignment_status: str | None
    authorized_at: datetime | None
    accepted_at: datetime | None
    documents_verified: int
    documents_with_issues: int
    documents_missing: int
    bill_of_entry: str
    latest_stage: str | None
    open_complaints: int
    flags: list[str]
    created_at: datetime
    updated_at: datetime


class TradePage(BaseModel):
    items: list[TradeRow]
    total: int
    page: int
    size: int


class NoteIn(StrictModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]


class ComplaintStatusIn(StrictModel):
    status: ComplaintStatus
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class ComplaintQuery(BaseModel):
    status: ComplaintStatus | None = None
    category: str | None = None
    is_dispute: bool | None = None
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)


class ReviewQuery(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    agent_id: uuid.UUID | None = None
    rating: int | None = Field(default=None, ge=1, le=5)
    hidden: bool | None = None
    reported: bool | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)


class AiJobQuery(BaseModel):
    kind: str | None = None
    status: str | None = None
    service: str | None = None
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    page: int = Field(default=1, ge=1)
    size: int = Field(default=50, ge=1, le=200)

    model_config = {"populate_by_name": True}


class Paged(BaseModel):
    items: list[dict[str, Any]]
    total: int
    page: int
    size: int
