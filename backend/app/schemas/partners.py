import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models import PartnerKind


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _PartnerFields(_Strict):
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$", description="ISO country code.")
    location: str | None = Field(default=None, max_length=120, description="City, region or port.")
    contact_name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    license_number: str | None = Field(default=None, max_length=80, description="C&F agents only.")
    customs_stations: str | None = Field(default=None, max_length=200, description="C&F agents only.")
    specialties: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=4000)
    preferred: bool | None = None


class CreatePartner(_PartnerFields):
    kind: PartnerKind
    name: str = Field(min_length=1, max_length=200)


class UpdatePartner(_PartnerFields):
    name: str | None = Field(default=None, min_length=1, max_length=200)


class PartnerUsage(BaseModel):
    orders: int = Field(description="Orders with this exporter's name, cancelled ones left out.")
    active_orders: int
    clearances: int = Field(description="Clearances with this agent's name, cancelled ones left out.")
    open_clearances: int
    last_used_at: datetime | None


class PartnerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: PartnerKind
    name: str
    country: str | None
    location: str | None
    contact_name: str | None
    email: str | None
    phone: str | None
    license_number: str | None
    customs_stations: str | None
    specialties: str | None
    notes: str | None
    preferred: bool
    archived_at: datetime | None
    created_at: datetime
    usage: PartnerUsage | None = None


class PartnerHistoryItem(BaseModel):
    type: str = Field(description='"order" or "clearance".')
    id: uuid.UUID
    reference: str
    title: str
    status: str
    at: datetime


class PartnerDetail(PartnerOut):
    history: list[PartnerHistoryItem]


class PartnerSuggestion(BaseModel):
    kind: PartnerKind
    name: str
    country: str | None = None
    contact_name: str | None = None
    email: str | None = None
    phone: str | None = None
    license_number: str | None = None
    customs_stations: str | None = None
    times_used: int
    last_used_at: datetime
