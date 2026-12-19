"""local document verification

Several files may be uploaded for one document type (the one-active-file-per-type index is
dropped; replacing a file still adds a version), and verification records keep the engine
that produced them, the fields read from the file and plain-language notes.

Revision ID: a7c3e91b2d45
Revises: ff48384c8426
Create Date: 2026-12-20 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a7c3e91b2d45"
down_revision: str | None = "ff48384c8426"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("uq_trade_documents_one_active_per_type", table_name="trade_documents")
    op.add_column("document_verifications", sa.Column("engine", sa.String(32), nullable=True))
    op.add_column(
        "document_verifications",
        sa.Column(
            "extracted_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column(
        "document_verifications",
        sa.Column(
            "notes", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
    )
    # Results recorded before this revision came from the external service.
    op.execute("UPDATE document_verifications SET engine = 'external' WHERE engine IS NULL")


def downgrade() -> None:
    op.drop_column("document_verifications", "notes")
    op.drop_column("document_verifications", "extracted_fields")
    op.drop_column("document_verifications", "engine")
    # Recreating the unique index fails if a request now holds two active files of one type.
    op.create_index(
        "uq_trade_documents_one_active_per_type",
        "trade_documents",
        ["import_request_id", "document_type"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL AND document_type <> 'OTHER'"),
    )
