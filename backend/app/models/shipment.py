"""Shipments and their append-only event history.

One shipment per import request (the platform's "order"): enforced by a unique key.
Customs clearance is not copied here: the timeline reads clearance_status_updates directly.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, Enum, ForeignKey, Index, String, Uuid, false, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, utcnow
from app.models.enums import ShipmentEventSource, ShipmentMilestone


class Shipment(TimestampMixin, Base):
    __tablename__ = "shipments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), unique=True
    )
    carrier: Mapped[str | None] = mapped_column(String(200))
    bill_of_lading_number: Mapped[str | None] = mapped_column(String(100))
    vessel_name: Mapped[str | None] = mapped_column(String(200))
    voyage_number: Mapped[str | None] = mapped_column(String(100))
    container_numbers: Mapped[list[str]] = mapped_column(
        ARRAY(String(20)), default=list, server_default="{}"
    )
    port_of_loading: Mapped[str | None] = mapped_column(String(200))
    port_of_discharge: Mapped[str | None] = mapped_column(String(200))
    etd: Mapped[datetime | None]
    atd: Mapped[datetime | None]
    eta: Mapped[datetime | None]
    ata: Mapped[datetime | None]
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class ShipmentEvent(Base):
    """Append-only (a database trigger refuses UPDATE and DELETE)."""

    __tablename__ = "shipment_events"
    __table_args__ = (Index("ix_shipment_events_timeline", "shipment_id", "occurred_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shipments.id", ondelete="CASCADE"), index=True
    )
    milestone: Mapped[ShipmentMilestone] = mapped_column(
        Enum(ShipmentMilestone, name="shipment_milestone")
    )
    occurred_at: Mapped[datetime]
    note: Mapped[str | None] = mapped_column(String(2000))
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trade_documents.id", ondelete="SET NULL")
    )
    source: Mapped[ShipmentEventSource] = mapped_column(
        Enum(ShipmentEventSource, name="shipment_event_source")
    )
    reported_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # Snapshot, so history stays readable if the account changes.
    reporter_company: Mapped[str] = mapped_column(String(200))
    verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
