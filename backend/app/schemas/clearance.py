import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models import ClearanceStatus, ClearanceStepKey, ClearanceStepStatus, MilestoneStatus, ShipmentStatus


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _AgentFields(_Strict):
    agent_contact_name: str | None = Field(default=None, max_length=200)
    agent_email: EmailStr | None = None
    agent_phone: str | None = Field(default=None, max_length=40)
    agent_license_number: str | None = Field(default=None, max_length=80)
    customs_station: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=4000)


class CreateClearance(_AgentFields):
    shipment_id: uuid.UUID
    agent_name: str = Field(min_length=1, max_length=200, description="Your C&F agent's business name.")


class UpdateClearance(_AgentFields):
    agent_name: str | None = Field(default=None, min_length=1, max_length=200)


class UpdateStep(_Strict):
    status: ClearanceStepStatus
    note: str | None = Field(default=None, max_length=2000)
    completed_on: date | None = Field(default=None, description="When the step happened. Defaults to today.")
    bill_of_entry_number: str | None = Field(default=None, max_length=80)
    bill_of_entry_date: date | None = None
    assessed_duty: Decimal | None = Field(
        default=None, ge=0, max_digits=16, decimal_places=2, description="Duty and taxes assessed, in BDT."
    )
    duty_payment_reference: str | None = Field(default=None, max_length=80)
    release_order_number: str | None = Field(default=None, max_length=80)


class CancelClearance(_Strict):
    reason: str = Field(min_length=1, max_length=300)


class StepOut(BaseModel):
    key: ClearanceStepKey
    label: str
    position: int
    status: ClearanceStepStatus
    note: str | None
    completed_on: date | None
    updated_by_name: str | None
    updated_at: datetime | None


class ClearanceShipment(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    hs_code: str | None
    port_of_discharge: str | None
    status: ShipmentStatus
    estimated_arrival: date | None
    actual_arrival: date | None


class ClearanceDocuments(BaseModel):
    readiness_percent: int
    needed: int
    ready: int
    missing: int
    open_mismatches: int
    documents_review: MilestoneStatus


class ClearanceOut(BaseModel):
    id: uuid.UUID
    reference: str
    status: ClearanceStatus
    agent_name: str
    agent_contact_name: str | None
    agent_email: str | None
    agent_phone: str | None
    agent_license_number: str | None
    customs_station: str | None
    bill_of_entry_number: str | None
    bill_of_entry_date: date | None
    assessed_duty: Decimal | None
    duty_payment_reference: str | None
    duty_paid_on: date | None
    release_order_number: str | None
    released_on: date | None
    notes: str | None
    cancel_reason: str | None
    opened_at: datetime
    closed_at: datetime | None
    steps: list[StepOut]
    completed_steps: int
    applicable_steps: int
    next_step: ClearanceStepKey | None
    blocked: bool
    can_release: bool = Field(description="Whether the signed-in user may record the release order.")
    recorded_by: Literal["importer"] = Field(
        default="importer",
        description="Who records the steps. C&F agents are not on Tradexa yet, so the importer's team does.",
    )
    shipment: ClearanceShipment
    documents: ClearanceDocuments | None = None


class ClearanceCandidate(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    status: ShipmentStatus
    port_of_discharge: str | None
    agent_name: str | None = Field(description="The C&F agent already named on the shipment, if any.")
