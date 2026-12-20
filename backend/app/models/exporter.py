"""The exporter's catalogue and the trade requests (proposals) exporters send to importers.

Accepting a trade request creates an ordinary import request owned by the importer with the
exporter already confirmed, so shipments, messages, C&F and documents reuse that workflow.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    Enum,
    ForeignKey,
    Index,
    Numeric,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.enums import ProductStatus, TradeRequestStatus

product_reference_seq = Sequence("product_reference_seq", metadata=Base.metadata)
trade_request_reference_seq = Sequence("trade_request_reference_seq", metadata=Base.metadata)


class ExporterProduct(TimestampMixin, Base):
    __tablename__ = "exporter_products"
    __table_args__ = (Index("ix_exporter_products_discovery", "status", "category"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True)
    exporter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    # [{"name": "Count", "value": "30s Ne"}, ...]
    specifications: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    hs_code: Mapped[str | None] = mapped_column(String(10), index=True)
    unit: Mapped[str] = mapped_column(String(20))
    available_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(CHAR(3), default="USD", server_default="USD")
    min_order_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    origin_country: Mapped[str] = mapped_column(String(100))
    image_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    image_content_type: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[ProductStatus] = mapped_column(
        Enum(ProductStatus, name="product_status"),
        default=ProductStatus.ACTIVE,
        server_default=ProductStatus.ACTIVE.value,
    )
    archived_at: Mapped[datetime | None]


class TradeRequest(TimestampMixin, Base):
    __tablename__ = "trade_requests"
    __table_args__ = (
        Index("ix_trade_requests_exporter", "exporter_id", "status"),
        Index("ix_trade_requests_importer", "importer_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True)
    exporter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    exporter_company: Mapped[str] = mapped_column(String(200))
    importer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    importer_company: Mapped[str] = mapped_column(String(200))
    status: Mapped[TradeRequestStatus] = mapped_column(
        Enum(TradeRequestStatus, name="trade_request_status"),
        default=TradeRequestStatus.PENDING,
        server_default=TradeRequestStatus.PENDING.value,
    )
    currency: Mapped[str] = mapped_column(CHAR(3))
    message: Mapped[str] = mapped_column(String(2000), default="", server_default="")
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    rejection_reason: Mapped[str | None] = mapped_column(String(1000))
    cancelled_at: Mapped[datetime | None]
    # The confirmed order created on acceptance.
    import_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_requests.id", ondelete="SET NULL"), unique=True
    )


class TradeRequestItem(Base):
    """A proposed product line; name, category and unit are snapshots of the product."""

    __tablename__ = "trade_request_items"
    __table_args__ = (
        UniqueConstraint("trade_request_id", "product_id", name="uq_trade_request_items_product"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    trade_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_requests.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("exporter_products.id", ondelete="RESTRICT"), index=True
    )
    product_name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40))
    hs_code: Mapped[str | None] = mapped_column(String(10))
    unit: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
