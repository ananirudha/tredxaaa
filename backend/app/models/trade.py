"""Shipments, the parties on them, the 6-stage trade timeline and the activity feed.

Every row belongs to the importer company in ``company_id``. Timeline stages change only through
recorded events (a person's update or a workflow), never from a stored progress percentage.
"""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPk, utcnow


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, native_enum=False, length=40, validate_strings=True)


class ShipmentStatus(enum.StrEnum):
    PLANNED = "PLANNED"
    BOOKED = "BOOKED"
    IN_TRANSIT = "IN_TRANSIT"
    ARRIVED = "ARRIVED"
    CLEARANCE_IN_PROGRESS = "CLEARANCE_IN_PROGRESS"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class TimelineStage(enum.StrEnum):
    REQUEST_CREATED = "REQUEST_CREATED"
    EXPORTER_MATCHED = "EXPORTER_MATCHED"
    ORDER_CONFIRMED = "ORDER_CONFIRMED"
    DOCUMENTS_REVIEW = "DOCUMENTS_REVIEW"
    CNF_CLEARANCE = "CNF_CLEARANCE"
    SHIPMENT_DELIVERY = "SHIPMENT_DELIVERY"


TIMELINE_ORDER: tuple[TimelineStage, ...] = tuple(TimelineStage)


class MilestoneStatus(enum.StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class PartyRole(enum.StrEnum):
    EXPORTER = "EXPORTER"
    IMPORTER = "IMPORTER"
    CONSIGNEE = "CONSIGNEE"
    NOTIFY_PARTY = "NOTIFY_PARTY"
    CNF_AGENT = "CNF_AGENT"
    SHIPPING_LINE = "SHIPPING_LINE"
    ISSUING_BANK = "ISSUING_BANK"
    INSURER = "INSURER"


class EventSource(enum.StrEnum):
    """Who or what recorded an event. Later phases add verified integrations."""

    USER = "USER"
    SYSTEM = "SYSTEM"
    INTEGRATION = "INTEGRATION"


class CompanyCounter(Base):
    """Per-company sequence used for readable references such as SHP-2026-00001."""

    __tablename__ = "company_counters"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Shipment(UUIDPk, Timestamps, Base):
    __tablename__ = "shipments"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    reference: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    product_description: Mapped[str | None] = mapped_column(Text)
    hs_code: Mapped[str | None] = mapped_column(String(20))
    origin_country: Mapped[str | None] = mapped_column(String(2))
    port_of_loading: Mapped[str | None] = mapped_column(String(120))
    port_of_discharge: Mapped[str | None] = mapped_column(String(120))
    destination: Mapped[str | None] = mapped_column(String(200))
    incoterms: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[ShipmentStatus] = mapped_column(
        _enum(ShipmentStatus, "shipment_status"), nullable=False, default=ShipmentStatus.PLANNED
    )
    estimated_departure: Mapped[date | None] = mapped_column(Date)
    actual_departure: Mapped[date | None] = mapped_column(Date)
    estimated_arrival: Mapped[date | None] = mapped_column(Date)
    actual_arrival: Mapped[date | None] = mapped_column(Date)
    is_priority: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    priority_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    parties: Mapped[list["ShipmentParty"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan", order_by="ShipmentParty.created_at"
    )
    milestones: Mapped[list["ShipmentMilestone"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan", order_by="ShipmentMilestone.position"
    )

    __table_args__ = (
        UniqueConstraint("company_id", "reference", name="uq_shipments_company_reference"),
        Index("ix_shipments_company_status", "company_id", "status"),
        Index("ix_shipments_company_created", "company_id", "created_at"),
    )


class ShipmentStatusEvent(UUIDPk, Base):
    __tablename__ = "shipment_status_events"

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[ShipmentStatus | None] = mapped_column(_enum(ShipmentStatus, "shipment_status"))
    to_status: Mapped[ShipmentStatus] = mapped_column(
        _enum(ShipmentStatus, "shipment_status"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[EventSource] = mapped_column(_enum(EventSource, "event_source"), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )


class ShipmentParty(UUIDPk, Timestamps, Base):
    __tablename__ = "shipment_parties"

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[PartyRole] = mapped_column(_enum(PartyRole, "party_role"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Set only when the party is a company registered on Tradexa.
    linked_company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL")
    )
    address: Mapped[str | None] = mapped_column(Text)
    contact_email: Mapped[str | None] = mapped_column(String(320))
    contact_phone: Mapped[str | None] = mapped_column(String(40))

    shipment: Mapped[Shipment] = relationship(back_populates="parties")


class ShipmentMilestone(UUIDPk, Timestamps, Base):
    __tablename__ = "shipment_milestones"

    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[TimelineStage] = mapped_column(_enum(TimelineStage, "timeline_stage"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[MilestoneStatus] = mapped_column(
        _enum(MilestoneStatus, "milestone_status"), nullable=False, default=MilestoneStatus.PENDING
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    responsible_party: Mapped[str | None] = mapped_column(String(200))
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    shipment: Mapped[Shipment] = relationship(back_populates="milestones")

    __table_args__ = (UniqueConstraint("shipment_id", "stage", name="uq_shipment_milestones_stage"),)


class ShipmentMilestoneEvent(UUIDPk, Base):
    __tablename__ = "shipment_milestone_events"

    milestone_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("shipment_milestones.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[MilestoneStatus | None] = mapped_column(_enum(MilestoneStatus, "milestone_status"))
    to_status: Mapped[MilestoneStatus] = mapped_column(
        _enum(MilestoneStatus, "milestone_status"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text)
    source: Mapped[EventSource] = mapped_column(_enum(EventSource, "event_source"), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )


class ActivityEvent(UUIDPk, Base):
    """Recent Trade Activity feed. Business events only; security events go to audit_logs."""

    __tablename__ = "activity_events"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    shipment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="SET NULL"), index=True
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    actor_label: Mapped[str] = mapped_column(String(200), nullable=False)
    target_type: Mapped[str | None] = mapped_column(String(40))
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (Index("ix_activity_events_company_time", "company_id", "occurred_at"),)
