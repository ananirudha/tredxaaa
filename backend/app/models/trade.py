"""The import / C&F trade workflow: import requests, shipment documents, AI verification,
human review, C&F assignments, Bill of Entry drafts and customs clearance.

Users are never hard-deleted; references to them are RESTRICT or SET NULL, and the business
names involved are kept as snapshot columns so history stays readable.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Column,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Sequence,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, utcnow
from app.models.enums import (
    AssignmentStatus,
    ClearanceDocumentType,
    ClearanceStage,
    DocumentCategory,
    DocumentIssuer,
    DocumentParty,
    DraftKind,
    ExporterLinkStatus,
    HumanReviewStatus,
    ImportRequestStatus,
    PortOfEntry,
    TradeDocumentType,
    VerificationResult,
)

import_request_reference_seq = Sequence("import_request_reference_seq", metadata=Base.metadata)


def _user_fk(ondelete: str = "RESTRICT") -> ForeignKey:
    return ForeignKey("users.id", ondelete=ondelete)


class ImportRequest(TimestampMixin, Base):
    __tablename__ = "import_requests"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True)
    importer_id: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    importer_company: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(300))
    hs_code: Mapped[str | None] = mapped_column(String(10), index=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 3))
    unit: Mapped[str | None] = mapped_column(String(20))
    origin_country: Mapped[str] = mapped_column(String(100))
    port_of_entry: Mapped[PortOfEntry] = mapped_column(
        Enum(PortOfEntry, name="port_of_entry"), index=True
    )
    exporter_name: Mapped[str | None] = mapped_column(String(200))
    exporter_country: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[ImportRequestStatus] = mapped_column(
        Enum(ImportRequestStatus, name="import_request_status"),
        default=ImportRequestStatus.OPEN,
        server_default=ImportRequestStatus.OPEN.value,
        index=True,
    )
    submitted_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str | None] = mapped_column(String(1000))


class ImportRequestExporter(Base):
    """The importer names a registered exporter; the link counts only once they confirm."""

    __tablename__ = "import_request_exporters"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), unique=True
    )
    exporter_id: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    exporter_company: Mapped[str] = mapped_column(String(200))
    status: Mapped[ExporterLinkStatus] = mapped_column(
        Enum(ExporterLinkStatus, name="exporter_link_status"), index=True
    )
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    responded_at: Mapped[datetime | None]


class TradeDocument(TimestampMixin, Base):
    """One uploaded file and its versions. A type may have several files (a second invoice
    page, an amended permit); replacing a file adds a version to the same document."""

    __tablename__ = "trade_documents"
    __table_args__ = (Index("ix_trade_documents_order_party", "import_request_id", "party"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), index=True
    )
    document_type: Mapped[TradeDocumentType] = mapped_column(
        Enum(TradeDocumentType, name="trade_document_type")
    )
    # The importer's and the exporter's Document Centers of one order are separate: a
    # document is visible to the other party only through an explicit share.
    party: Mapped[DocumentParty] = mapped_column(
        Enum(DocumentParty, name="document_party"),
        default=DocumentParty.IMPORTER,
        server_default=DocumentParty.IMPORTER.value,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    category: Mapped[DocumentCategory] = mapped_column(
        Enum(DocumentCategory, name="document_category")
    )
    issuer: Mapped[DocumentIssuer | None] = mapped_column(
        Enum(DocumentIssuer, name="document_issuer")
    )
    issue_date: Mapped[date | None]
    expiry_date: Mapped[date | None]
    # Deferred: the document and its first version are inserted in the same transaction.
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "trade_document_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        )
    )
    submitted_at: Mapped[datetime | None]
    removed_at: Mapped[datetime | None]
    removed_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))


class TradeDocumentVersion(Base):
    """Append-only: replacing a document adds a version; old versions stay."""

    __tablename__ = "trade_document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version", name="uq_trade_document_versions_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_documents.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class DocumentVerification(Base):
    """One AI verification run of one version. `issues` is stored as returned, never edited."""

    __tablename__ = "document_verifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_document_versions.id", ondelete="CASCADE"), index=True
    )
    ai_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL"), index=True
    )
    # The exporter's AI Check run this result belongs to (null for importer verifications).
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("verification_runs.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[VerificationResult] = mapped_column(
        Enum(VerificationResult, name="verification_result"), index=True
    )
    identified_document_type: Mapped[str | None] = mapped_column(String(200))
    external_verification_id: Mapped[str | None] = mapped_column(String(128))
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    missing_documents: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    # "tradexa-local-1" for the built-in checks, "external" for the configured AI service.
    engine: Mapped[str | None] = mapped_column(String(32))
    # Values read from the file ({key: {label, value, page}}), kept apart from the file.
    extracted_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    # What was checked and what couldn't be read, in plain sentences.
    notes: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    requested_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class DocumentCorrection(Base):
    """Append-only: a confirmed correction is recorded next to the AI result, never in it."""

    __tablename__ = "document_corrections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    verification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_verifications.id", ondelete="CASCADE"), index=True
    )
    issue_id: Mapped[str] = mapped_column(String(128))
    original_value: Mapped[str] = mapped_column(Text)
    suggested_value: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    ai_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL")
    )
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    confirmed_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class HumanReviewRequest(TimestampMixin, Base):
    __tablename__ = "human_review_requests"
    __table_args__ = (
        UniqueConstraint(
            "requested_by", "idempotency_key", name="uq_human_review_requests_idempotency"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), index=True
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_document_versions.id", ondelete="CASCADE"), index=True
    )
    verification_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_verifications.id", ondelete="SET NULL")
    )
    issue_id: Mapped[str | None] = mapped_column(String(128))
    requested_by: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    status: Mapped[HumanReviewStatus] = mapped_column(
        Enum(HumanReviewStatus, name="human_review_status"), index=True
    )
    fee_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3))
    external_review_id: Mapped[str | None] = mapped_column(String(128))
    reviewer_name: Mapped[str | None] = mapped_column(String(200))
    comments: Mapped[str | None] = mapped_column(Text)
    corrected_result: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    ai_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL")
    )


class CnfAssignment(TimestampMixin, Base):
    __tablename__ = "cnf_assignments"
    __table_args__ = (
        # At most one live assignment per import request; declined/cancelled allow a new one.
        Index(
            "uq_cnf_assignments_one_active_per_request",
            "import_request_id",
            unique=True,
            postgresql_where=text("status IN ('AWAITING_ACCEPTANCE', 'ACCEPTED', 'COMPLETED')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), index=True
    )
    importer_id: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    importer_company: Mapped[str] = mapped_column(String(200))
    agent_id: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    agent_company: Mapped[str] = mapped_column(String(200))
    status: Mapped[AssignmentStatus] = mapped_column(
        Enum(AssignmentStatus, name="assignment_status"), index=True
    )
    authorized_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    authorized_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    accepted_at: Mapped[datetime | None]
    declined_at: Mapped[datetime | None]
    decline_reason: Mapped[str | None] = mapped_column(String(1000))
    completed_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str | None] = mapped_column(String(1000))
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))


class AssignmentSeenVersion(Base):
    __tablename__ = "assignment_seen_versions"
    __table_args__ = (
        UniqueConstraint("assignment_id", "document_id", name="uq_assignment_seen_versions"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cnf_assignments.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_documents.id", ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_document_versions.id", ondelete="CASCADE")
    )
    seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class BillOfEntryDraft(Base):
    """Append-only: every edit is a new version; ai_value inside `fields` never changes."""

    __tablename__ = "bill_of_entry_drafts"
    __table_args__ = (
        UniqueConstraint("assignment_id", "version", name="uq_bill_of_entry_drafts_version"),
        Index(
            "uq_bill_of_entry_drafts_one_finalized",
            "assignment_id",
            unique=True,
            postgresql_where=text("kind = 'FINALIZED'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cnf_assignments.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    kind: Mapped[DraftKind] = mapped_column(Enum(DraftKind, name="bill_of_entry_kind"))
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    missing_information: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    inconsistencies: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    general_comment: Mapped[str | None] = mapped_column(String(4000))
    based_on: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    ai_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL")
    )
    external_draft_id: Mapped[str | None] = mapped_column(String(128))
    created_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    finalized_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class ClearanceDocument(Base):
    __tablename__ = "clearance_documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cnf_assignments.id", ondelete="CASCADE"), index=True
    )
    document_type: Mapped[ClearanceDocumentType] = mapped_column(
        Enum(ClearanceDocumentType, name="clearance_document_type")
    )
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


clearance_status_update_documents = Table(
    "clearance_status_update_documents",
    Base.metadata,
    Column(
        "status_update_id",
        ForeignKey("clearance_status_updates.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "document_id",
        ForeignKey("clearance_documents.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    ),
)


class ClearanceStatusUpdate(Base):
    """Append-only customs clearance stages recorded by the agent."""

    __tablename__ = "clearance_status_updates"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cnf_assignments.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[ClearanceStage] = mapped_column(Enum(ClearanceStage, name="clearance_stage"))
    note: Mapped[str] = mapped_column(String(2000), default="", server_default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
