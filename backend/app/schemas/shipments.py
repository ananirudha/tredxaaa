import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import EventSource, MilestoneStatus, PartyRole, ShipmentStatus, TimelineStage

INCOTERMS = {"EXW", "FCA", "FAS", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DPU", "DDP"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _ShipmentFields(_Strict):
    product_description: str | None = Field(default=None, max_length=4000)
    hs_code: str | None = Field(default=None, pattern=r"^[0-9]{4}(\.?[0-9]{2}){0,3}$")
    origin_country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    port_of_loading: str | None = Field(default=None, max_length=120)
    port_of_discharge: str | None = Field(default=None, max_length=120)
    destination: str | None = Field(default=None, max_length=200)
    incoterms: str | None = None
    estimated_departure: date | None = None
    actual_departure: date | None = None
    estimated_arrival: date | None = None
    actual_arrival: date | None = None

    @field_validator("incoterms")
    @classmethod
    def _incoterm(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        value = value.upper()
        if value not in INCOTERMS:
            raise ValueError("Use an Incoterms 2020 rule, for example FOB or CIF.")
        return value


class PartyIn(_Strict):
    role: PartyRole
    name: str = Field(min_length=1, max_length=200)
    address: str | None = Field(default=None, max_length=2000)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=40)


class CreateShipmentRequest(_ShipmentFields):
    title: str = Field(min_length=1, max_length=200)
    parties: list[PartyIn] = Field(default_factory=list, max_length=20)


class UpdateShipmentRequest(_ShipmentFields):
    title: str | None = Field(default=None, min_length=1, max_length=200)


class ChangeStatusRequest(_Strict):
    status: ShipmentStatus
    note: str | None = Field(default=None, max_length=2000)
    occurred_at: datetime | None = None


class UpdateMilestoneRequest(_Strict):
    status: MilestoneStatus
    note: str | None = Field(default=None, max_length=2000)
    responsible_party: str | None = Field(default=None, max_length=200)


class PartyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: PartyRole
    name: str
    linked_company_id: uuid.UUID | None
    address: str | None
    contact_email: str | None
    contact_phone: str | None


class MilestoneOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    stage: TimelineStage
    position: int
    status: MilestoneStatus
    completed_at: datetime | None
    note: str | None
    responsible_party: str | None
    updated_at: datetime
    editable_by_importer: bool


class TimelineOut(BaseModel):
    shipment_id: uuid.UUID
    current_stage: TimelineStage | None
    stages: list[MilestoneOut]


class ShipmentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    title: str
    status: ShipmentStatus
    destination: str | None
    port_of_discharge: str | None
    estimated_arrival: date | None
    is_priority: bool
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ShipmentOut(ShipmentSummary):
    product_description: str | None
    hs_code: str | None
    origin_country: str | None
    port_of_loading: str | None
    incoterms: str | None
    estimated_departure: date | None
    actual_departure: date | None
    actual_arrival: date | None
    priority_set_at: datetime | None
    parties: list[PartyOut]
    timeline: TimelineOut


class StatusEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    from_status: ShipmentStatus | None
    to_status: ShipmentStatus
    note: str | None
    source: EventSource
    occurred_at: datetime
    recorded_at: datetime


class MilestoneEventOut(BaseModel):
    id: uuid.UUID
    stage: TimelineStage
    from_status: MilestoneStatus | None
    to_status: MilestoneStatus
    note: str | None
    source: EventSource
    occurred_at: datetime


class ActivityOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    occurred_at: datetime
    event_type: str
    description: str
    shipment_id: uuid.UUID | None
    shipment_reference: str | None = None
    actor_label: str
    target_type: str | None
    target_id: uuid.UUID | None
