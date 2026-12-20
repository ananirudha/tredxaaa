"""Human document checking: requester, assigned C&F agent and administrator views.

Each audience gets its own shape: the requester never sees the assigned agent's identity or
an unaccepted corrected file, and the assigned agent never sees payment details.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.application import PaymentMethodDisplay
from app.schemas.common import RoleDisplay, StrictModel

HumanCheckStatusCode = Literal[
    "SUBMITTED",
    "AWAITING_ASSIGNMENT",
    "ASSIGNED",
    "UNDER_REVIEW",
    "SUBMITTED_TO_ADMIN",
    "REVISION_REQUIRED",
    "COMPLETED",
    "CANCELLED",
]
DecisionCode = Literal["PENDING", "ACCEPTED", "REVISION_REQUESTED"]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
RequiredNote = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)
]


# ---- requester ------------------------------------------------------------------------------


class HumanCheckConfigOut(BaseModel):
    fee_per_file: int  # minor units (poisha)
    currency: str
    max_files: int
    max_file_bytes: int
    # True with the mock provider: the payment is recorded as a test and no money moves.
    payment_test_mode: bool
    payment_provider: str


class HumanCheckDocumentsIn(StrictModel):
    document_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class HumanCheckQuoteLine(BaseModel):
    document_id: uuid.UUID
    document_label: str
    filename: str
    import_request_reference: str | None
    fee: int


class HumanCheckQuoteOut(BaseModel):
    lines: list[HumanCheckQuoteLine]
    file_count: int
    fee_per_file: int
    total: int
    currency: str
    payment_test_mode: bool


class HumanCheckSubmitIn(HumanCheckDocumentsIn):
    method: PaymentMethodDisplay
    simulate_failure: bool = False
    # The client repeats the total it showed; the server refuses a mismatch.
    expected_total: int = Field(ge=0)


class HumanCheckEventOut(BaseModel):
    status: HumanCheckStatusCode
    status_label: str
    note: str
    actor_role: RoleDisplay | None
    created_at: datetime


class CorrectedFileOut(BaseModel):
    return_id: uuid.UUID
    filename: str
    size: int
    content_type: str
    accepted_at: datetime | None


class HumanCheckRequestOut(BaseModel):
    """What the requester sees."""

    id: uuid.UUID
    reference: str
    submission_reference: str
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    document_label: str
    filename: str
    import_request_id: uuid.UUID | None
    import_request_reference: str | None
    fee: int
    currency: str
    payment_status: str
    payment_is_test: bool
    status: HumanCheckStatusCode
    status_label: str
    submitted_at: datetime
    completed_at: datetime | None
    corrected_file: CorrectedFileOut | None
    events: list[HumanCheckEventOut]


class HumanCheckSubmissionOut(BaseModel):
    id: uuid.UUID
    reference: str
    file_count: int
    fee_per_file: int
    total: int
    currency: str
    payment_status: str
    payment_is_test: bool
    requests: list[HumanCheckRequestOut]


# ---- assigned C&F agent -----------------------------------------------------------------------


class ReturnOut(BaseModel):
    id: uuid.UUID
    version: int
    filename: str
    size: int
    content_type: str
    notes: str
    submitted_at: datetime
    decision: DecisionCode
    decision_label: str
    decision_note: str | None
    decided_at: datetime | None


class AgentAssignmentOut(BaseModel):
    id: uuid.UUID
    reference: str
    request_id: uuid.UUID
    request_reference: str
    document_label: str
    filename: str
    original_size: int
    requester_name: str
    requester_company: str
    requester_role: RoleDisplay
    import_request_reference: str | None
    assigned_at: datetime
    deadline: date | None
    overdue: bool
    instructions: str
    assignment_status: Literal["ACTIVE", "COMPLETED", "CANCELLED"]
    status: HumanCheckStatusCode
    status_label: str
    can_start: bool
    can_submit: bool
    returns: list[ReturnOut]


# ---- administrator ---------------------------------------------------------------------------


class AdminAssignmentOut(BaseModel):
    id: uuid.UUID
    reference: str
    agent_id: uuid.UUID
    agent_name: str
    agent_company: str
    status: Literal["ACTIVE", "COMPLETED", "CANCELLED"]
    deadline: date | None
    instructions: str
    assigned_by: str | None
    assigned_at: datetime
    started_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None


class AdminRequestRow(BaseModel):
    id: uuid.UUID
    reference: str
    document_label: str
    filename: str
    requester_id: uuid.UUID
    requester_name: str
    requester_company: str
    requester_role: RoleDisplay
    import_request_id: uuid.UUID | None
    import_request_reference: str | None
    submitted_at: datetime
    fee: int
    currency: str
    payment_status: str
    payment_is_test: bool
    status: HumanCheckStatusCode
    status_label: str
    assigned_agent: str | None
    assignment_reference: str | None
    deadline: date | None
    has_pending_return: bool


class AdminRequestPage(BaseModel):
    items: list[AdminRequestRow]
    total: int
    page: int
    size: int
    counts: dict[str, int]


class RequesterOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    phone: str | None
    company: str
    role: RoleDisplay


class OrderOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    importer_company: str
    port_of_entry: str
    origin_country: str
    status: str


class PaymentOut(BaseModel):
    submission_reference: str
    status: str
    is_test: bool
    provider: str | None
    provider_ref: str | None
    method: str | None
    amount: int
    currency: str
    paid_at: datetime | None
    file_count: int


class AdminRequestDetail(AdminRequestRow):
    original_size: int
    original_content_type: str
    requester: RequesterOut
    order: OrderOut | None
    payment: PaymentOut
    assignments: list[AdminAssignmentOut]
    returns: list[ReturnOut]
    events: list[HumanCheckEventOut]
    can_assign: bool
    can_unassign: bool
    can_decide: bool


class EligibleAgentOut(BaseModel):
    id: uuid.UUID
    name: str
    company: str
    customs_station: str | None
    active_checks: int


class AssignIn(StrictModel):
    agent_id: uuid.UUID
    deadline: date | None = None
    instructions: Note = ""


class ReasonIn(StrictModel):
    reason: RequiredNote


class AcceptIn(StrictModel):
    note: Note = ""
