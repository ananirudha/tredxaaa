"""C&F agent workspace: overview, clearance cases (built from the agent's existing assignments,
never stored separately), clients, and the Document Review workspace."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

from app.schemas.common import StrictModel
from app.schemas.trade import VerificationOut

# The case status shown to the agent, derived from the assignment, the documents, the Bill of
# Entry drafts and the recorded clearance stages (in workflow order).
CASE_STATUSES: tuple[tuple[str, str], ...] = (
    ("AWAITING_ACCEPTANCE", "Awaiting your acceptance"),
    ("AWAITING_DOCUMENTS", "Awaiting documents"),
    ("DOCUMENT_REVIEW", "Document review"),
    ("BOE_PREPARATION", "BoE preparation"),
    ("CNF_REVIEW", "C&F review complete"),
    ("SUBMITTED_TO_CUSTOMS", "Submitted to Customs"),
    ("CUSTOMS_ASSESSMENT", "Customs assessment"),
    ("DUTY_PAYMENT", "Duty payment"),
    ("INSPECTION", "Inspection"),
    ("CARGO_RELEASED", "Cargo released"),
    ("COMPLETED", "Completed"),
    ("CLOSED", "Closed"),
)
CASE_STATUS_LABELS = dict(CASE_STATUSES)


class CaseParty(BaseModel):
    id: uuid.UUID
    company: str
    country: str | None = None


class CaseOrder(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    hs_code: str | None
    quantity: str | None
    unit: str | None
    origin_country: str
    port_of_entry: str
    status: str


class CaseShipment(BaseModel):
    carrier: str | None
    bill_of_lading_number: str | None
    vessel_name: str | None
    voyage_number: str | None
    port_of_loading: str | None
    port_of_discharge: str | None
    etd: datetime | None
    atd: datetime | None
    eta: datetime | None
    ata: datetime | None
    released: bool
    delivered: bool


class CaseDraft(BaseModel):
    version: int
    kind: str
    finalized: bool
    missing_count: int
    created_at: datetime


class CaseOut(BaseModel):
    assignment_id: uuid.UUID
    assignment_status: str
    case_status: str
    case_status_label: str
    order: CaseOrder
    importer: CaseParty
    exporter_company: str | None
    shipment: CaseShipment | None
    document_count: int
    shared_with_me_count: int
    pending_reviews: int
    corrections_open: int
    draft: CaseDraft | None
    last_stage: str | None
    conversation_id: uuid.UUID | None
    authorized_at: datetime
    accepted_at: datetime | None
    completed_at: datetime | None
    closed_reason: str | None


class CasePage(BaseModel):
    items: list[CaseOut]
    total: int
    page: int
    size: int
    counts: dict[str, int]


class OverviewStats(BaseModel):
    clients: int
    active_cases: int
    awaiting_acceptance: int
    pending_document_reviews: int
    drafts_awaiting_review: int
    awaiting_customs_clearance: int
    cleared_released: int


class CnfTask(BaseModel):
    priority: Literal["high", "medium", "low"]
    title: str
    detail: str
    page: str
    focus_id: str | None = None


class CnfActivity(BaseModel):
    at: datetime
    kind: str
    title: str
    detail: str
    reference: str | None
    page: str
    focus_id: str | None


class CnfOverviewOut(BaseModel):
    stats: OverviewStats
    tasks: list[CnfTask]
    recent_activity: list[CnfActivity]


class ClientContact(BaseModel):
    name: str
    email: str
    phone: str | None


class ClientOut(BaseModel):
    id: uuid.UUID
    company: str
    country: str | None
    city: str | None
    verified: bool
    verification_label: str
    contact: ClientContact
    total_assignments: int
    active_cases: int
    completed_cases: int
    pending_requests: int
    first_assigned_at: datetime
    last_assigned_at: datetime


class ClientDetailOut(ClientOut):
    cases: list[CaseOut]


# ---- Document Review -----------------------------------------------------------------------------

ReviewStatus = Literal["REVIEWED", "CORRECTION_REQUIRED", "PENDING_INFORMATION"]
REVIEW_STATUS_LABELS: dict[str, str] = {
    "REVIEWED": "Reviewed",
    "CORRECTION_REQUIRED": "Correction required",
    "PENDING_INFORMATION": "Pending information",
}


class ReviewIn(StrictModel):
    version_id: uuid.UUID
    status: ReviewStatus
    comment: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class ReviewOut(BaseModel):
    id: uuid.UUID
    version_id: uuid.UUID
    version: int
    status: str
    status_label: str
    comment: str
    reviewer: str | None
    created_at: datetime


class ReviewVersionOut(BaseModel):
    id: uuid.UUID
    version: int
    filename: str
    size: int
    content_type: str
    uploaded_at: datetime
    # For an exporter document: the share through which the agent downloads this version.
    share_id: uuid.UUID | None = None
    reviews: list[ReviewOut]


class ReviewDocumentOut(BaseModel):
    document_id: uuid.UUID
    # IMPORTER = the importer's Document Center (readable through the accepted assignment);
    # EXPORTER = an exporter document shared with the agent.
    origin: Literal["IMPORTER", "EXPORTER"]
    document_type: str
    category_label: str
    uploaded_by: str
    current_version: ReviewVersionOut
    versions: list[ReviewVersionOut]
    verification: VerificationOut | None
    share_id: uuid.UUID | None
    latest_review: ReviewOut | None
    needs_review: bool


class ReviewWorkspaceOut(BaseModel):
    case: CaseOut
    documents: list[ReviewDocumentOut]
    can_review: bool
