"""Human document checking: an importer or exporter pays a fixed fee per file, the
administrator assigns each file to an approved C&F agent, the agent returns a corrected
file to the administrator, and only an accepted correction reaches the requester.

Nothing here edits a Document Center record: a request points at the exact version that was
submitted, and corrected files are stored as their own append-only rows.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    CHAR,
    BigInteger,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, utcnow
from app.models.enums import (
    HumanCheckAssignmentStatus,
    HumanCheckReturnDecision,
    HumanCheckStatus,
    PaymentStatus,
    Role,
)

human_check_submission_seq = Sequence("human_check_submission_seq", metadata=Base.metadata)
human_check_request_seq = Sequence("human_check_request_seq", metadata=Base.metadata)
human_check_assignment_seq = Sequence("human_check_assignment_seq", metadata=Base.metadata)

OPEN_STATUSES_SQL = "status NOT IN ('COMPLETED', 'CANCELLED')"


def _user_fk(ondelete: str = "RESTRICT") -> ForeignKey:
    return ForeignKey("users.id", ondelete=ondelete)


class HumanCheckSubmission(TimestampMixin, Base):
    """One "Submit" of one or more files: carries the single payment for all of them."""

    __tablename__ = "human_check_submissions"
    __table_args__ = (
        UniqueConstraint(
            "requested_by", "idempotency_key", name="uq_human_check_submissions_idempotency"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    file_count: Mapped[int] = mapped_column(Integer)
    fee_per_file_minor: Mapped[int] = mapped_column(BigInteger)
    total_fee_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3))
    payment_status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus, name="payment_status", create_type=False), index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(64))


class HumanCheckRequest(TimestampMixin, Base):
    """One file sent for human checking. The fee is stored per file."""

    __tablename__ = "human_check_requests"
    __table_args__ = (
        # The same file can't be sent twice by the same person while a check is open.
        Index(
            "uq_human_check_requests_one_open_per_version",
            "document_version_id",
            "requested_by",
            unique=True,
            postgresql_where=text(OPEN_STATUSES_SQL),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True)
    submission_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("human_check_submissions.id", ondelete="RESTRICT"), index=True
    )
    requested_by: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    requester_role: Mapped[Role] = mapped_column(Enum(Role, name="user_role", create_type=False))
    requester_company: Mapped[str] = mapped_column(String(200))
    import_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_requests.id", ondelete="RESTRICT"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_documents.id", ondelete="RESTRICT"), index=True
    )
    # The exact version that was submitted: later uploads don't change what is checked.
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_document_versions.id", ondelete="RESTRICT"), index=True
    )
    document_label: Mapped[str] = mapped_column(String(100))
    original_filename: Mapped[str] = mapped_column(String(255))
    fee_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3))
    status: Mapped[HumanCheckStatus] = mapped_column(
        Enum(HumanCheckStatus, name="human_check_status"), index=True
    )
    submitted_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    completed_at: Mapped[datetime | None]
    completed_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    # Set when the administrator accepts a corrected file; only then the requester sees it.
    accepted_return_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "human_check_returns.id",
            ondelete="RESTRICT",
            use_alter=True,
            name="fk_human_check_requests_accepted_return_id_human_check_returns",
        )
    )


class HumanCheckAssignment(TimestampMixin, Base):
    __tablename__ = "human_check_assignments"
    __table_args__ = (
        # At most one live assignment per request: no duplicate assignment.
        Index(
            "uq_human_check_assignments_one_active_per_request",
            "request_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(32), unique=True)
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("human_check_requests.id", ondelete="RESTRICT"), index=True
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(_user_fk(), index=True)
    agent_company: Mapped[str] = mapped_column(String(200))
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    status: Mapped[HumanCheckAssignmentStatus] = mapped_column(
        Enum(HumanCheckAssignmentStatus, name="human_check_assignment_status"), index=True
    )
    deadline: Mapped[date | None]
    instructions: Mapped[str] = mapped_column(String(2000), default="", server_default="")
    assigned_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    started_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str | None] = mapped_column(String(1000))


class HumanCheckReturn(Base):
    """Append-only: each corrected file the agent sends to the administrator, and the
    administrator's decision on it."""

    __tablename__ = "human_check_returns"
    __table_args__ = (
        UniqueConstraint("request_id", "version", name="uq_human_check_returns_version"),
        # One undecided return at a time per assignment.
        Index(
            "uq_human_check_returns_one_pending",
            "assignment_id",
            unique=True,
            postgresql_where=text("decision = 'PENDING'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("human_check_requests.id", ondelete="RESTRICT"), index=True
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("human_check_assignments.id", ondelete="RESTRICT"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(CHAR(64))
    notes: Mapped[str] = mapped_column(Text)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    submitted_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    decision: Mapped[HumanCheckReturnDecision] = mapped_column(
        Enum(HumanCheckReturnDecision, name="human_check_return_decision"), index=True
    )
    decision_note: Mapped[str | None] = mapped_column(String(2000))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    decided_at: Mapped[datetime | None]


class HumanCheckEvent(Base):
    """Append-only status history of one request (who moved it, from what, to what, why)."""

    __tablename__ = "human_check_events"
    __table_args__ = (Index("ix_human_check_events_request", "request_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("human_check_requests.id", ondelete="RESTRICT")
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(_user_fk("SET NULL"))
    actor_role: Mapped[Role | None] = mapped_column(Enum(Role, name="user_role", create_type=False))
    from_status: Mapped[HumanCheckStatus | None] = mapped_column(
        Enum(HumanCheckStatus, name="human_check_status", create_type=False)
    )
    to_status: Mapped[HumanCheckStatus] = mapped_column(
        Enum(HumanCheckStatus, name="human_check_status", create_type=False)
    )
    note: Mapped[str] = mapped_column(String(2000), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
