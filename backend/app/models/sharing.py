"""Explicit document shares between the two parties of an order, their download history,
and the exporter's AI Check runs.

A share points at one stored version of the sender's document: the file is never copied, and
revoking a share leaves the original untouched.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Enum, ForeignKey, Index, Integer, String, Uuid, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow
from app.models.enums import ShareStatus, VerificationRunStatus


class DocumentShare(Base):
    __tablename__ = "document_shares"
    __table_args__ = (
        # One live share of a version per recipient; a revoked share may be shared again.
        Index(
            "uq_document_shares_live",
            "version_id",
            "recipient_id",
            unique=True,
            postgresql_where=text("status <> 'REVOKED'"),
        ),
        Index("ix_document_shares_recipient", "recipient_id", "shared_at"),
        Index("ix_document_shares_sender", "sender_id", "shared_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_documents.id", ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("trade_document_versions.id", ondelete="CASCADE")
    )
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), index=True
    )
    trade_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trade_requests.id", ondelete="SET NULL")
    )
    sender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    sender_company: Mapped[str] = mapped_column(String(200))
    recipient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    recipient_company: Mapped[str] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(String(500), default="", server_default="")
    status: Mapped[ShareStatus] = mapped_column(
        Enum(ShareStatus, name="share_status"),
        default=ShareStatus.SHARED,
        server_default=ShareStatus.SHARED.value,
    )
    shared_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    first_downloaded_at: Mapped[datetime | None]
    last_downloaded_at: Mapped[datetime | None]
    download_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class DocumentDownloadLog(Base):
    """Append-only: one row per download of a shared document."""

    __tablename__ = "document_download_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    share_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_shares.id", ondelete="CASCADE"), index=True
    )
    downloaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    downloaded_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class VerificationRun(Base):
    """One AI Check of the available documents of an order, as the exporter saw them.

    `items` lists every version that took part (own uploads and received shares) and is never
    rewritten; `results` holds each version's outcome. Runs are never overwritten."""

    __tablename__ = "verification_runs"
    __table_args__ = (Index("ix_verification_runs_order", "import_request_id", "owner_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    import_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE")
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    ai_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL")
    )
    status: Mapped[VerificationRunStatus] = mapped_column(
        Enum(VerificationRunStatus, name="verification_run_status"),
        default=VerificationRunStatus.PROCESSING,
    )
    engine: Mapped[str | None] = mapped_column(String(32))
    categories: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    results: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Documents that may still be needed: reported, never counted as defects.
    possibly_missing: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    error_message: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    finished_at: Mapped[datetime | None]
