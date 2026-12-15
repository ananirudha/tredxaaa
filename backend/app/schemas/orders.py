import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models import ImportRequestStatus, OrderStatus
from app.schemas.shipments import INCOTERMS

HS_PATTERN = r"^[0-9]{4}(\.?[0-9]{2}){0,3}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _incoterm(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    value = value.upper()
    if value not in INCOTERMS:
        raise ValueError("Use an Incoterms 2020 rule, for example FOB or CIF.")
    return value


class _RequestFields(_Strict):
    product_description: str | None = Field(default=None, max_length=4000)
    hs_code: str | None = Field(default=None, pattern=HS_PATTERN)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=3)
    quantity_unit: str | None = Field(default=None, max_length=20)
    target_price_note: str | None = Field(default=None, max_length=200)
    preferred_origin_country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    incoterms: str | None = None
    port_of_discharge: str | None = Field(default=None, max_length=120)
    target_delivery_date: date | None = None
    notes: str | None = Field(default=None, max_length=4000)

    _check_incoterms = field_validator("incoterms")(lambda cls, v: _incoterm(v))


class CreateImportRequest(_RequestFields):
    title: str = Field(min_length=1, max_length=200)
    open: bool = Field(default=False, description="Open it straight away instead of saving a draft.")


class UpdateImportRequest(_RequestFields):
    title: str | None = Field(default=None, min_length=1, max_length=200)


class CloseImportRequest(_Strict):
    status: Literal["CLOSED", "CANCELLED"] = "CLOSED"
    reason: str | None = Field(default=None, max_length=300)


class ImportRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    reference: str
    title: str
    product_description: str | None
    hs_code: str | None
    quantity: Decimal | None
    quantity_unit: str | None
    target_price_note: str | None
    preferred_origin_country: str | None
    incoterms: str | None
    port_of_discharge: str | None
    target_delivery_date: date | None
    notes: str | None
    status: ImportRequestStatus
    opened_at: datetime | None
    closed_at: datetime | None
    close_reason: str | None
    created_at: datetime
    updated_at: datetime
    order_ids: list[uuid.UUID] = []


class _OrderFields(_Strict):
    hs_code: str | None = Field(default=None, pattern=HS_PATTERN)
    exporter_name: str | None = Field(default=None, max_length=200)
    exporter_country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    exporter_contact_email: EmailStr | None = None
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=18, decimal_places=3)
    quantity_unit: str | None = Field(default=None, max_length=20)
    total_amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    incoterms: str | None = None
    payment_terms: str | None = Field(default=None, max_length=200)
    proforma_number: str | None = Field(default=None, max_length=80)
    port_of_loading: str | None = Field(default=None, max_length=120)
    port_of_discharge: str | None = Field(default=None, max_length=120)
    order_date: date | None = None
    notes: str | None = Field(default=None, max_length=4000)

    _check_incoterms = field_validator("incoterms")(lambda cls, v: _incoterm(v))


class CreateOrder(_OrderFields):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    import_request_id: uuid.UUID | None = None


class UpdateOrder(_OrderFields):
    title: str | None = Field(default=None, min_length=1, max_length=200)


class ConfirmOrder(_Strict):
    create_shipment: bool = True
    estimated_arrival: date | None = None


class CreateShipmentFromOrder(_Strict):
    estimated_arrival: date | None = None


class CancelOrder(_Strict):
    reason: str | None = Field(default=None, max_length=300)


class OrderOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    hs_code: str | None
    exporter_name: str | None
    exporter_country: str | None
    exporter_contact_email: str | None
    quantity: Decimal | None
    quantity_unit: str | None
    total_amount: Decimal | None
    currency: str | None
    incoterms: str | None
    payment_terms: str | None
    proforma_number: str | None
    port_of_loading: str | None
    port_of_discharge: str | None
    order_date: date | None
    notes: str | None
    status: OrderStatus
    confirmed_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    updated_at: datetime
    import_request_id: uuid.UUID | None
    import_request_reference: str | None
    shipment_id: uuid.UUID | None
    shipment_reference: str | None
