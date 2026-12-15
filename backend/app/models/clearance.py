"""Customs clearance of a shipment, tracked as a case with six ordered steps.

The C&F agent is not on Tradexa yet, so the importer's team records what their agent reports.
Only the release order completes the C&F clearance timeline stage; AI checks never do.
"""

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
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
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPk, utcnow


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, native_enum=False, length=40, validate_strings=True)


class ClearanceStatus(enum.StrEnum):
    IN_PROGRESS = "IN_PROGRESS"
    RELEASED = "RELEASED"
    CANCELLED = "CANCELLED"


class ClearanceStepKey(enum.StrEnum):
    DOCUMENTS_REVIEWED = "DOCUMENTS_REVIEWED"
    BILL_OF_ENTRY_SUBMITTED = "BILL_OF_ENTRY_SUBMITTED"
    ASSESSMENT_RECEIVED = "ASSESSMENT_RECEIVED"
    DUTY_PAID = "DUTY_PAID"
    PHYSICAL_INSPECTION = "PHYSICAL_INSPECTION"
    RELEASE_ORDER_ISSUED = "RELEASE_ORDER_ISSUED"


CLEARANCE_STEP_ORDER: tuple[ClearanceStepKey, ...] = tuple(ClearanceStepKey)


class ClearanceStepStatus(enum.StrEnum):
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class ClearanceCase(UUIDPk, Timestamps, Base):
    __tablename__ = "clearance_cases"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    reference: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[ClearanceStatus] = mapped_column(
        _enum(ClearanceStatus, "clearance_status"), nullable=False, default=ClearanceStatus.IN_PROGRESS
    )
    # The C&F agent as the importer names them; linked to a Tradexa company in a later phase.
    agent_name: Mapped[str] = mapped_column(String(200), nullable=False)
    agent_contact_name: Mapped[str | None] = mapped_column(String(200))
    agent_email: Mapped[str | None] = mapped_column(String(320))
    agent_phone: Mapped[str | None] = mapped_column(String(40))
    agent_license_number: Mapped[str | None] = mapped_column(String(80))
    customs_station: Mapped[str | None] = mapped_column(String(120))
    bill_of_entry_number: Mapped[str | None] = mapped_column(String(80))
    bill_of_entry_date: Mapped[date | None] = mapped_column(Date)
    # Duty and taxes the customs assessment asked for, in poisha (BDT minor units).
    assessed_duty_minor: Mapped[int | None] = mapped_column(BigInteger)
    duty_payment_reference: Mapped[str | None] = mapped_column(String(80))
    duty_paid_on: Mapped[date | None] = mapped_column(Date)
    release_order_number: Mapped[str | None] = mapped_column(String(80))
    released_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    steps: Mapped[list["ClearanceStep"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="ClearanceStep.position"
    )

    __table_args__ = (
        UniqueConstraint("company_id", "reference", name="uq_clearance_cases_company_reference"),
        Index("ix_clearance_cases_company_status", "company_id", "status"),
        # One clearance at a time per shipment; a cancelled one can be followed by a new one.
        Index(
            "uq_clearance_cases_active_shipment",
            "shipment_id",
            unique=True,
            postgresql_where=text("status <> 'CANCELLED'"),
        ),
    )


class ClearanceStep(UUIDPk, Timestamps, Base):
    __tablename__ = "clearance_steps"

    case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clearance_cases.id", ondelete="CASCADE"), nullable=False
    )
    key: Mapped[ClearanceStepKey] = mapped_column(
        _enum(ClearanceStepKey, "clearance_step_key"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ClearanceStepStatus] = mapped_column(
        _enum(ClearanceStepStatus, "clearance_step_status"),
        nullable=False,
        default=ClearanceStepStatus.PENDING,
    )
    note: Mapped[str | None] = mapped_column(Text)
    completed_on: Mapped[date | None] = mapped_column(Date)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    case: Mapped[ClearanceCase] = relationship(back_populates="steps")

    __table_args__ = (UniqueConstraint("case_id", "key", name="uq_clearance_steps_key"),)


class ClearanceStepEvent(UUIDPk, Base):
    __tablename__ = "clearance_step_events"

    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("clearance_steps.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[ClearanceStepStatus | None] = mapped_column(
        _enum(ClearanceStepStatus, "clearance_step_status")
    )
    to_status: Mapped[ClearanceStepStatus] = mapped_column(
        _enum(ClearanceStepStatus, "clearance_step_status"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )
