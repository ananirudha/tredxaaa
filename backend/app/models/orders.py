"""Import requests (what the importer wants to buy) and orders (what they agreed with an exporter).

Exporters are not on Tradexa yet, so an order names its exporter as free text. An order can create
the shipment that tracks it; the shipment then links back to the order.
"""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, native_enum=False, length=40, validate_strings=True)


class ImportRequestStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    OPEN = "OPEN"  # looking for an exporter
    ORDERED = "ORDERED"  # an order was placed from it
    CLOSED = "CLOSED"  # no longer needed
    CANCELLED = "CANCELLED"


class OrderStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    CONFIRMED = "CONFIRMED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ImportRequest(UUIDPk, Timestamps, Base):
    __tablename__ = "import_requests"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    reference: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    product_description: Mapped[str | None] = mapped_column(Text)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    quantity_unit: Mapped[str | None] = mapped_column(String(20))
    target_price_note: Mapped[str | None] = mapped_column(String(200))
    preferred_origin_country: Mapped[str | None] = mapped_column(String(2))
    incoterms: Mapped[str | None] = mapped_column(String(10))
    port_of_discharge: Mapped[str | None] = mapped_column(String(120))
    target_delivery_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ImportRequestStatus] = mapped_column(
        _enum(ImportRequestStatus, "import_request_status"), nullable=False, default=ImportRequestStatus.DRAFT
    )
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_reason: Mapped[str | None] = mapped_column(String(300))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        UniqueConstraint("company_id", "reference", name="uq_import_requests_company_reference"),
        Index("ix_import_requests_company_status", "company_id", "status"),
    )


class Order(UUIDPk, Timestamps, Base):
    __tablename__ = "orders"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    reference: Mapped[str] = mapped_column(String(32), nullable=False)
    import_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("import_requests.id", ondelete="SET NULL")
    )
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="SET NULL"), unique=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    exporter_name: Mapped[str | None] = mapped_column(String(200))
    exporter_country: Mapped[str | None] = mapped_column(String(2))
    exporter_contact_email: Mapped[str | None] = mapped_column(String(320))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    quantity_unit: Mapped[str | None] = mapped_column(String(20))
    total_amount_minor: Mapped[int | None] = mapped_column(Integer)
    currency: Mapped[str | None] = mapped_column(String(3))
    incoterms: Mapped[str | None] = mapped_column(String(10))
    payment_terms: Mapped[str | None] = mapped_column(String(200))
    proforma_number: Mapped[str | None] = mapped_column(String(80))
    port_of_loading: Mapped[str | None] = mapped_column(String(120))
    port_of_discharge: Mapped[str | None] = mapped_column(String(120))
    order_date: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[OrderStatus] = mapped_column(
        _enum(OrderStatus, "order_status"), nullable=False, default=OrderStatus.DRAFT
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        UniqueConstraint("company_id", "reference", name="uq_orders_company_reference"),
        Index("ix_orders_company_status", "company_id", "status"),
    )
