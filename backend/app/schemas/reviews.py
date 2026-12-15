import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import ReviewDecision, ReviewItemKind, ReviewOutcome, ReviewScope, ReviewStatus
from app.schemas.verification import FindingOut


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Money(BaseModel):
    amount_minor: int = Field(description="Amount in minor units (paisa for BDT).")
    currency: str


class ReviewOffer(BaseModel):
    """What the importer can order right now. Everything here comes from the operator's settings."""

    available: bool
    reason: str | None = Field(default=None, description="Why review cannot be requested, when unavailable.")
    partner_name: str | None = None
    per_document: Money | None = None
    full_set: Money | None = None
    payment_instructions: str | None = None
    turnaround_note: str | None = None
    access_days: int | None = None


class CreateReviewRequest(_Strict):
    scope: ReviewScope
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    note: str | None = Field(default=None, max_length=2000)
    share_consent: bool = Field(
        description="The importer agrees to share the chosen document versions with the review partner."
    )


class CancelReviewRequest(_Strict):
    reason: str | None = Field(default=None, max_length=300)


class ConfirmPaymentRequest(_Strict):
    payment_reference: str = Field(min_length=1, max_length=120)


class ReviewDocumentOut(BaseModel):
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    version_number: int
    document_type: str
    document_type_name: str
    filename: str
    is_current: bool = Field(description="False when the importer has since uploaded a newer version.")


class ReviewItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: ReviewItemKind
    document_id: uuid.UUID | None
    check_code: str | None
    label: str
    decision: ReviewDecision
    comment: str | None


class ReviewOut(BaseModel):
    id: uuid.UUID
    reference: str
    shipment_id: uuid.UUID
    shipment_reference: str
    scope: ReviewScope
    status: ReviewStatus
    price: Money
    reviewer_company_name: str | None
    importer_note: str | None
    payment_instructions: str | None = Field(
        default=None, description="Shown while payment is pending, from the operator's settings."
    )
    payment_reference: str | None
    paid_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    outcome: ReviewOutcome | None
    summary: str | None
    created_at: datetime
    documents: list[ReviewDocumentOut]
    items: list[ReviewItemOut]


class ExtractedFieldOut(BaseModel):
    key: str
    label: str
    value: str
    page: int | None = None


class ReviewerDocumentOut(ReviewDocumentOut):
    fields: list[ExtractedFieldOut]


class ReviewerTaskOut(BaseModel):
    """What a C&F reviewer sees: the request, the shipment basics and only the pinned documents."""

    id: uuid.UUID
    reference: str
    status: ReviewStatus
    scope: ReviewScope
    importer_company_name: str | None
    shipment_reference: str
    shipment_title: str
    hs_code: str | None
    port_of_loading: str | None
    port_of_discharge: str | None
    incoterms: str | None
    importer_note: str | None
    assigned_to_me: bool
    assigned_to_someone_else: bool
    access_expires_at: datetime | None
    paid_at: datetime | None
    completed_at: datetime | None
    outcome: ReviewOutcome | None
    summary: str | None
    documents: list[ReviewerDocumentOut]
    findings: list[FindingOut] = Field(description="Check results that involve the pinned documents.")
    items: list[ReviewItemOut]


class ReviewerTaskSummary(BaseModel):
    id: uuid.UUID
    reference: str
    status: ReviewStatus
    importer_company_name: str | None
    shipment_reference: str
    shipment_title: str
    document_count: int
    open_findings: int
    assigned_to_me: bool
    access_expires_at: datetime | None
    paid_at: datetime | None


class ReviewItemIn(_Strict):
    kind: ReviewItemKind
    document_id: uuid.UUID | None = None
    finding_id: uuid.UUID | None = None
    decision: ReviewDecision
    comment: str | None = Field(default=None, max_length=2000)


class CompleteReviewRequest(_Strict):
    outcome: ReviewOutcome
    summary: str = Field(min_length=1, max_length=5000)
    items: list[ReviewItemIn] = Field(default_factory=list, max_length=200)
