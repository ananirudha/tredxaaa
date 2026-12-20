"""Later submissions of business-level registration documents: annual renewals and
administrator-requested re-verifications. The original registration documents in
application_documents are never replaced; each submission is a new version on record."""

import uuid
from datetime import date, datetime

from sqlalchemy import CHAR, BigInteger, Enum, ForeignKey, Index, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin
from app.models.enums import DocumentKind, SubmissionPurpose, SubmissionStatus


class BusinessDocumentSubmission(TimestampMixin, Base):
    __tablename__ = "business_document_submissions"
    __table_args__ = (
        Index(
            "uq_business_document_submissions_open",
            "user_id",
            "purpose",
            "document_kind",
            unique=True,
            postgresql_where=text("status IN ('REQUESTED', 'DRAFT', 'SUBMITTED', 'UNDER_REVIEW')"),
        ),
        Index("ix_business_document_submissions_queue", "status", "purpose"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("business_applications.id", ondelete="CASCADE"), index=True
    )
    purpose: Mapped[SubmissionPurpose] = mapped_column(
        Enum(SubmissionPurpose, name="submission_purpose")
    )
    document_kind: Mapped[DocumentKind] = mapped_column(
        Enum(DocumentKind, name="document_kind", create_type=False)
    )
    status: Mapped[SubmissionStatus] = mapped_column(
        Enum(SubmissionStatus, name="submission_status")
    )
    # Re-verification: why the administrator asked, and who asked.
    reason: Mapped[str | None] = mapped_column(String(1000))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    document_number: Mapped[str | None] = mapped_column(String(64))
    issue_date: Mapped[date | None]
    expiry_date: Mapped[date | None]
    previous_expiry_date: Mapped[date | None]
    storage_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    original_filename: Mapped[str | None] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    uploaded_at: Mapped[datetime | None]
    submitted_at: Mapped[datetime | None]
    reviewed_at: Mapped[datetime | None]
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    review_note: Mapped[str | None] = mapped_column(String(1000))
