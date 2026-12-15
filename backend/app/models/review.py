"""Paid human review of a shipment's documents by the configured C&F review partner.

The review partner, the prices and the payment instructions are configured by the operator
(see ``tradexa review-settings``); nothing about the partner is hard-coded. Payment is recorded
by a platform administrator until a payment provider is connected, so requests start as
PAYMENT_PENDING. A reviewer reaches documents only through an active ReviewAccessGrant, and
only the document versions pinned to that request.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, Timestamps, UUIDPk, utcnow


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(cls, name=name, native_enum=False, length=40, validate_strings=True)


class ReviewStatus(enum.StrEnum):
    PAYMENT_PENDING = "PAYMENT_PENDING"
    SUBMITTED = "SUBMITTED"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ReviewScope(enum.StrEnum):
    DOCUMENTS = "DOCUMENTS"  # priced per document
    FULL_SET = "FULL_SET"  # every current document of the shipment, one price


class ReviewOutcome(enum.StrEnum):
    NO_ISSUES = "NO_ISSUES"
    ISSUES_FOUND = "ISSUES_FOUND"


class ReviewItemKind(enum.StrEnum):
    DOCUMENT = "DOCUMENT"
    FINDING = "FINDING"


class ReviewDecision(enum.StrEnum):
    OK = "OK"  # document looks right
    PROBLEM = "PROBLEM"  # document or finding is a real problem
    ACCEPTABLE = "ACCEPTABLE"  # finding is a difference the reviewer accepts


class ReviewSettings(Base):
    """One row (id = 1). Empty until the operator configures the partner and prices."""

    __tablename__ = "review_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    partner_company_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="SET NULL")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="BDT")
    # Minor units (paisa for BDT). Null means that option is not offered.
    price_per_document_minor: Mapped[int | None] = mapped_column(Integer)
    price_full_set_minor: Mapped[int | None] = mapped_column(Integer)
    payment_instructions: Mapped[str | None] = mapped_column(Text)
    turnaround_note: Mapped[str | None] = mapped_column(String(200))
    access_days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ReviewRequest(UUIDPk, Timestamps, Base):
    __tablename__ = "review_requests"

    company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    shipment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False
    )
    reference: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[ReviewScope] = mapped_column(_enum(ReviewScope, "review_scope"), nullable=False)
    status: Mapped[ReviewStatus] = mapped_column(
        _enum(ReviewStatus, "review_status"), nullable=False, default=ReviewStatus.PAYMENT_PENDING
    )
    reviewer_company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    importer_note: Mapped[str | None] = mapped_column(Text)
    share_consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    payment_reference: Mapped[str | None] = mapped_column(String(120))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    payment_confirmed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(300))
    outcome: Mapped[ReviewOutcome | None] = mapped_column(_enum(ReviewOutcome, "review_outcome"))
    summary: Mapped[str | None] = mapped_column(Text)

    documents: Mapped[list["ReviewRequestDocument"]] = relationship(
        cascade="all, delete-orphan", order_by="ReviewRequestDocument.position"
    )
    items: Mapped[list["ReviewItem"]] = relationship(
        cascade="all, delete-orphan", order_by="ReviewItem.position"
    )

    __table_args__ = (
        UniqueConstraint("company_id", "reference", name="uq_review_requests_company_reference"),
        Index("ix_review_requests_company_shipment", "company_id", "shipment_id"),
        Index("ix_review_requests_reviewer_status", "reviewer_company_id", "status"),
    )


class ReviewRequestDocument(UUIDPk, Base):
    """A document version pinned to a request. The reviewer sees exactly these versions."""

    __tablename__ = "review_request_documents"

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ReviewItem(UUIDPk, Base):
    """The reviewer's verdict on one document or one check result."""

    __tablename__ = "review_items"

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kind: Mapped[ReviewItemKind] = mapped_column(_enum(ReviewItemKind, "review_item_kind"), nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id", ondelete="SET NULL")
    )
    finding_fingerprint: Mapped[str | None] = mapped_column(String(64))
    check_code: Mapped[str | None] = mapped_column(String(60))
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    decision: Mapped[ReviewDecision] = mapped_column(_enum(ReviewDecision, "review_decision"), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)


class ReviewAccessGrant(UUIDPk, Base):
    """Lets the reviewer company open the request's pinned documents until it expires or is revoked."""

    __tablename__ = "review_access_grants"

    request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("review_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reviewer_company_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(60))
