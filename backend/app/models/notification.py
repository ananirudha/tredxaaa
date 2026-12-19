"""In-app notifications, settings stored in the database, and server-side AI job records."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Enum,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow
from app.models.enums import AiJobKind, AiJobStatus


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        # One notification per recipient and event: re-running an event never duplicates it.
        UniqueConstraint(
            "recipient_id",
            "kind",
            "entity_id",
            "event_key",
            name="uq_notifications_recipient_event",
        ),
        Index("ix_notifications_inbox", "recipient_id", "read_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(String(1000), default="", server_default="")
    link: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    entity_type: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(64), default="", server_default="")
    event_key: Mapped[str] = mapped_column(String(100), default="", server_default="")
    read_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class NotificationPreference(Base):
    """Whether a notification kind is also sent by email. No row = the kind's default."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(50), primary_key=True)
    email: Mapped[bool]


class PlatformSetting(Base):
    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class AiJob(Base):
    """One call to an external AI service, made by the server after the request commits."""

    __tablename__ = "ai_jobs"
    __table_args__ = (Index("ix_ai_jobs_kind_status_queued", "kind", "status", "queued_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[AiJobKind] = mapped_column(Enum(AiJobKind, name="ai_job_kind"))
    status: Mapped[AiJobStatus] = mapped_column(
        Enum(AiJobStatus, name="ai_job_status"), default=AiJobStatus.QUEUED, index=True
    )
    service: Mapped[str] = mapped_column(String(50))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    entity_type: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    # What to send (ids only, never file contents) and the parsed, validated result.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    queued_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    http_status: Mapped[int | None] = mapped_column(SmallInteger)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(1000))
    attempt: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    retry_of: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("ai_jobs.id", ondelete="SET NULL")
    )
