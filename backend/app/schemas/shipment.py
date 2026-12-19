"""Shipment tracking schemas. Milestones travel as the labels the screens show (mapped in
app.schemas.common). Clients can never send a source or a verified flag: StrictModel refuses
unknown fields, and the server derives the source from the caller's role."""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from app.models import ImportRequestStatus
from app.schemas.common import StrictModel

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
RefText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
_CONTAINER = re.compile(r"^[A-Z0-9]{4,20}$")


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


class ShipmentIn(StrictModel):
    """Shipment details, set by the confirmed exporter. Every field is optional; send the full
    set each time (empty clears a value)."""

    carrier: ShortText | None = None
    bill_of_lading_number: RefText | None = None
    vessel_name: ShortText | None = None
    voyage_number: RefText | None = None
    container_numbers: list[str] = Field(default_factory=list, max_length=50)
    port_of_loading: ShortText | None = None
    port_of_discharge: ShortText | None = None
    etd: datetime | None = None
    atd: datetime | None = None
    eta: datetime | None = None
    ata: datetime | None = None

    @field_validator(
        "carrier",
        "bill_of_lading_number",
        "vessel_name",
        "voyage_number",
        "port_of_loading",
        "port_of_discharge",
        mode="before",
    )
    @classmethod
    def _blank(cls, value: Any) -> Any:
        return _blank_to_none(value)

    @field_validator("container_numbers")
    @classmethod
    def _containers(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in values:
            number = re.sub(r"[\s-]", "", raw).upper()
            if not number:
                continue
            if not _CONTAINER.match(number):
                raise ValueError(f"“{raw}” is not a container number (letters and digits only).")
            if number not in cleaned:
                cleaned.append(number)
        return cleaned

    @model_validator(mode="after")
    def _dates(self) -> "ShipmentIn":
        for name in ("etd", "atd", "eta", "ata"):
            value = getattr(self, name)
            if value is not None and value.tzinfo is None:
                raise ValueError(f"{name.upper()} must include a time zone.")
        now = datetime.now(UTC) + timedelta(minutes=5)
        if self.atd and self.atd > now:
            raise ValueError("The actual departure (ATD) can't be in the future.")
        if self.ata and self.ata > now:
            raise ValueError("The actual arrival (ATA) can't be in the future.")
        if self.ata and not self.atd:
            raise ValueError("Enter the actual departure (ATD) before the actual arrival.")
        if self.atd and self.ata and self.ata < self.atd:
            raise ValueError("The actual arrival (ATA) can't be before the departure (ATD).")
        if self.etd and self.eta and self.eta < self.etd:
            raise ValueError("The estimated arrival (ETA) can't be before the ETD.")
        return self


class ShipmentEventIn(StrictModel):
    milestone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=60)]
    occurred_at: datetime
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    document_id: uuid.UUID | None = None

    @field_validator("occurred_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("The time must include a time zone.")
        return value


class ShipmentOut(BaseModel):
    id: uuid.UUID
    carrier: str | None
    bill_of_lading_number: str | None
    vessel_name: str | None
    voyage_number: str | None
    container_numbers: list[str]
    port_of_loading: str | None
    port_of_discharge: str | None
    etd: datetime | None
    atd: datetime | None
    eta: datetime | None
    ata: datetime | None
    created_at: datetime
    updated_at: datetime


class ShipmentRequestOut(BaseModel):
    """The import request a shipment belongs to (the platform's order)."""

    id: uuid.UUID
    reference: str
    title: str
    hs_code: str | None
    origin_country: str
    port_of_entry: str
    importer_company: str
    exporter_company: str | None
    exporter_confirmed: bool
    status: ImportRequestStatus


class ShipmentAgentOut(BaseModel):
    assignment_id: uuid.UUID
    agent_id: uuid.UUID
    company: str
    status: str
    customs_station: str | None
    city: str | None
    district: str | None
    licence_valid: bool | None
    accepted_at: datetime | None


class TimelineDocumentOut(BaseModel):
    id: uuid.UUID
    label: str


class ShipmentTimelineItem(BaseModel):
    id: uuid.UUID
    at: datetime
    kind: str  # "shipment_event" or "clearance"
    milestone: str  # code: a ShipmentMilestone, or CUSTOMS_CLEARANCE for clearance stages
    title: str
    note: str | None
    reporter: str | None
    reported_by_label: str
    source: str | None
    verified: bool
    document: TimelineDocumentOut | None = None


class TrackingSourceOut(BaseModel):
    connected: bool
    provider: str | None
    message: str


class ShipmentPermissions(BaseModel):
    can_edit_details: bool
    milestones: list[str]  # labels the caller may report


class ShipmentDetailOut(BaseModel):
    request: ShipmentRequestOut
    shipment: ShipmentOut | None
    agent: ShipmentAgentOut | None
    timeline: list[ShipmentTimelineItem]
    tracking: TrackingSourceOut
    permissions: ShipmentPermissions
    viewer_role: str


class ShipmentSummaryOut(BaseModel):
    request: ShipmentRequestOut
    shipment: ShipmentOut | None
    latest_milestone: str | None
    latest_at: datetime | None
    agent_company: str | None
