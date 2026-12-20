"""Exporter workspace schemas: overview, products, importer directory and buyer matches,
trade requests, the exporter Document Center and AI Check, document sharing, and
business-document renewals. Amounts travel as strings so no precision is lost."""

import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.schemas.application import PaymentMethodDisplay, PaymentOut
from app.schemas.common import StrictModel
from app.schemas.trade import VerificationOut, VersionOut

CURRENCIES = ("USD", "EUR", "GBP", "BDT", "CNY", "INR", "JPY", "AED", "SGD", "MYR", "AUD", "CAD")
Currency = Literal[
    "USD", "EUR", "GBP", "BDT", "CNY", "INR", "JPY", "AED", "SGD", "MYR", "AUD", "CAD"
]

Quantity = Annotated[Decimal, Field(ge=0, le=Decimal("999999999999999"), decimal_places=3)]
Price = Annotated[Decimal, Field(gt=0, le=Decimal("9999999999999999"), decimal_places=2)]


def _hs(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    digits = re.sub(r"[\s.]", "", value)
    if not re.fullmatch(r"\d{4,10}", digits):
        raise ValueError("Enter an HS code of 4 to 10 digits, for example 5201.00.")
    return digits


# ---- activity / overview ---------------------------------------------------------------------


class ActivityOut(BaseModel):
    id: uuid.UUID
    kind: str
    tone: str
    title: str
    description: str
    reference: str | None
    status: str | None
    link: dict[str, Any] | None
    created_at: datetime


# ---- products --------------------------------------------------------------------------------


class SpecificationIn(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ProductIn(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""
    specifications: list[SpecificationIn] = Field(default_factory=list, max_length=30)
    hs_code: str | None = None
    unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
    available_quantity: Quantity | None = None
    unit_price: Price | None = None
    currency: Currency = "USD"
    min_order_quantity: Quantity | None = None
    origin_country: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)
    ] = "Bangladesh"

    @field_validator("hs_code")
    @classmethod
    def _hs_code(cls, value: str | None) -> str | None:
        return _hs(value)

    @field_validator("specifications")
    @classmethod
    def _unique_specs(cls, value: list[SpecificationIn]) -> list[SpecificationIn]:
        names = [s.name.lower() for s in value]
        if len(names) != len(set(names)):
            raise ValueError("Each specification name may appear only once.")
        return value


class ProductStatusIn(StrictModel):
    status: Literal["ACTIVE", "INACTIVE"]


class Specification(BaseModel):
    name: str
    value: str


class ProductOut(BaseModel):
    id: uuid.UUID
    reference: str
    name: str
    category: str
    category_label: str
    description: str
    specifications: list[Specification]
    hs_code: str | None
    unit: str
    available_quantity: str | None
    unit_price: str | None
    currency: str
    min_order_quantity: str | None
    origin_country: str
    has_image: bool
    status: str
    status_label: str
    trade_request_count: int
    created_at: datetime
    updated_at: datetime


class BusinessCardOut(BaseModel):
    """Public business profile: company facts only, never personal contact details."""

    id: uuid.UUID
    company: str
    country: str | None
    city: str | None
    business_type: str | None
    website: str | None
    verified: bool
    verification_label: str
    member_since: datetime | None


class PublicProductOut(BaseModel):
    id: uuid.UUID
    reference: str
    name: str
    category: str
    category_label: str
    description: str
    specifications: list[Specification]
    hs_code: str | None
    unit: str
    available_quantity: str | None
    unit_price: str | None
    currency: str
    min_order_quantity: str | None
    origin_country: str
    has_image: bool
    exporter: BusinessCardOut


class ProductPage(BaseModel):
    items: list[PublicProductOut]
    total: int
    page: int
    size: int


class CategoryOut(BaseModel):
    code: str
    label: str


# ---- importer directory / matching -------------------------------------------------------------


class ImporterOut(BaseModel):
    business: BusinessCardOut
    # Derived from the importer's own import requests: categories and 4-digit HS headings
    # only (never titles, quantities or references).
    interests: list[str]
    hs_headings: list[str]
    open_trade_request: str | None = None


class ImporterPage(BaseModel):
    items: list[ImporterOut]
    total: int
    page: int
    size: int


class MatchedProduct(BaseModel):
    id: uuid.UUID
    name: str


class BuyerMatchOut(BaseModel):
    importer: ImporterOut
    score: int
    reasons: list[str]
    matched_products: list[MatchedProduct]


class OverviewStats(BaseModel):
    confirmed_orders: int
    orders_in_transit: int
    completed_orders: int
    pending_trade_requests: int
    buyer_matches: int
    total_products: int


class AttentionItem(BaseModel):
    priority: Literal["high", "medium", "low"]
    title: str
    detail: str
    page: str
    focus_id: str | None = None


class ExporterOverviewOut(BaseModel):
    stats: OverviewStats
    matches: list[BuyerMatchOut]
    attention: list[AttentionItem]


# ---- trade requests ------------------------------------------------------------------------


class TradeRequestItemIn(StrictModel):
    product_id: uuid.UUID
    quantity: Annotated[Decimal, Field(gt=0, le=Decimal("999999999999999"), decimal_places=3)]
    unit_price: Price


class TradeRequestIn(StrictModel):
    importer_id: uuid.UUID
    items: list[TradeRequestItemIn] = Field(min_length=1, max_length=10)
    currency: Currency
    message: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""

    @field_validator("items")
    @classmethod
    def _distinct(cls, value: list[TradeRequestItemIn]) -> list[TradeRequestItemIn]:
        if len({i.product_id for i in value}) != len(value):
            raise ValueError("Each product may be listed only once.")
        return value


class AcceptTradeRequestIn(StrictModel):
    port_of_entry: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RejectTradeRequestIn(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


class TradeRequestItemOut(BaseModel):
    product_id: uuid.UUID
    product_name: str
    category_label: str
    hs_code: str | None
    unit: str
    quantity: str
    unit_price: str
    line_total: str


class PartyOut(BaseModel):
    id: uuid.UUID
    company: str
    country: str | None = None


class LinkedOrderOut(BaseModel):
    id: uuid.UUID
    reference: str
    status: str


class TradeRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    status: str
    status_label: str
    exporter: PartyOut
    importer: PartyOut
    currency: str
    message: str
    items: list[TradeRequestItemOut]
    total_value: str
    created_at: datetime
    decided_at: datetime | None
    rejection_reason: str | None
    cancelled_at: datetime | None
    order: LinkedOrderOut | None
    conversation_id: uuid.UUID | None
    can_cancel: bool
    can_decide: bool


# ---- exporter Document Center -----------------------------------------------------------------


class OrderOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    status: str
    importer: PartyOut
    trade_request_reference: str | None
    created_at: datetime
    transaction_count: int
    shipment_count: int
    received_count: int


class DocumentTypeOut(BaseModel):
    code: str
    label: str
    # Normally issued by the importer or its bank: received by share, uploaded only as a copy.
    issued_by_buyer_side: bool


class DocumentCategoryOut(BaseModel):
    code: str
    label: str
    types: list[DocumentTypeOut]


class ShareSummaryOut(BaseModel):
    share_id: uuid.UUID
    recipient_company: str
    status: str
    status_label: str
    version: int
    shared_at: datetime


class ExporterDocumentOut(BaseModel):
    id: uuid.UUID
    # OWN = in the exporter's own Document Center; RECEIVED = shared by the importer.
    origin: Literal["OWN", "RECEIVED"]
    import_request_id: uuid.UUID
    category: str
    category_label: str
    document_type: str
    document_type_code: str
    issuer: str | None
    issuer_label: str | None
    issue_date: date | None
    expiry_date: date | None
    source_label: str
    sender_company: str | None
    share_id: uuid.UUID | None
    versions: list[VersionOut]
    current_version: VersionOut | None
    status: str
    status_label: str
    verification: VerificationOut | None
    shared_with: list[ShareSummaryOut]
    created_at: datetime
    updated_at: datetime


class ExporterDocumentListOut(BaseModel):
    order: OrderOut
    categories: list[DocumentCategoryOut]
    documents: list[ExporterDocumentOut]
    eligible_count: int
    ai_check_available: bool
    verification_available: bool
    running_run_id: uuid.UUID | None
    max_file_bytes: int


class DocumentPatchIn(StrictModel):
    issuer: Literal["SELF", "COUNTERPARTY", "BANK", "AUTHORITY", "OTHER"] | None = None
    issue_date: date | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def _dates(self) -> "DocumentPatchIn":
        if self.issue_date and self.expiry_date and self.expiry_date < self.issue_date:
            raise ValueError("The expiry date can't be before the issue date.")
        return self


CategoryCode = Literal["TRANSACTION", "SHIPMENT"]
ALL_CATEGORIES: tuple[CategoryCode, ...] = ("TRANSACTION", "SHIPMENT")


class AiCheckIn(StrictModel):
    import_request_id: uuid.UUID
    categories: list[CategoryCode] = Field(
        default_factory=lambda: list(ALL_CATEGORIES), min_length=1, max_length=2
    )


class AiCheckItemOut(BaseModel):
    version_id: uuid.UUID
    document_id: uuid.UUID
    label: str
    category: str
    source_label: str
    filename: str
    version: int
    status: str
    status_label: str
    identified_document_type: str | None
    issues: list[dict[str, Any]]
    extracted_fields: dict[str, Any]
    notes: list[str]


class AiCheckSummary(BaseModel):
    verified: int
    discrepancies: int
    needs_review: int
    failed: int


class AiCheckRunOut(BaseModel):
    id: uuid.UUID
    import_request_id: uuid.UUID
    status: str
    status_label: str
    engine: str | None
    categories: list[str]
    items: list[AiCheckItemOut]
    possibly_missing: list[str]
    summary: AiCheckSummary
    error_message: str | None
    created_at: datetime
    finished_at: datetime | None
    disclaimer: str


# ---- sharing ---------------------------------------------------------------------------------


class ShareIn(StrictModel):
    recipient_id: uuid.UUID
    version_id: uuid.UUID | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    expires_in_days: Annotated[int, Field(ge=1, le=365)] | None = None


class SharePartyOut(BaseModel):
    id: uuid.UUID
    company: str
    name: str
    role: str


class ShareOrderOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str


class ShareOut(BaseModel):
    id: uuid.UUID
    direction: Literal["SENT", "RECEIVED"]
    status: str
    status_label: str
    # DOCUMENT = a Document Center version; CLEARANCE = a C&F agent's clearance record.
    source: Literal["DOCUMENT", "CLEARANCE"] = "DOCUMENT"
    document_id: uuid.UUID | None
    version_id: uuid.UUID | None
    clearance_document_id: uuid.UUID | None = None
    document_type: str
    category: str
    category_label: str
    filename: str
    size: int
    content_type: str
    version: int
    sender: SharePartyOut
    recipient: SharePartyOut
    order: ShareOrderOut
    trade_request_reference: str | None
    note: str
    shared_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    last_downloaded_at: datetime | None
    download_count: int
    can_download: bool
    can_revoke: bool


class ShareTargetOut(BaseModel):
    order: ShareOrderOut
    # The first other party (kept for older clients); `parties` lists every one the user may
    # share with on this order: importer, confirmed exporter, accepted C&F agent.
    counterpart: SharePartyOut
    parties: list[SharePartyOut]


class ShareableDocumentOut(BaseModel):
    source: Literal["DOCUMENT", "CLEARANCE"] = "DOCUMENT"
    # For CLEARANCE, document_id and version_id are both the clearance record's id.
    document_id: uuid.UUID
    version_id: uuid.UUID
    label: str
    category_label: str
    filename: str
    version: int
    size: int
    already_shared: bool
    # Recipient ids that already have a live share of this version.
    shared_with: list[uuid.UUID] = Field(default_factory=list)


# ---- renewals and re-verification --------------------------------------------------------------


class BusinessDocumentOut(BaseModel):
    kind: str
    label: str
    document_number: str | None
    issue_date: date | None
    expiry_date: date | None
    days_remaining: int | None
    status: str
    status_label: str
    renewable: bool
    open_submission_id: uuid.UUID | None


class SubmissionFileOut(BaseModel):
    filename: str
    size: int
    content_type: str
    uploaded_at: datetime


class SubmissionOut(BaseModel):
    id: uuid.UUID
    purpose: str
    purpose_label: str
    document_kind: str
    label: str
    status: str
    status_label: str
    reason: str | None
    document_number: str | None
    issue_date: date | None
    expiry_date: date | None
    previous_expiry_date: date | None
    file: SubmissionFileOut | None
    fee: int
    currency: str
    paid: bool
    payments: list[PaymentOut]
    submitted_at: datetime | None
    reviewed_at: datetime | None
    review_note: str | None
    created_at: datetime
    can_edit: bool
    can_pay: bool
    can_submit: bool


class RenewalOverviewOut(BaseModel):
    business_verified: bool
    company: str | None
    documents: list[BusinessDocumentOut]
    submissions: list[SubmissionOut]
    fee: int
    currency: str
    reminder_days: list[int]


class RenewalIn(StrictModel):
    document_kind: Literal["LICENCE", "TRADE_LICENCE"]
    document_number: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] = ""
    issue_date: date
    expiry_date: date

    @model_validator(mode="after")
    def _dates(self) -> "RenewalIn":
        if self.expiry_date <= self.issue_date:
            raise ValueError("The expiry date must be after the issue date.")
        return self


class SubmissionPatchIn(StrictModel):
    document_number: Annotated[str, StringConstraints(strip_whitespace=True, max_length=64)] = ""
    issue_date: date | None = None
    expiry_date: date | None = None

    @model_validator(mode="after")
    def _dates(self) -> "SubmissionPatchIn":
        if self.issue_date and self.expiry_date and self.expiry_date <= self.issue_date:
            raise ValueError("The expiry date must be after the issue date.")
        return self


class RenewalPayIn(StrictModel):
    method: PaymentMethodDisplay
    simulate_failure: bool = False


class AdminSubmissionOut(SubmissionOut):
    user_id: uuid.UUID
    company: str
    account_type: str


class AdminSubmissionPage(BaseModel):
    items: list[AdminSubmissionOut]
    total: int
    page: int
    size: int


class ReverificationIn(StrictModel):
    document_kind: Literal["LICENCE", "TRADE_LICENCE", "ETIN", "BIN"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=1000)]


class SubmissionDecisionIn(StrictModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
