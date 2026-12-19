"""business applications documents payments

Revision ID: d1b90fcbd907
Revises: 6992dce040b0
Create Date: 2026-12-19 15:12:49.906535
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d1b90fcbd907"
down_revision: str | None = "6992dce040b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Reviewed by hand: user_role already exists (create_type=False), the reference sequence
    # is not picked up by autogenerate, and downgrade drops the new enum types.
    op.execute("CREATE SEQUENCE IF NOT EXISTS application_reference_seq START 1")
    op.create_table(
        "business_applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=True),
        sa.Column(
            "account_type",
            postgresql.ENUM(
                "IMPORTER",
                "EXPORTER",
                "CNF_AGENT",
                "ADMINISTRATOR",
                "DEVELOPER",
                name="user_role",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum("DRAFT", "SUBMITTED", "APPROVED", "REJECTED", name="application_status"),
            server_default="DRAFT",
            nullable=False,
        ),
        sa.Column("contact_name", sa.String(length=200), nullable=True),
        sa.Column("contact_email", postgresql.CITEXT(), nullable=True),
        sa.Column("contact_phone", sa.String(length=20), nullable=True),
        sa.Column("designation", sa.String(length=120), nullable=True),
        sa.Column("company_name", sa.String(length=200), nullable=True),
        sa.Column("business_type", sa.String(length=200), nullable=True),
        sa.Column("address", sa.String(length=500), nullable=True),
        sa.Column("district", sa.String(length=100), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("country", sa.String(length=100), nullable=True),
        sa.Column("business_phone", sa.String(length=20), nullable=True),
        sa.Column("website", sa.String(length=300), nullable=True),
        sa.Column("licence_number", sa.String(length=64), nullable=True),
        sa.Column("licence_registration_date", sa.Date(), nullable=True),
        sa.Column("licence_issue_date", sa.Date(), nullable=True),
        sa.Column("licence_expiry_date", sa.Date(), nullable=True),
        sa.Column("issuing_authority", sa.String(length=200), nullable=True),
        sa.Column("customs_station", sa.String(length=200), nullable=True),
        sa.Column("trade_licence_number", sa.String(length=64), nullable=True),
        sa.Column("etin_number", sa.String(length=12), nullable=True),
        sa.Column("bin_vat_number", sa.String(length=13), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("review_note", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name=op.f("fk_business_applications_reviewed_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_business_applications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_business_applications")),
        sa.UniqueConstraint("reference", name=op.f("uq_business_applications_reference")),
        sa.UniqueConstraint("user_id", name=op.f("uq_business_applications_user_id")),
    )
    op.create_index(
        op.f("ix_business_applications_etin_number"),
        "business_applications",
        ["etin_number"],
        unique=False,
    )
    op.create_index(
        op.f("ix_business_applications_licence_number"),
        "business_applications",
        ["licence_number"],
        unique=False,
    )
    op.create_index(
        op.f("ix_business_applications_reviewed_by"),
        "business_applications",
        ["reviewed_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_business_applications_status"), "business_applications", ["status"], unique=False
    )
    op.create_table(
        "application_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("LICENCE", "TRADE_LICENCE", "ETIN", "BIN", name="document_kind"),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.CHAR(length=64), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["business_applications.id"],
            name=op.f("fk_application_documents_application_id_business_applications"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_application_documents")),
        sa.UniqueConstraint(
            "application_id", "kind", name="uq_application_documents_application_id_kind"
        ),
        sa.UniqueConstraint("storage_key", name=op.f("uq_application_documents_storage_key")),
    )
    op.create_index(
        op.f("ix_application_documents_application_id"),
        "application_documents",
        ["application_id"],
        unique=False,
    )
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column(
            "method", sa.Enum("BKASH", "NAGAD", "CARD", name="payment_method"), nullable=False
        ),
        sa.Column(
            "status",
            sa.Enum("PENDING", "SUCCEEDED", "FAILED", name="payment_status"),
            nullable=False,
        ),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), server_default="BDT", nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("provider_ref", sa.String(length=128), nullable=True),
        sa.Column("failure_reason", sa.String(length=300), nullable=True),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["application_id"],
            ["business_applications.id"],
            name=op.f("fk_payments_application_id_business_applications"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payments")),
        sa.UniqueConstraint(
            "application_id", "idempotency_key", name="uq_payments_application_id_idempotency_key"
        ),
    )
    op.create_index(
        op.f("ix_payments_application_id"), "payments", ["application_id"], unique=False
    )
    op.create_index(
        "uq_payments_one_succeeded_per_application",
        "payments",
        ["application_id"],
        unique=True,
        postgresql_where=sa.text("status = 'SUCCEEDED'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_payments_one_succeeded_per_application",
        table_name="payments",
        postgresql_where=sa.text("status = 'SUCCEEDED'"),
    )
    op.drop_index(op.f("ix_payments_application_id"), table_name="payments")
    op.drop_table("payments")
    op.drop_index(
        op.f("ix_application_documents_application_id"), table_name="application_documents"
    )
    op.drop_table("application_documents")
    op.drop_index(op.f("ix_business_applications_status"), table_name="business_applications")
    op.drop_index(op.f("ix_business_applications_reviewed_by"), table_name="business_applications")
    op.drop_index(
        op.f("ix_business_applications_licence_number"), table_name="business_applications"
    )
    op.drop_index(op.f("ix_business_applications_etin_number"), table_name="business_applications")
    op.drop_table("business_applications")
    op.execute("DROP SEQUENCE IF EXISTS application_reference_seq")
    # user_role belongs to the initial migration and is kept.
    for enum_name in ("payment_status", "payment_method", "document_kind", "application_status"):
        op.execute(f"DROP TYPE IF EXISTS {enum_name}")
