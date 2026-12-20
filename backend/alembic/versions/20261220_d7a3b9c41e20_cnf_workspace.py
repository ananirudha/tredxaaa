"""C&F workspace: document shares may point at a C&F clearance record (instead of a Document
Center version), and C&F agents' reviews of document versions.

Existing shares all point at a version, so they satisfy the new one-source check unchanged.

Revision ID: d7a3b9c41e20
Revises: c5f1a2e9d731
Create Date: 2026-12-20 14:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d7a3b9c41e20"
down_revision: str | None = "c5f1a2e9d731"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REVIEW_STATUSES = ("REVIEWED", "CORRECTION_REQUIRED", "PENDING_INFORMATION")


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column(
        "document_shares",
        sa.Column("clearance_document_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_document_shares_clearance_document_id_clearance_documents",
        "document_shares",
        "clearance_documents",
        ["clearance_document_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_document_shares_clearance_document_id", "document_shares", ["clearance_document_id"]
    )
    op.alter_column("document_shares", "document_id", existing_type=sa.Uuid(), nullable=True)
    op.alter_column("document_shares", "version_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        "ck_document_shares_one_source",
        "document_shares",
        "(version_id IS NOT NULL AND document_id IS NOT NULL AND clearance_document_id IS NULL)"
        " OR (version_id IS NULL AND document_id IS NULL AND clearance_document_id IS NOT NULL)",
    )
    op.create_index(
        "uq_document_shares_live_clearance",
        "document_shares",
        ["clearance_document_id", "recipient_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'REVOKED'"),
    )

    postgresql.ENUM(*REVIEW_STATUSES, name="document_review_status").create(bind)
    op.create_table(
        "document_reviews",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("import_request_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            postgresql.ENUM(*REVIEW_STATUSES, name="document_review_status", create_type=False),
            nullable=False,
        ),
        sa.Column("comment", sa.String(length=2000), server_default="", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["document_id"], ["trade_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["trade_document_versions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["import_request_id"], ["import_requests.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["assignment_id"], ["cnf_assignments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_document_reviews_document_id", "document_reviews", ["document_id"])
    op.create_index(
        "ix_document_reviews_import_request_id", "document_reviews", ["import_request_id"]
    )
    op.create_index("ix_document_reviews_assignment_id", "document_reviews", ["assignment_id"])
    op.create_index("ix_document_reviews_version", "document_reviews", ["version_id", "created_at"])


def downgrade() -> None:
    op.drop_table("document_reviews")
    postgresql.ENUM(name="document_review_status").drop(op.get_bind())
    # Clearance-record shares can't exist without the column.
    op.execute("DELETE FROM document_shares WHERE clearance_document_id IS NOT NULL")
    op.drop_index("uq_document_shares_live_clearance", table_name="document_shares")
    op.drop_constraint("ck_document_shares_one_source", "document_shares", type_="check")
    op.alter_column("document_shares", "version_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column("document_shares", "document_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_index("ix_document_shares_clearance_document_id", table_name="document_shares")
    op.drop_constraint(
        "fk_document_shares_clearance_document_id_clearance_documents",
        "document_shares",
        type_="foreignkey",
    )
    op.drop_column("document_shares", "clearance_document_id")
