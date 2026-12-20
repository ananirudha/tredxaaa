"""Business registration: one application per business user, its documents and payments."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, utcnow
from app.models.enums import (
    ApplicationStatus,
    DocumentKind,
    PaymentMethod,
    PaymentPurpose,
    PaymentStatus,
    ReviewDecision,
    Role,
)

# Application references (TRX-<year>-<000001>) come from this sequence, never from max()+1.
application_reference_seq = Sequence("application_reference_seq", metadata=Base.metadata)


class BusinessApplication(TimestampMixin, Base):
    __tablename__ = "business_applications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    reference: Mapped[str | None] = mapped_column(String(32), unique=True)
    account_type: Mapped[Role] = mapped_column(Enum(Role, name="user_role", create_type=False))
    status: Mapped[ApplicationStatus] = mapped_column(
        Enum(ApplicationStatus, name="application_status"),
        default=ApplicationStatus.DRAFT,
        server_default=ApplicationStatus.DRAFT.value,
        index=True,
    )

    # Step 2 - personal
    contact_name: Mapped[str | None] = mapped_column(String(200))
    contact_email: Mapped[str | None] = mapped_column(CITEXT)
    contact_phone: Mapped[str | None] = mapped_column(String(20))
    designation: Mapped[str | None] = mapped_column(String(120))

    # Step 3 - business (for C&F agents: agency name / registered business name)
    company_name: Mapped[str | None] = mapped_column(String(200))
    business_type: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(500))
    district: Mapped[str | None] = mapped_column(String(100))
    city: Mapped[str | None] = mapped_column(String(100))
    country: Mapped[str | None] = mapped_column(String(100))
    business_phone: Mapped[str | None] = mapped_column(String(20))
    website: Mapped[str | None] = mapped_column(String(300))

    # Step 4 - legal (IRC / ERC / C&F licence)
    licence_number: Mapped[str | None] = mapped_column(String(64), index=True)
    licence_registration_date: Mapped[date | None]
    licence_issue_date: Mapped[date | None]
    licence_expiry_date: Mapped[date | None]
    issuing_authority: Mapped[str | None] = mapped_column(String(200))
    customs_station: Mapped[str | None] = mapped_column(String(200))
    trade_licence_number: Mapped[str | None] = mapped_column(String(64))
    etin_number: Mapped[str | None] = mapped_column(String(12), index=True)
    bin_vat_number: Mapped[str | None] = mapped_column(String(13))

    # Review
    submitted_at: Mapped[datetime | None]
    resubmitted_at: Mapped[datetime | None]
    reviewed_at: Mapped[datetime | None]
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    review_note: Mapped[str | None] = mapped_column(String(1000))

    documents: Mapped[list["ApplicationDocument"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationDocument.uploaded_at",
        lazy="selectin",
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="Payment.created_at",
        lazy="selectin",
    )


class ApplicationReview(Base):
    """Append-only decision history. The application keeps the latest decision as well."""

    __tablename__ = "application_reviews"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("business_applications.id", ondelete="CASCADE"), index=True
    )
    decision: Mapped[ReviewDecision] = mapped_column(Enum(ReviewDecision, name="review_decision"))
    note: Mapped[str | None] = mapped_column(String(2000))
    requested_documents: Mapped[list[str] | None] = mapped_column(JSONB)
    requested_steps: Mapped[list[int] | None] = mapped_column(JSONB)
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), default=utcnow, index=True
    )


class ApplicationDocument(Base):
    __tablename__ = "application_documents"
    __table_args__ = (
        UniqueConstraint(
            "application_id", "kind", name="uq_application_documents_application_id_kind"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("business_applications.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[DocumentKind] = mapped_column(Enum(DocumentKind, name="document_kind"))
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    uploaded_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)

    application: Mapped[BusinessApplication] = relationship(back_populates="documents")


PAYMENT_ONE_TARGET = (
    "(purpose = 'REGISTRATION' AND application_id IS NOT NULL"
    " AND human_review_request_id IS NULL AND submission_id IS NULL"
    " AND human_check_submission_id IS NULL)"
    " OR (purpose = 'HUMAN_REVIEW' AND human_review_request_id IS NOT NULL"
    " AND application_id IS NULL AND submission_id IS NULL"
    " AND human_check_submission_id IS NULL)"
    " OR (purpose = 'RENEWAL' AND submission_id IS NOT NULL"
    " AND application_id IS NULL AND human_review_request_id IS NULL"
    " AND human_check_submission_id IS NULL)"
    " OR (purpose = 'HUMAN_CHECK' AND human_check_submission_id IS NOT NULL"
    " AND application_id IS NULL AND human_review_request_id IS NULL"
    " AND submission_id IS NULL)"
)


class Payment(TimestampMixin, Base):
    __tablename__ = "payments"
    __table_args__ = (
        Index(
            "uq_payments_one_succeeded_per_application",
            "application_id",
            unique=True,
            postgresql_where=text("status = 'SUCCEEDED'"),
        ),
        Index(
            "uq_payments_one_succeeded_per_human_review",
            "human_review_request_id",
            unique=True,
            postgresql_where=text("status = 'SUCCEEDED'"),
        ),
        UniqueConstraint(
            "application_id",
            "idempotency_key",
            name="uq_payments_application_id_idempotency_key",
        ),
        Index(
            "uq_payments_one_succeeded_per_submission",
            "submission_id",
            unique=True,
            postgresql_where=text("status = 'SUCCEEDED'"),
        ),
        Index(
            "uq_payments_one_succeeded_per_human_check",
            "human_check_submission_id",
            unique=True,
            postgresql_where=text("status = 'SUCCEEDED'"),
        ),
        CheckConstraint(
            PAYMENT_ONE_TARGET,
            name="one_target",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    purpose: Mapped[PaymentPurpose] = mapped_column(
        Enum(PaymentPurpose, name="payment_purpose"),
        default=PaymentPurpose.REGISTRATION,
        server_default=PaymentPurpose.REGISTRATION.value,
        index=True,
    )
    application_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("business_applications.id", ondelete="CASCADE"), index=True
    )
    human_review_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("human_review_requests.id", ondelete="RESTRICT"), index=True
    )
    submission_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("business_document_submissions.id", ondelete="RESTRICT"), index=True
    )
    human_check_submission_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("human_check_submissions.id", ondelete="RESTRICT"), index=True
    )
    payer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    # True when taken by the mock provider: no money moved, never counted as revenue.
    is_test: Mapped[bool] = mapped_column(default=False, server_default="false")
    method: Mapped[PaymentMethod] = mapped_column(Enum(PaymentMethod, name="payment_method"))
    status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus, name="payment_status"), default=PaymentStatus.PENDING
    )
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # poisha: 1,000 BDT = 100000
    currency: Mapped[str] = mapped_column(CHAR(3), default="BDT", server_default="BDT")
    provider: Mapped[str] = mapped_column(String(32))
    provider_ref: Mapped[str | None] = mapped_column(String(128))
    failure_reason: Mapped[str | None] = mapped_column(String(300))
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    paid_at: Mapped[datetime | None]

    application: Mapped[BusinessApplication | None] = relationship(back_populates="payments")
