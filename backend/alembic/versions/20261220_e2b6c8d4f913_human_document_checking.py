"""Human document checking: per-file requests from importers and C&F agents, administrator
assignment to another C&F agent, corrected files returned to the administrator, an event
history, and a HUMAN_CHECK payment purpose linked to the submission.

Existing payments have no human-check submission, so the widened one-target check holds for
every existing row.

Revision ID: e2b6c8d4f913
Revises: d7a3b9c41e20
Create Date: 2026-12-20 18:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e2b6c8d4f913"
down_revision: str | None = "d7a3b9c41e20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATUSES = (
    "SUBMITTED",
    "AWAITING_ASSIGNMENT",
    "ASSIGNED",
    "UNDER_REVIEW",
    "SUBMITTED_TO_ADMIN",
    "REVISION_REQUIRED",
    "COMPLETED",
    "CANCELLED",
)
ASSIGNMENT_STATUSES = ("ACTIVE", "COMPLETED", "CANCELLED")
DECISIONS = ("PENDING", "ACCEPTED", "REVISION_REQUESTED")

OLD_PAYMENT_TARGET = (
    "(purpose = 'REGISTRATION' AND application_id IS NOT NULL"
    " AND human_review_request_id IS NULL AND submission_id IS NULL)"
    " OR (purpose = 'HUMAN_REVIEW' AND human_review_request_id IS NOT NULL"
    " AND application_id IS NULL AND submission_id IS NULL)"
    " OR (purpose = 'RENEWAL' AND submission_id IS NOT NULL"
    " AND application_id IS NULL AND human_review_request_id IS NULL)"
)
NEW_PAYMENT_TARGET = (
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


def _ts(name: str, nullable: bool = False) -> sa.Column:  # type: ignore[type-arg]
    if nullable:
        return sa.Column(name, sa.DateTime(timezone=True), nullable=True)
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _enum(name: str, values: tuple[str, ...] = ()) -> postgresql.ENUM:
    return postgresql.ENUM(*values, name=name, create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    # Enum values must be committed before a constraint or row can use them.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE payment_purpose ADD VALUE IF NOT EXISTS 'HUMAN_CHECK'")
    for name in (
        "human_check_submission_seq",
        "human_check_request_seq",
        "human_check_assignment_seq",
    ):
        op.execute(sa.schema.CreateSequence(sa.Sequence(name)))
    postgresql.ENUM(*STATUSES, name="human_check_status").create(bind)
    postgresql.ENUM(*ASSIGNMENT_STATUSES, name="human_check_assignment_status").create(bind)
    postgresql.ENUM(*DECISIONS, name="human_check_return_decision").create(bind)

    op.create_table(
        "human_check_submissions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("fee_per_file_minor", sa.BigInteger(), nullable=False),
        sa.Column("total_fee_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("payment_status", _enum("payment_status"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_human_check_submissions_requested_by_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_human_check_submissions")),
        sa.UniqueConstraint("reference", name=op.f("uq_human_check_submissions_reference")),
        sa.UniqueConstraint(
            "requested_by", "idempotency_key", name="uq_human_check_submissions_idempotency"
        ),
    )
    op.create_index(
        op.f("ix_human_check_submissions_requested_by"), "human_check_submissions", ["requested_by"]
    )
    op.create_index(
        op.f("ix_human_check_submissions_payment_status"),
        "human_check_submissions",
        ["payment_status"],
    )

    op.create_table(
        "human_check_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=False),
        sa.Column("submission_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("requester_role", _enum("user_role"), nullable=False),
        sa.Column("requester_company", sa.String(length=200), nullable=False),
        sa.Column("import_request_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("document_label", sa.String(length=100), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("fee_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("status", _enum("human_check_status"), nullable=False),
        _ts("submitted_at"),
        _ts("completed_at", nullable=True),
        sa.Column("completed_by", sa.Uuid(), nullable=True),
        sa.Column("accepted_return_id", sa.Uuid(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["submission_id"],
            ["human_check_submissions.id"],
            name=op.f("fk_human_check_requests_submission_id_human_check_submissions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_human_check_requests_requested_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["import_request_id"],
            ["import_requests.id"],
            name=op.f("fk_human_check_requests_import_request_id_import_requests"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["trade_documents.id"],
            name=op.f("fk_human_check_requests_document_id_trade_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id"],
            ["trade_document_versions.id"],
            name=op.f("fk_human_check_requests_document_version_id_trade_document_versions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["completed_by"],
            ["users.id"],
            name=op.f("fk_human_check_requests_completed_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_human_check_requests")),
        sa.UniqueConstraint("reference", name=op.f("uq_human_check_requests_reference")),
    )
    for column in (
        "submission_id",
        "requested_by",
        "import_request_id",
        "document_id",
        "document_version_id",
        "status",
    ):
        op.create_index(op.f(f"ix_human_check_requests_{column}"), "human_check_requests", [column])
    op.create_index(
        "uq_human_check_requests_one_open_per_version",
        "human_check_requests",
        ["document_version_id", "requested_by"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('COMPLETED', 'CANCELLED')"),
    )

    op.create_table(
        "human_check_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("agent_company", sa.String(length=200), nullable=False),
        sa.Column("assigned_by", sa.Uuid(), nullable=True),
        sa.Column("status", _enum("human_check_assignment_status"), nullable=False),
        sa.Column("deadline", sa.Date(), nullable=True),
        sa.Column("instructions", sa.String(length=2000), server_default="", nullable=False),
        _ts("assigned_at"),
        _ts("started_at", nullable=True),
        _ts("cancelled_at", nullable=True),
        sa.Column("cancel_reason", sa.String(length=1000), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["human_check_requests.id"],
            name=op.f("fk_human_check_assignments_request_id_human_check_requests"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["users.id"],
            name=op.f("fk_human_check_assignments_agent_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by"],
            ["users.id"],
            name=op.f("fk_human_check_assignments_assigned_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_human_check_assignments")),
        sa.UniqueConstraint("reference", name=op.f("uq_human_check_assignments_reference")),
    )
    for column in ("request_id", "agent_id", "status"):
        op.create_index(
            op.f(f"ix_human_check_assignments_{column}"), "human_check_assignments", [column]
        )
    op.create_index(
        "uq_human_check_assignments_one_active_per_request",
        "human_check_assignments",
        ["request_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "human_check_returns",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("submitted_by", sa.Uuid(), nullable=True),
        _ts("submitted_at"),
        sa.Column("decision", _enum("human_check_return_decision"), nullable=False),
        sa.Column("decision_note", sa.String(length=2000), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        _ts("decided_at", nullable=True),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["human_check_requests.id"],
            name=op.f("fk_human_check_returns_request_id_human_check_requests"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["human_check_assignments.id"],
            name=op.f("fk_human_check_returns_assignment_id_human_check_assignments"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"],
            ["users.id"],
            name=op.f("fk_human_check_returns_submitted_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["users.id"],
            name=op.f("fk_human_check_returns_decided_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_human_check_returns")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_human_check_returns_storage_key")),
        sa.UniqueConstraint("request_id", "version", name="uq_human_check_returns_version"),
    )
    for column in ("request_id", "assignment_id", "decision"):
        op.create_index(op.f(f"ix_human_check_returns_{column}"), "human_check_returns", [column])
    op.create_index(
        "uq_human_check_returns_one_pending",
        "human_check_returns",
        ["assignment_id"],
        unique=True,
        postgresql_where=sa.text("decision = 'PENDING'"),
    )
    op.create_foreign_key(
        "fk_human_check_requests_accepted_return_id_human_check_returns",
        "human_check_requests",
        "human_check_returns",
        ["accepted_return_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "human_check_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", _enum("user_role"), nullable=True),
        sa.Column("from_status", _enum("human_check_status"), nullable=True),
        sa.Column("to_status", _enum("human_check_status"), nullable=False),
        sa.Column("note", sa.String(length=2000), server_default="", nullable=False),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["human_check_requests.id"],
            name=op.f("fk_human_check_events_request_id_human_check_requests"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_human_check_events_actor_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_human_check_events")),
    )
    op.create_index(
        "ix_human_check_events_request", "human_check_events", ["request_id", "created_at"]
    )

    op.add_column("payments", sa.Column("human_check_submission_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_payments_human_check_submission_id_human_check_submissions"),
        "payments",
        "human_check_submissions",
        ["human_check_submission_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_payments_human_check_submission_id"), "payments", ["human_check_submission_id"]
    )
    op.create_index(
        "uq_payments_one_succeeded_per_human_check",
        "payments",
        ["human_check_submission_id"],
        unique=True,
        postgresql_where=sa.text("status = 'SUCCEEDED'"),
    )
    op.drop_constraint(op.f("ck_payments_one_target"), "payments", type_="check")
    op.create_check_constraint("one_target", "payments", NEW_PAYMENT_TARGET)


def downgrade() -> None:
    # Human-check payments can't satisfy the old check: they go with the feature.
    op.execute("DELETE FROM payments WHERE purpose = 'HUMAN_CHECK'")
    op.drop_constraint(op.f("ck_payments_one_target"), "payments", type_="check")
    op.create_check_constraint("one_target", "payments", OLD_PAYMENT_TARGET)
    op.drop_index("uq_payments_one_succeeded_per_human_check", table_name="payments")
    op.drop_index(op.f("ix_payments_human_check_submission_id"), table_name="payments")
    op.drop_constraint(
        op.f("fk_payments_human_check_submission_id_human_check_submissions"),
        "payments",
        type_="foreignkey",
    )
    op.drop_column("payments", "human_check_submission_id")
    op.drop_table("human_check_events")
    op.drop_constraint(
        "fk_human_check_requests_accepted_return_id_human_check_returns",
        "human_check_requests",
        type_="foreignkey",
    )
    op.drop_table("human_check_returns")
    op.drop_table("human_check_assignments")
    op.drop_table("human_check_requests")
    op.drop_table("human_check_submissions")
    for name in (
        "human_check_return_decision",
        "human_check_assignment_status",
        "human_check_status",
    ):
        postgresql.ENUM(name=name).drop(op.get_bind())
    for name in (
        "human_check_submission_seq",
        "human_check_request_seq",
        "human_check_assignment_seq",
    ):
        op.execute(sa.schema.DropSequence(sa.Sequence(name)))
    # PostgreSQL can't drop an enum value; 'HUMAN_CHECK' stays in payment_purpose, unused.
