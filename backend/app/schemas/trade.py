"""Trade workflow schemas. Document types, clearance documents and stages are exchanged
as the labels the screens show (mapped in app.schemas.common)."""

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints, field_validator

from app.models import (
    AiJob,
    AssignmentStatus,
    ComplaintCategory,
    ComplaintStatus,
    ExporterLinkStatus,
    ImportRequestStatus,
    PortOfEntry,
)
from app.schemas.application import PayIn
from app.schemas.common import StrictModel, port_of_entry

Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
OptionalText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
OptionalReason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]

_HS = re.compile(r"^\d{4}(?:\.?\d{2}){0,3}$")


def _hs_code(value: Any) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise ValueError("Enter the HS code as digits, e.g. 5201.00.")
    compact = value.strip().replace(" ", "")
    if not _HS.match(compact) or not 4 <= len(compact.replace(".", "")) <= 10:
        raise ValueError("Enter a 4 to 10 digit HS code, e.g. 5201.00 or 52010000.")
    return compact.replace(".", "")


def _port(value: Any) -> Any:
    if not isinstance(value, str) or port_of_entry(value) is None:
        raise ValueError("Choose a port of entry from the list.")
    return port_of_entry(value)


HsCode = Annotated[str | None, BeforeValidator(_hs_code)]


class ImportRequestIn(StrictModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
    hs_code: HsCode = None
    quantity: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=3)] | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    origin_country: Text200
    port_of_entry: Annotated[PortOfEntry, BeforeValidator(_port)]
    exporter_name: OptionalText | None = None
    exporter_country: OptionalText | None = None


class ImportRequestPatch(StrictModel):
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
        | None
    ) = None
    hs_code: HsCode = None
    quantity: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=3)] | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    origin_country: Text200 | None = None
    port_of_entry: Annotated[PortOfEntry, BeforeValidator(_port)] | None = None
    exporter_name: OptionalText | None = None
    exporter_country: OptionalText | None = None


class CancelIn(StrictModel):
    reason: OptionalReason = ""


class ReasonIn(StrictModel):
    reason: Reason


class LinkExporterIn(StrictModel):
    exporter_id: uuid.UUID


class ExporterLinkOut(BaseModel):
    exporter_id: uuid.UUID
    exporter_company: str
    status: ExporterLinkStatus
    requested_at: datetime
    responded_at: datetime | None


class AssignmentSummary(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_company: str
    status: AssignmentStatus
    authorized_at: datetime
    accepted_at: datetime | None


class ImportRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    importer_company: str
    title: str
    hs_code: str | None
    quantity: Decimal | None
    unit: str | None
    origin_country: str
    port_of_entry: str
    exporter_name: str | None
    exporter_country: str | None
    status: ImportRequestStatus
    submitted_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime
    updated_at: datetime
    exporter_link: ExporterLinkOut | None = None
    assignment: AssignmentSummary | None = None
    document_count: int = 0


class ExporterOut(BaseModel):
    id: uuid.UUID
    company: str
    country: str | None
    city: str | None


# ---- documents ---------------------------------------------------------------------------


class CorrectionOut(BaseModel):
    original_value: str
    suggested_value: str
    explanation: str
    confirmed_at: datetime


class HumanReviewOut(BaseModel):
    id: uuid.UUID
    issue_id: str | None
    status: str
    fee: int
    currency: str
    reviewer: str | None
    comments: str | None
    corrected_result: str | None
    created_at: datetime
    job_id: uuid.UUID | None = None
    job_status: str | None = None


class IssueOut(BaseModel):
    id: str
    field: str
    extracted_value: str | None
    expected_value: str | None
    explanation: str
    source_document: str | None
    page: int | None
    # mismatch | missing | type | rule (built-in checks); None from the external service.
    kind: str | None = None
    # True when another document shows a value Tradexa can offer as a correction.
    can_suggest: bool = True
    resolved: bool
    corrections: list[CorrectionOut]
    human_reviews: list[HumanReviewOut]


class VerificationOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    status: str
    identified_document_type: str | None
    missing_documents: list[str]
    issues: list[IssueOut]
    engine: str | None = None
    extracted_fields: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    recorded_at: datetime
    job_id: uuid.UUID | None
    job_status: str | None = None
    job_error: str | None = None


class VersionOut(BaseModel):
    id: uuid.UUID
    version: int
    filename: str
    size: int
    content_type: str
    uploaded_at: datetime


class TradeDocumentOut(BaseModel):
    id: uuid.UUID
    import_request_id: uuid.UUID
    document_type: str
    current_version_id: uuid.UUID | None
    submitted_at: datetime | None
    removed_at: datetime | None
    versions: list[VersionOut]
    verification: VerificationOut | None = None
    history: list[VerificationOut] = Field(default_factory=list)
    new_since_seen: bool | None = None


class DocumentListOut(BaseModel):
    import_request_id: uuid.UUID
    reference: str
    documents: list[TradeDocumentOut]
    required_types: list[str]
    missing_types: list[str]
    reported_missing: list[str]
    files_available: bool = True


class DocumentValidationOut(BaseModel):
    """Whether every required type has at least one stored file: Start AI Verification."""

    complete: bool
    required_types: list[str]
    uploaded_types: list[str]
    missing_types: list[str]
    message: str | None


class RequirementsOut(BaseModel):
    required_types: list[str]
    all_types: list[str]
    ports: list[str]
    max_file_bytes: int
    verification_available: bool
    # "external" (configured AI service), "local" (built-in checks) or None.
    verification_engine: str | None = None
    # Whether scanned PDFs and images can be read (Tesseract installed on the server).
    ocr_available: bool = False
    human_review_available: bool
    bill_of_entry_available: bool
    human_review_fee: int
    currency: str


class JobOut(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    attempt: int
    entity_type: str | None
    entity_id: str | None
    error_code: str | None
    error_message: str | None
    result: dict[str, Any] | None
    queued_at: datetime
    finished_at: datetime | None

    @classmethod
    def from_job(cls, job: AiJob) -> "JobOut":
        from app.models import AiJobKind

        return cls(
            id=job.id,
            kind=job.kind.value,
            status=job.status.value,
            attempt=job.attempt,
            entity_type=job.entity_type,
            entity_id=job.entity_id,
            error_code=job.error_code,
            error_message=job.error_message,
            # Only suggestions are returned through the job; other results live on the record.
            result=job.result if job.kind is AiJobKind.CORRECTION_SUGGEST else None,
            queued_at=job.queued_at,
            finished_at=job.finished_at,
        )


class ConfirmCorrectionIn(StrictModel):
    suggestion_job_id: uuid.UUID


class SubmitOut(BaseModel):
    import_request: ImportRequestOut
    jobs: list[JobOut]


class HumanReviewQuoteIn(StrictModel):
    document_id: uuid.UUID
    issue_id: Annotated[str, StringConstraints(max_length=128)] | None = None


class HumanReviewQuoteOut(BaseModel):
    fee: int
    currency: str


class HumanReviewIn(PayIn):
    document_id: uuid.UUID
    verification_id: uuid.UUID | None = None
    issue_id: Annotated[str, StringConstraints(max_length=128)] | None = None


# ---- C&F directory and assignments --------------------------------------------------------


class AgentOut(BaseModel):
    id: uuid.UUID
    company: str
    customs_station: str | None
    district: str | None
    city: str | None
    licence_expiry_date: Any
    licence_valid: bool | None
    average_rating: float | None
    review_count: int
    completed_assignments: int


class AgentPage(BaseModel):
    items: list[AgentOut]
    total: int
    page: int
    size: int


class AuthorizeIn(StrictModel):
    agent_id: uuid.UUID


class AssignmentOut(BaseModel):
    id: uuid.UUID
    import_request_id: uuid.UUID
    import_request_reference: str
    import_request_title: str
    port_of_entry: str
    importer_id: uuid.UUID
    importer_company: str
    agent_id: uuid.UUID
    agent_company: str
    status: AssignmentStatus
    authorized_at: datetime
    accepted_at: datetime | None
    declined_at: datetime | None
    decline_reason: str | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime
    existing: bool = False
    bill_of_entry: str = "none"  # none | draft | finalized
    latest_stage: str | None = None
    new_document_versions: int = 0
    has_review: bool = False


class DraftFieldIn(StrictModel):
    key: str
    value: Annotated[str, StringConstraints(max_length=1000)] = ""
    comment: Annotated[str, StringConstraints(max_length=1000)] | None = None


class DraftIn(StrictModel):
    kind: Literal["MANUAL_DRAFT", "AGENT_REVISION"] = "AGENT_REVISION"
    fields: list[DraftFieldIn] = Field(default_factory=list, max_length=60)
    general_comment: Annotated[str, StringConstraints(max_length=4000)] | None = None

    @field_validator("fields")
    @classmethod
    def _unique_keys(cls, value: list[DraftFieldIn]) -> list[DraftFieldIn]:
        keys = [f.key for f in value]
        if len(keys) != len(set(keys)):
            raise ValueError("Each field may appear only once.")
        return value


class DraftOut(BaseModel):
    id: uuid.UUID
    version: int
    kind: str
    fields: list[dict[str, Any]]
    missing_information: list[dict[str, Any]]
    inconsistencies: list[dict[str, Any]]
    general_comment: str | None
    based_on: list[dict[str, Any]]
    created_at: datetime
    created_by: str | None
    finalized_by: str | None


class ClearanceDocumentOut(BaseModel):
    id: uuid.UUID
    document_type: str
    filename: str
    size: int
    content_type: str
    uploaded_at: datetime
    uploaded_by: str | None


class StatusUpdateIn(StrictModel):
    stage: str
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class StatusUpdateOut(BaseModel):
    id: uuid.UUID
    stage: str
    note: str
    created_at: datetime
    created_by: str | None
    document_ids: list[uuid.UUID]


class AssignmentDetailOut(AssignmentOut):
    drafts: list[DraftOut] = Field(default_factory=list)
    clearance_documents: list[ClearanceDocumentOut] = Field(default_factory=list)
    status_updates: list[StatusUpdateOut] = Field(default_factory=list)
    review: "ReviewOut | None" = None


class TimelineEvent(BaseModel):
    at: datetime
    kind: str
    title: str
    detail: str | None = None
    actor: str | None = None


# ---- reviews and complaints ---------------------------------------------------------------


class ReviewIn(StrictModel):
    rating: Annotated[int, Field(ge=1, le=5)]
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class ReviewOut(BaseModel):
    id: uuid.UUID
    assignment_id: uuid.UUID
    rating: int
    comment: str
    created_at: datetime
    hidden: bool


class ComplaintIn(StrictModel):
    category: ComplaintCategory
    description: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=10, max_length=4000)
    ]
    import_request_id: uuid.UUID | None = None
    assignment_id: uuid.UUID | None = None
    review_id: uuid.UUID | None = None
    is_dispute: bool = False


class ComplaintOut(BaseModel):
    id: uuid.UUID
    category: ComplaintCategory
    description: str
    status: ComplaintStatus
    is_dispute: bool
    import_request_id: uuid.UUID | None
    assignment_id: uuid.UUID | None
    review_id: uuid.UUID | None
    resolution_note: str | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ExporterRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    importer_company: str
    title: str
    hs_code: str | None
    port_of_entry: str
    origin_country: str
    status: ImportRequestStatus
    link_status: ExporterLinkStatus
    requested_at: datetime
    responded_at: datetime | None


AssignmentDetailOut.model_rebuild()
