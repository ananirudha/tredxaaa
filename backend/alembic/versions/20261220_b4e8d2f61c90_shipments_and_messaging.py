"""Shipments with an append-only event history, and messaging (conversations,
participants, messages, attachments).

shipment_events refuses UPDATE and DELETE (trigger), except ON DELETE SET NULL of a referenced
user or document and the cascade when its shipment is removed.

Revision ID: b4e8d2f61c90
Revises: a7c3e91b2d45
Create Date: 2026-12-20 02:45:15.303153
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b4e8d2f61c90"
down_revision: str | None = "a7c3e91b2d45"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS_TRIGGER_FUNCTION = """
CREATE OR REPLACE FUNCTION shipment_events_append_only() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       AND (to_jsonb(NEW) - 'reported_by' - 'document_id')
           = (to_jsonb(OLD) - 'reported_by' - 'document_id')
       AND (NEW.reported_by IS NULL OR NEW.reported_by IS NOT DISTINCT FROM OLD.reported_by)
       AND (NEW.document_id IS NULL OR NEW.document_id IS NOT DISTINCT FROM OLD.document_id) THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM shipments WHERE id = OLD.shipment_id) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'shipment_events is append-only' USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;
"""

ENUMS = (
    "attachment_kind",
    "message_kind",
    "conversation_kind",
    "shipment_event_source",
    "shipment_milestone",
)


def upgrade() -> None:
    op.create_table(
        "shipments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("import_request_id", sa.Uuid(), nullable=False),
        sa.Column("carrier", sa.String(length=200), nullable=True),
        sa.Column("bill_of_lading_number", sa.String(length=100), nullable=True),
        sa.Column("vessel_name", sa.String(length=200), nullable=True),
        sa.Column("voyage_number", sa.String(length=100), nullable=True),
        sa.Column(
            "container_numbers",
            postgresql.ARRAY(sa.String(length=20)),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("port_of_loading", sa.String(length=200), nullable=True),
        sa.Column("port_of_discharge", sa.String(length=200), nullable=True),
        sa.Column("etd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("atd", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eta", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ata", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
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
            ["import_request_id"],
            ["import_requests.id"],
            name=op.f("fk_shipments_import_request_id_import_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_shipments_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipments")),
        sa.UniqueConstraint("import_request_id", name=op.f("uq_shipments_import_request_id")),
    )
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("DIRECT", "IMPORT_REQUEST", "ASSIGNMENT", name="conversation_kind"),
            nullable=False,
        ),
        sa.Column("import_request_id", sa.Uuid(), nullable=True),
        sa.Column("assignment_id", sa.Uuid(), nullable=True),
        sa.Column("direct_key", sa.String(length=80), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'IMPORT_REQUEST' AND import_request_id IS NOT NULL AND assignment_id IS NULL AND direct_key IS NULL) OR (kind = 'ASSIGNMENT' AND assignment_id IS NOT NULL AND direct_key IS NULL) OR (kind = 'DIRECT' AND direct_key IS NOT NULL AND import_request_id IS NULL AND assignment_id IS NULL)",
            name=op.f("ck_conversations_kind_links"),
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["cnf_assignments.id"],
            name=op.f("fk_conversations_assignment_id_cnf_assignments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_conversations_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["import_request_id"],
            ["import_requests.id"],
            name=op.f("fk_conversations_import_request_id_import_requests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversations")),
        sa.UniqueConstraint("direct_key", name=op.f("uq_conversations_direct_key")),
    )
    op.create_index(
        op.f("ix_conversations_assignment_id"), "conversations", ["assignment_id"], unique=False
    )
    op.create_index(
        op.f("ix_conversations_import_request_id"),
        "conversations",
        ["import_request_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_conversations_last_message_at"), "conversations", ["last_message_at"], unique=False
    )
    op.create_index(
        "uq_conversations_assignment",
        "conversations",
        ["assignment_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'ASSIGNMENT'"),
    )
    op.create_index(
        "uq_conversations_import_request",
        "conversations",
        ["import_request_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'IMPORT_REQUEST'"),
    )
    op.create_table(
        "shipment_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column(
            "milestone",
            sa.Enum(
                "BOOKED",
                "DEPARTED",
                "IN_TRANSIT",
                "ARRIVED_AT_PORT",
                "CUSTOMS_CLEARANCE",
                "RELEASED",
                "DELIVERED",
                "OTHER",
                name="shipment_milestone",
            ),
            nullable=False,
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=2000), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column(
            "source",
            sa.Enum("IMPORTER", "EXPORTER", "CNF_AGENT", "OFFICIAL", name="shipment_event_source"),
            nullable=False,
        ),
        sa.Column("reported_by", sa.Uuid(), nullable=True),
        sa.Column("reporter_company", sa.String(length=200), nullable=False),
        sa.Column("verified", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["trade_documents.id"],
            name=op.f("fk_shipment_events_document_id_trade_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reported_by"],
            ["users.id"],
            name=op.f("fk_shipment_events_reported_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_events_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_events")),
    )
    op.create_index(
        op.f("ix_shipment_events_reported_by"), "shipment_events", ["reported_by"], unique=False
    )
    op.create_index(
        op.f("ix_shipment_events_shipment_id"), "shipment_events", ["shipment_id"], unique=False
    )
    op.create_index(
        "ix_shipment_events_timeline",
        "shipment_events",
        ["shipment_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "conversation_participants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "role",
            postgresql.ENUM(name="user_role", create_type=False),
            nullable=False,
        ),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("muted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "joined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_conversation_participants_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_conversation_participants_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_participants")),
        sa.UniqueConstraint("conversation_id", "user_id", name="uq_conversation_participants_user"),
    )
    op.create_index(
        op.f("ix_conversation_participants_conversation_id"),
        "conversation_participants",
        ["conversation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_conversation_participants_user_id"),
        "conversation_participants",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("sender_id", sa.Uuid(), nullable=True),
        sa.Column(
            "kind",
            sa.Enum("TEXT", "SYSTEM", "TERMS_PROPOSED", "FILE", name="message_kind"),
            nullable=False,
        ),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("char_length(body) <= 5000", name=op.f("ck_messages_body_length")),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["conversations.id"],
            name=op.f("fk_messages_conversation_id_conversations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sender_id"],
            ["users.id"],
            name=op.f("fk_messages_sender_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_messages")),
    )
    op.create_index(
        "ix_messages_conversation_created",
        "messages",
        ["conversation_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(op.f("ix_messages_sender_id"), "messages", ["sender_id"], unique=False)
    op.create_table(
        "message_attachments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Enum("UPLOAD", "DOCUMENT", name="attachment_kind"), nullable=False),
        sa.Column("storage_key", sa.String(length=255), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.CHAR(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(kind = 'UPLOAD' AND storage_key IS NOT NULL AND version_id IS NULL) OR (kind = 'DOCUMENT' AND version_id IS NOT NULL AND storage_key IS NULL)",
            name=op.f("ck_message_attachments_kind_source"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["trade_documents.id"],
            name=op.f("fk_message_attachments_document_id_trade_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_message_attachments_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["trade_document_versions.id"],
            name=op.f("fk_message_attachments_version_id_trade_document_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_attachments")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_message_attachments_storage_key")),
    )
    op.create_index(
        op.f("ix_message_attachments_message_id"),
        "message_attachments",
        ["message_id"],
        unique=False,
    )
    op.execute(EVENTS_TRIGGER_FUNCTION)
    op.execute(
        "CREATE TRIGGER shipment_events_append_only BEFORE UPDATE OR DELETE ON shipment_events "
        "FOR EACH ROW EXECUTE FUNCTION shipment_events_append_only()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS shipment_events_append_only ON shipment_events")
    op.execute("DROP FUNCTION IF EXISTS shipment_events_append_only()")
    op.drop_index(op.f("ix_message_attachments_message_id"), table_name="message_attachments")
    op.drop_table("message_attachments")
    op.drop_index(op.f("ix_messages_sender_id"), table_name="messages")
    op.drop_index("ix_messages_conversation_created", table_name="messages")
    op.drop_table("messages")
    op.drop_index(
        op.f("ix_conversation_participants_user_id"), table_name="conversation_participants"
    )
    op.drop_index(
        op.f("ix_conversation_participants_conversation_id"), table_name="conversation_participants"
    )
    op.drop_table("conversation_participants")
    op.drop_index("ix_shipment_events_timeline", table_name="shipment_events")
    op.drop_index(op.f("ix_shipment_events_shipment_id"), table_name="shipment_events")
    op.drop_index(op.f("ix_shipment_events_reported_by"), table_name="shipment_events")
    op.drop_table("shipment_events")
    op.drop_index(
        "uq_conversations_import_request",
        table_name="conversations",
        postgresql_where=sa.text("kind = 'IMPORT_REQUEST'"),
    )
    op.drop_index(
        "uq_conversations_assignment",
        table_name="conversations",
        postgresql_where=sa.text("kind = 'ASSIGNMENT'"),
    )
    op.drop_index(op.f("ix_conversations_last_message_at"), table_name="conversations")
    op.drop_index(op.f("ix_conversations_import_request_id"), table_name="conversations")
    op.drop_index(op.f("ix_conversations_assignment_id"), table_name="conversations")
    op.drop_table("conversations")
    op.drop_table("shipments")
    for name in ENUMS:
        op.execute(f"DROP TYPE IF EXISTS {name}")
