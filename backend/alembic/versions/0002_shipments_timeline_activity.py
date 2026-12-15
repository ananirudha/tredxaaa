"""shipments timeline activity

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-15 15:13:45.377570
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_counters",
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_company_counters_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("company_id", "name", name=op.f("pk_company_counters")),
    )
    op.create_table(
        "shipments",
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column("reference", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("product_description", sa.Text(), nullable=True),
        sa.Column("hs_code", sa.String(length=20), nullable=True),
        sa.Column("origin_country", sa.String(length=2), nullable=True),
        sa.Column("port_of_loading", sa.String(length=120), nullable=True),
        sa.Column("port_of_discharge", sa.String(length=120), nullable=True),
        sa.Column("destination", sa.String(length=200), nullable=True),
        sa.Column("incoterms", sa.String(length=10), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "PLANNED",
                "BOOKED",
                "IN_TRANSIT",
                "ARRIVED",
                "CLEARANCE_IN_PROGRESS",
                "DELIVERED",
                "CANCELLED",
                name="shipment_status",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("estimated_departure", sa.Date(), nullable=True),
        sa.Column("actual_departure", sa.Date(), nullable=True),
        sa.Column("estimated_arrival", sa.Date(), nullable=True),
        sa.Column("actual_arrival", sa.Date(), nullable=True),
        sa.Column("is_priority", sa.Boolean(), nullable=False),
        sa.Column("priority_set_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_shipments_company_id_companies"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_shipments_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipments")),
        sa.UniqueConstraint("company_id", "reference", name="uq_shipments_company_reference"),
    )
    op.create_index("ix_shipments_company_created", "shipments", ["company_id", "created_at"], unique=False)
    op.create_index("ix_shipments_company_status", "shipments", ["company_id", "status"], unique=False)
    op.create_table(
        "activity_events",
        sa.Column("company_id", sa.UUID(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("shipment_id", sa.UUID(), nullable=True),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("actor_label", sa.String(length=200), nullable=False),
        sa.Column("target_type", sa.String(length=40), nullable=True),
        sa.Column("target_id", sa.UUID(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_activity_events_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name=op.f("fk_activity_events_company_id_companies"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_activity_events_shipment_id_shipments"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_activity_events")),
    )
    op.create_index(
        "ix_activity_events_company_time", "activity_events", ["company_id", "occurred_at"], unique=False
    )
    op.create_index(op.f("ix_activity_events_shipment_id"), "activity_events", ["shipment_id"], unique=False)
    op.create_table(
        "shipment_milestones",
        sa.Column("shipment_id", sa.UUID(), nullable=False),
        sa.Column(
            "stage",
            sa.Enum(
                "REQUEST_CREATED",
                "EXPORTER_MATCHED",
                "ORDER_CONFIRMED",
                "DOCUMENTS_REVIEW",
                "CNF_CLEARANCE",
                "SHIPMENT_DELIVERY",
                name="timeline_stage",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "IN_PROGRESS",
                "COMPLETED",
                "BLOCKED",
                "NOT_APPLICABLE",
                name="milestone_status",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("responsible_party", sa.String(length=200), nullable=True),
        sa.Column("updated_by_user_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_milestones_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name=op.f("fk_shipment_milestones_updated_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_milestones")),
        sa.UniqueConstraint("shipment_id", "stage", name="uq_shipment_milestones_stage"),
    )
    op.create_table(
        "shipment_parties",
        sa.Column("shipment_id", sa.UUID(), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "EXPORTER",
                "IMPORTER",
                "CONSIGNEE",
                "NOTIFY_PARTY",
                "CNF_AGENT",
                "SHIPPING_LINE",
                "ISSUING_BANK",
                "INSURER",
                name="party_role",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("linked_company_id", sa.UUID(), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("contact_email", sa.String(length=320), nullable=True),
        sa.Column("contact_phone", sa.String(length=40), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["linked_company_id"],
            ["companies.id"],
            name=op.f("fk_shipment_parties_linked_company_id_companies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_parties_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_parties")),
    )
    op.create_index(
        op.f("ix_shipment_parties_shipment_id"), "shipment_parties", ["shipment_id"], unique=False
    )
    op.create_table(
        "shipment_status_events",
        sa.Column("shipment_id", sa.UUID(), nullable=False),
        sa.Column(
            "from_status",
            sa.Enum(
                "PLANNED",
                "BOOKED",
                "IN_TRANSIT",
                "ARRIVED",
                "CLEARANCE_IN_PROGRESS",
                "DELIVERED",
                "CANCELLED",
                name="shipment_status",
                native_enum=False,
                length=40,
            ),
            nullable=True,
        ),
        sa.Column(
            "to_status",
            sa.Enum(
                "PLANNED",
                "BOOKED",
                "IN_TRANSIT",
                "ARRIVED",
                "CLEARANCE_IN_PROGRESS",
                "DELIVERED",
                "CANCELLED",
                name="shipment_status",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "source",
            sa.Enum("USER", "SYSTEM", "INTEGRATION", name="event_source", native_enum=False, length=40),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_shipment_status_events_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_status_events_shipment_id_shipments"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_status_events")),
    )
    op.create_index(
        op.f("ix_shipment_status_events_shipment_id"), "shipment_status_events", ["shipment_id"], unique=False
    )
    op.create_table(
        "shipment_milestone_events",
        sa.Column("milestone_id", sa.UUID(), nullable=False),
        sa.Column(
            "from_status",
            sa.Enum(
                "PENDING",
                "IN_PROGRESS",
                "COMPLETED",
                "BLOCKED",
                "NOT_APPLICABLE",
                name="milestone_status",
                native_enum=False,
                length=40,
            ),
            nullable=True,
        ),
        sa.Column(
            "to_status",
            sa.Enum(
                "PENDING",
                "IN_PROGRESS",
                "COMPLETED",
                "BLOCKED",
                "NOT_APPLICABLE",
                name="milestone_status",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "source",
            sa.Enum("USER", "SYSTEM", "INTEGRATION", name="event_source", native_enum=False, length=40),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_shipment_milestone_events_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["milestone_id"],
            ["shipment_milestones.id"],
            name=op.f("fk_shipment_milestone_events_milestone_id_shipment_milestones"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_milestone_events")),
    )
    op.create_index(
        op.f("ix_shipment_milestone_events_milestone_id"),
        "shipment_milestone_events",
        ["milestone_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_shipment_milestone_events_milestone_id"), table_name="shipment_milestone_events")
    op.drop_table("shipment_milestone_events")
    op.drop_index(op.f("ix_shipment_status_events_shipment_id"), table_name="shipment_status_events")
    op.drop_table("shipment_status_events")
    op.drop_index(op.f("ix_shipment_parties_shipment_id"), table_name="shipment_parties")
    op.drop_table("shipment_parties")
    op.drop_table("shipment_milestones")
    op.drop_index(op.f("ix_activity_events_shipment_id"), table_name="activity_events")
    op.drop_index("ix_activity_events_company_time", table_name="activity_events")
    op.drop_table("activity_events")
    op.drop_index("ix_shipments_company_status", table_name="shipments")
    op.drop_index("ix_shipments_company_created", table_name="shipments")
    op.drop_table("shipments")
    op.drop_table("company_counters")
