"""The importer's own address book of exporters and C&F agents.

Each company keeps its own list; nothing is shared between companies and nothing is pre-filled.
Orders and clearances still store the names as typed, so a saved partner is matched to them by
name (ignoring case) to show how often the company has worked with them.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk


class PartnerKind(enum.StrEnum):
    EXPORTER = "EXPORTER"
    CNF_AGENT = "CNF_AGENT"


class TradePartner(UUIDPk, Timestamps, Base):
    __tablename__ = "trade_partners"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[PartnerKind] = mapped_column(
        Enum(PartnerKind, name="partner_kind", native_enum=False, length=20, validate_strings=True),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    country: Mapped[str | None] = mapped_column(String(2))
    location: Mapped[str | None] = mapped_column(String(120))
    contact_name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(40))
    # C&F agents: the customs licence number and the stations they work at.
    license_number: Mapped[str | None] = mapped_column(String(80))
    customs_stations: Mapped[str | None] = mapped_column(String(200))
    # Exporters: products they supply. Agents: cargo or services they handle.
    specialties: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    preferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )

    __table_args__ = (
        Index("ix_trade_partners_company_kind", "company_id", "kind"),
        # One active entry per name and kind in a company.
        Index(
            "uq_trade_partners_active_name",
            "company_id",
            "kind",
            func.lower(name),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )
