"""Exporter workspace: product catalogue, trade requests (proposals) and the conversation
that negotiates them, exporter-owned order documents (party/owner/category), explicit document
shares with download history, AI Check runs, recent trade activity, and business-document
renewals / re-verifications (with renewal payments).

Existing trade documents all belong to the importer: they are backfilled with party IMPORTER,
the request's importer as owner, and a category from their type.

New values are added to trade_document_type, payment_purpose and conversation_kind; Postgres
can't drop enum values, so the downgrade leaves them (unused) in place.

Revision ID: c5f1a2e9d731
Revises: b4e8d2f61c90
Create Date: 2026-12-20 10:46:44.008256
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c5f1a2e9d731"
down_revision: str | None = "b4e8d2f61c90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


NEW_DOCUMENT_TYPES = (
    "SALES_CONTRACT",
    "LC_AMENDMENT",
    "LC_AMENDMENT_ADVICE",
    "EXPORT_LC_ADVICE",
    "BILL_NEGOTIATION_ADVICE",
    "DISCREPANCY_NOTICE",
    "PAYMENT_ADVICE",
    "OTHER_TRANSACTION",
    "EXP_FORM",
    "EXP_FORM_BANK_CERTIFIED",
    "BILL_OF_EXPORT",
    "AIRWAY_BILL",
    "INSPECTION_CERTIFICATE",
    "PRODUCT_CERTIFICATE",
    "DESTINATION_CERTIFICATE",
    "OTHER_SHIPMENT",
)
NEW_ENUMS = (
    "product_status",
    "trade_request_status",
    "share_status",
    "verification_run_status",
    "submission_purpose",
    "submission_status",
    "document_party",
    "document_category",
    "document_issuer",
)

OLD_PAYMENT_TARGET = (
    "(purpose = 'REGISTRATION' AND application_id IS NOT NULL"
    " AND human_review_request_id IS NULL)"
    " OR (purpose = 'HUMAN_REVIEW' AND human_review_request_id IS NOT NULL"
    " AND application_id IS NULL)"
)
NEW_PAYMENT_TARGET = (
    "(purpose = 'REGISTRATION' AND application_id IS NOT NULL"
    " AND human_review_request_id IS NULL AND submission_id IS NULL)"
    " OR (purpose = 'HUMAN_REVIEW' AND human_review_request_id IS NOT NULL"
    " AND application_id IS NULL AND submission_id IS NULL)"
    " OR (purpose = 'RENEWAL' AND submission_id IS NOT NULL"
    " AND application_id IS NULL AND human_review_request_id IS NULL)"
)
OLD_KIND_LINKS = (
    "(kind = 'IMPORT_REQUEST' AND import_request_id IS NOT NULL AND assignment_id IS NULL"
    " AND direct_key IS NULL)"
    " OR (kind = 'ASSIGNMENT' AND assignment_id IS NOT NULL AND direct_key IS NULL)"
    " OR (kind = 'DIRECT' AND direct_key IS NOT NULL AND import_request_id IS NULL"
    " AND assignment_id IS NULL)"
)
NEW_KIND_LINKS = (
    "(kind = 'IMPORT_REQUEST' AND import_request_id IS NOT NULL AND assignment_id IS NULL"
    " AND direct_key IS NULL)"
    " OR (kind = 'ASSIGNMENT' AND assignment_id IS NOT NULL AND direct_key IS NULL"
    " AND trade_request_id IS NULL)"
    " OR (kind = 'DIRECT' AND direct_key IS NOT NULL AND import_request_id IS NULL"
    " AND assignment_id IS NULL AND trade_request_id IS NULL)"
    " OR (kind = 'TRADE_REQUEST' AND trade_request_id IS NOT NULL"
    " AND import_request_id IS NULL AND assignment_id IS NULL AND direct_key IS NULL)"
)


def upgrade() -> None:
    # Enum values must be committed before a constraint or row can use them.
    with op.get_context().autocommit_block():
        for value in NEW_DOCUMENT_TYPES:
            op.execute(f"ALTER TYPE trade_document_type ADD VALUE IF NOT EXISTS '{value}'")
        op.execute("ALTER TYPE payment_purpose ADD VALUE IF NOT EXISTS 'RENEWAL'")
        op.execute("ALTER TYPE conversation_kind ADD VALUE IF NOT EXISTS 'TRADE_REQUEST'")
    op.execute(sa.schema.CreateSequence(sa.Sequence("product_reference_seq")))
    op.execute(sa.schema.CreateSequence(sa.Sequence("trade_request_reference_seq")))
    op.create_table(
        "exporter_products",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=False),
        sa.Column("exporter_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "specifications",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("hs_code", sa.String(length=10), nullable=True),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("available_quantity", sa.Numeric(precision=18, scale=3), nullable=True),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), server_default="USD", nullable=False),
        sa.Column("min_order_quantity", sa.Numeric(precision=18, scale=3), nullable=True),
        sa.Column("origin_country", sa.String(length=100), nullable=False),
        sa.Column("image_key", sa.String(length=255), nullable=True),
        sa.Column("image_content_type", sa.String(length=100), nullable=True),
        sa.Column(
            "status",
            sa.Enum("ACTIVE", "INACTIVE", "ARCHIVED", name="product_status"),
            server_default="ACTIVE",
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
            ["exporter_id"],
            ["users.id"],
            name=op.f("fk_exporter_products_exporter_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exporter_products")),
        sa.UniqueConstraint("image_key", name=op.f("uq_exporter_products_image_key")),
        sa.UniqueConstraint("reference", name=op.f("uq_exporter_products_reference")),
    )
    op.create_index(
        "ix_exporter_products_discovery", "exporter_products", ["status", "category"], unique=False
    )
    op.create_index(
        op.f("ix_exporter_products_exporter_id"), "exporter_products", ["exporter_id"], unique=False
    )
    op.create_index(
        op.f("ix_exporter_products_hs_code"), "exporter_products", ["hs_code"], unique=False
    )
    op.create_table(
        "trade_activities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.String(length=500), server_default="", nullable=False),
        sa.Column("reference", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=True),
        sa.Column("link", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("entity_type", sa.String(length=50), nullable=True),
        sa.Column("entity_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_trade_activities_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_activities")),
    )
    op.create_index(
        "ix_trade_activities_feed", "trade_activities", ["user_id", "created_at"], unique=False
    )
    op.create_table(
        "business_document_submissions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("application_id", sa.Uuid(), nullable=False),
        sa.Column(
            "purpose",
            sa.Enum("RENEWAL", "REVERIFICATION", name="submission_purpose"),
            nullable=False,
        ),
        sa.Column(
            "document_kind",
            postgresql.ENUM(name="document_kind", create_type=False),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "REQUESTED",
                "DRAFT",
                "SUBMITTED",
                "UNDER_REVIEW",
                "APPROVED",
                "REJECTED",
                name="submission_status",
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=1000), nullable=True),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("document_number", sa.String(length=64), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("previous_expiry_date", sa.Date(), nullable=True),
        sa.Column("storage_key", sa.String(length=255), nullable=True),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("content_type", sa.String(length=100), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.CHAR(length=64), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=True),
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
            ["application_id"],
            ["business_applications.id"],
            name=op.f("fk_business_document_submissions_application_id_business_applications"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_business_document_submissions_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name=op.f("fk_business_document_submissions_reviewed_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_business_document_submissions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_business_document_submissions")),
        sa.UniqueConstraint(
            "storage_key", name=op.f("uq_business_document_submissions_storage_key")
        ),
    )
    op.create_index(
        op.f("ix_business_document_submissions_application_id"),
        "business_document_submissions",
        ["application_id"],
        unique=False,
    )
    op.create_index(
        "ix_business_document_submissions_queue",
        "business_document_submissions",
        ["status", "purpose"],
        unique=False,
    )
    op.create_index(
        op.f("ix_business_document_submissions_user_id"),
        "business_document_submissions",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "uq_business_document_submissions_open",
        "business_document_submissions",
        ["user_id", "purpose", "document_kind"],
        unique=True,
        postgresql_where=sa.text("status IN ('REQUESTED', 'DRAFT', 'SUBMITTED', 'UNDER_REVIEW')"),
    )
    op.create_table(
        "trade_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=False),
        sa.Column("exporter_id", sa.Uuid(), nullable=False),
        sa.Column("exporter_company", sa.String(length=200), nullable=False),
        sa.Column("importer_id", sa.Uuid(), nullable=False),
        sa.Column("importer_company", sa.String(length=200), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PENDING", "ACCEPTED", "REJECTED", "CANCELLED", name="trade_request_status"),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("message", sa.String(length=2000), server_default="", nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("rejection_reason", sa.String(length=1000), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("import_request_id", sa.Uuid(), nullable=True),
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
            ["decided_by"],
            ["users.id"],
            name=op.f("fk_trade_requests_decided_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["exporter_id"],
            ["users.id"],
            name=op.f("fk_trade_requests_exporter_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["import_request_id"],
            ["import_requests.id"],
            name=op.f("fk_trade_requests_import_request_id_import_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["importer_id"],
            ["users.id"],
            name=op.f("fk_trade_requests_importer_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_requests")),
        sa.UniqueConstraint("import_request_id", name=op.f("uq_trade_requests_import_request_id")),
        sa.UniqueConstraint("reference", name=op.f("uq_trade_requests_reference")),
    )
    op.create_index(
        "ix_trade_requests_exporter", "trade_requests", ["exporter_id", "status"], unique=False
    )
    op.create_index(
        "ix_trade_requests_importer", "trade_requests", ["importer_id", "status"], unique=False
    )
    op.create_table(
        "verification_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("import_request_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("ai_job_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("PROCESSING", "COMPLETED", "FAILED", name="verification_run_status"),
            nullable=False,
        ),
        sa.Column("engine", sa.String(length=32), nullable=True),
        sa.Column(
            "categories",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "items", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "results", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "possibly_missing",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("error_message", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["ai_job_id"],
            ["ai_jobs.id"],
            name=op.f("fk_verification_runs_ai_job_id_ai_jobs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["import_request_id"],
            ["import_requests.id"],
            name=op.f("fk_verification_runs_import_request_id_import_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_verification_runs_owner_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_verification_runs_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verification_runs")),
    )
    op.create_index(
        "ix_verification_runs_order",
        "verification_runs",
        ["import_request_id", "owner_id"],
        unique=False,
    )
    op.create_table(
        "trade_request_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("trade_request_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("product_name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("hs_code", sa.String(length=10), nullable=True),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["exporter_products.id"],
            name=op.f("fk_trade_request_items_product_id_exporter_products"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trade_request_id"],
            ["trade_requests.id"],
            name=op.f("fk_trade_request_items_trade_request_id_trade_requests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_trade_request_items")),
        sa.UniqueConstraint(
            "trade_request_id", "product_id", name="uq_trade_request_items_product"
        ),
    )
    op.create_index(
        op.f("ix_trade_request_items_product_id"),
        "trade_request_items",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_trade_request_items_trade_request_id"),
        "trade_request_items",
        ["trade_request_id"],
        unique=False,
    )
    op.create_table(
        "document_shares",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("import_request_id", sa.Uuid(), nullable=False),
        sa.Column("trade_request_id", sa.Uuid(), nullable=True),
        sa.Column("sender_id", sa.Uuid(), nullable=False),
        sa.Column("sender_company", sa.String(length=200), nullable=False),
        sa.Column("recipient_id", sa.Uuid(), nullable=False),
        sa.Column("recipient_company", sa.String(length=200), nullable=False),
        sa.Column("note", sa.String(length=500), server_default="", nullable=False),
        sa.Column(
            "status",
            sa.Enum("SHARED", "DOWNLOADED", "REVOKED", name="share_status"),
            server_default="SHARED",
            nullable=False,
        ),
        sa.Column(
            "shared_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_downloaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_downloaded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("download_count", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["trade_documents.id"],
            name=op.f("fk_document_shares_document_id_trade_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["import_request_id"],
            ["import_requests.id"],
            name=op.f("fk_document_shares_import_request_id_import_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_id"],
            ["users.id"],
            name=op.f("fk_document_shares_recipient_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["sender_id"],
            ["users.id"],
            name=op.f("fk_document_shares_sender_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["trade_request_id"],
            ["trade_requests.id"],
            name=op.f("fk_document_shares_trade_request_id_trade_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["trade_document_versions.id"],
            name=op.f("fk_document_shares_version_id_trade_document_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_shares")),
    )
    op.create_index(
        op.f("ix_document_shares_document_id"), "document_shares", ["document_id"], unique=False
    )
    op.create_index(
        op.f("ix_document_shares_import_request_id"),
        "document_shares",
        ["import_request_id"],
        unique=False,
    )
    op.create_index(
        "ix_document_shares_recipient",
        "document_shares",
        ["recipient_id", "shared_at"],
        unique=False,
    )
    op.create_index(
        "ix_document_shares_sender", "document_shares", ["sender_id", "shared_at"], unique=False
    )
    op.create_index(
        "uq_document_shares_live",
        "document_shares",
        ["version_id", "recipient_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'REVOKED'"),
    )
    op.create_table(
        "document_download_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("share_id", sa.Uuid(), nullable=False),
        sa.Column("downloaded_by", sa.Uuid(), nullable=True),
        sa.Column(
            "downloaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["downloaded_by"],
            ["users.id"],
            name=op.f("fk_document_download_logs_downloaded_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["share_id"],
            ["document_shares.id"],
            name=op.f("fk_document_download_logs_share_id_document_shares"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_download_logs")),
    )
    op.create_index(
        op.f("ix_document_download_logs_share_id"),
        "document_download_logs",
        ["share_id"],
        unique=False,
    )
    op.add_column("conversations", sa.Column("trade_request_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_conversations_trade_request_id"), "conversations", ["trade_request_id"]
    )
    op.create_foreign_key(
        op.f("fk_conversations_trade_request_id_trade_requests"),
        "conversations",
        "trade_requests",
        ["trade_request_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.add_column("document_verifications", sa.Column("run_id", sa.Uuid(), nullable=True))
    op.create_index(
        op.f("ix_document_verifications_run_id"), "document_verifications", ["run_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_document_verifications_run_id_verification_runs"),
        "document_verifications",
        "verification_runs",
        ["run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("payments", sa.Column("submission_id", sa.Uuid(), nullable=True))
    op.create_index(op.f("ix_payments_submission_id"), "payments", ["submission_id"], unique=False)
    op.create_index(
        "uq_payments_one_succeeded_per_submission",
        "payments",
        ["submission_id"],
        unique=True,
        postgresql_where=sa.text("status = 'SUCCEEDED'"),
    )
    op.create_foreign_key(
        op.f("fk_payments_submission_id_business_document_submissions"),
        "payments",
        "business_document_submissions",
        ["submission_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    bind = op.get_bind()
    postgresql.ENUM("IMPORTER", "EXPORTER", name="document_party").create(bind)
    postgresql.ENUM("TRANSACTION", "SHIPMENT", name="document_category").create(bind)
    postgresql.ENUM(
        "SELF", "COUNTERPARTY", "BANK", "AUTHORITY", "OTHER", name="document_issuer"
    ).create(bind)
    op.add_column(
        "trade_documents",
        sa.Column(
            "party",
            postgresql.ENUM(name="document_party", create_type=False),
            server_default="IMPORTER",
            nullable=False,
        ),
    )
    op.add_column("trade_documents", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.add_column(
        "trade_documents",
        sa.Column(
            "category", postgresql.ENUM(name="document_category", create_type=False), nullable=True
        ),
    )
    op.execute(
        "UPDATE trade_documents d SET owner_id = r.importer_id,"
        " category = CASE WHEN d.document_type::text IN"
        " ('PROFORMA_INVOICE', 'PURCHASE_ORDER', 'LETTER_OF_CREDIT', 'COMMERCIAL_INVOICE')"
        " THEN 'TRANSACTION'::document_category ELSE 'SHIPMENT'::document_category END"
        " FROM import_requests r WHERE r.id = d.import_request_id"
    )
    op.alter_column("trade_documents", "owner_id", nullable=False)
    op.alter_column("trade_documents", "category", nullable=False)
    op.add_column(
        "trade_documents",
        sa.Column(
            "issuer",
            postgresql.ENUM(name="document_issuer", create_type=False),
            nullable=True,
        ),
    )
    op.add_column("trade_documents", sa.Column("issue_date", sa.Date(), nullable=True))
    op.add_column("trade_documents", sa.Column("expiry_date", sa.Date(), nullable=True))
    op.create_index(
        "ix_trade_documents_order_party",
        "trade_documents",
        ["import_request_id", "party"],
        unique=False,
    )
    op.create_index(
        op.f("ix_trade_documents_owner_id"), "trade_documents", ["owner_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_trade_documents_owner_id_users"),
        "trade_documents",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint(op.f("ck_payments_one_target"), "payments", type_="check")
    op.create_check_constraint("one_target", "payments", NEW_PAYMENT_TARGET)
    op.drop_constraint(op.f("ck_conversations_kind_links"), "conversations", type_="check")
    op.create_check_constraint("kind_links", "conversations", NEW_KIND_LINKS)


def downgrade() -> None:
    # Rows that only make sense with this revision go first.
    op.execute("DELETE FROM payments WHERE purpose = 'RENEWAL'")
    op.execute("DELETE FROM conversations WHERE kind = 'TRADE_REQUEST'")
    op.execute("UPDATE conversations SET trade_request_id = NULL")
    op.execute("DELETE FROM trade_documents WHERE party = 'EXPORTER'")
    op.drop_constraint(op.f("ck_conversations_kind_links"), "conversations", type_="check")
    op.create_check_constraint("kind_links", "conversations", OLD_KIND_LINKS)
    op.drop_constraint(op.f("ck_payments_one_target"), "payments", type_="check")
    op.create_check_constraint("one_target", "payments", OLD_PAYMENT_TARGET)
    op.drop_constraint(
        op.f("fk_trade_documents_owner_id_users"), "trade_documents", type_="foreignkey"
    )
    op.drop_index(op.f("ix_trade_documents_owner_id"), table_name="trade_documents")
    op.drop_index("ix_trade_documents_order_party", table_name="trade_documents")
    op.drop_column("trade_documents", "expiry_date")
    op.drop_column("trade_documents", "issue_date")
    op.drop_column("trade_documents", "issuer")
    op.drop_column("trade_documents", "category")
    op.drop_column("trade_documents", "owner_id")
    op.drop_column("trade_documents", "party")
    op.drop_constraint(
        op.f("fk_payments_submission_id_business_document_submissions"),
        "payments",
        type_="foreignkey",
    )
    op.drop_index(
        "uq_payments_one_succeeded_per_submission",
        table_name="payments",
        postgresql_where=sa.text("status = 'SUCCEEDED'"),
    )
    op.drop_index(op.f("ix_payments_submission_id"), table_name="payments")
    op.drop_column("payments", "submission_id")
    op.drop_constraint(
        op.f("fk_document_verifications_run_id_verification_runs"),
        "document_verifications",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_document_verifications_run_id"), table_name="document_verifications")
    op.drop_column("document_verifications", "run_id")
    op.drop_constraint(
        op.f("fk_conversations_trade_request_id_trade_requests"),
        "conversations",
        type_="foreignkey",
    )
    op.drop_constraint(op.f("uq_conversations_trade_request_id"), "conversations", type_="unique")
    op.drop_column("conversations", "trade_request_id")
    op.drop_index(op.f("ix_document_download_logs_share_id"), table_name="document_download_logs")
    op.drop_table("document_download_logs")
    op.drop_index(
        "uq_document_shares_live",
        table_name="document_shares",
        postgresql_where=sa.text("status <> 'REVOKED'"),
    )
    op.drop_index("ix_document_shares_sender", table_name="document_shares")
    op.drop_index("ix_document_shares_recipient", table_name="document_shares")
    op.drop_index(op.f("ix_document_shares_import_request_id"), table_name="document_shares")
    op.drop_index(op.f("ix_document_shares_document_id"), table_name="document_shares")
    op.drop_table("document_shares")
    op.drop_index(op.f("ix_trade_request_items_trade_request_id"), table_name="trade_request_items")
    op.drop_index(op.f("ix_trade_request_items_product_id"), table_name="trade_request_items")
    op.drop_table("trade_request_items")
    op.drop_index("ix_verification_runs_order", table_name="verification_runs")
    op.drop_table("verification_runs")
    op.drop_index("ix_trade_requests_importer", table_name="trade_requests")
    op.drop_index("ix_trade_requests_exporter", table_name="trade_requests")
    op.drop_table("trade_requests")
    op.drop_index(
        "uq_business_document_submissions_open",
        table_name="business_document_submissions",
        postgresql_where=sa.text("status IN ('REQUESTED', 'DRAFT', 'SUBMITTED', 'UNDER_REVIEW')"),
    )
    op.drop_index(
        op.f("ix_business_document_submissions_user_id"), table_name="business_document_submissions"
    )
    op.drop_index(
        "ix_business_document_submissions_queue", table_name="business_document_submissions"
    )
    op.drop_index(
        op.f("ix_business_document_submissions_application_id"),
        table_name="business_document_submissions",
    )
    op.drop_table("business_document_submissions")
    op.drop_index("ix_trade_activities_feed", table_name="trade_activities")
    op.drop_table("trade_activities")
    op.drop_index(op.f("ix_exporter_products_hs_code"), table_name="exporter_products")
    op.drop_index(op.f("ix_exporter_products_exporter_id"), table_name="exporter_products")
    op.drop_index("ix_exporter_products_discovery", table_name="exporter_products")
    op.drop_table("exporter_products")
    op.execute(sa.schema.DropSequence(sa.Sequence("trade_request_reference_seq")))
    op.execute(sa.schema.DropSequence(sa.Sequence("product_reference_seq")))
    for name in NEW_ENUMS:
        op.execute(f"DROP TYPE IF EXISTS {name}")
