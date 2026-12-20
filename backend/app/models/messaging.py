"""Conversations between trade parties: participants, plain-text messages and attachments.

Uniqueness is enforced in the database so concurrent "open conversation" calls converge:
one IMPORT_REQUEST conversation per request, one ASSIGNMENT conversation per assignment and
one DIRECT conversation per unordered pair of users (direct_key = "<smaller id>:<larger id>")
and one conversation per trade request. When a trade request is accepted its conversation
becomes the order's IMPORT_REQUEST conversation (same row, so no message is lost).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow
from app.models.enums import AttachmentKind, ConversationKind, MessageKind, Role

MAX_MESSAGE_LENGTH = 5000


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index(
            "uq_conversations_import_request",
            "import_request_id",
            unique=True,
            postgresql_where=text("kind = 'IMPORT_REQUEST'"),
        ),
        Index(
            "uq_conversations_assignment",
            "assignment_id",
            unique=True,
            postgresql_where=text("kind = 'ASSIGNMENT'"),
        ),
        CheckConstraint(
            "(kind = 'IMPORT_REQUEST' AND import_request_id IS NOT NULL AND assignment_id IS NULL"
            " AND direct_key IS NULL)"
            " OR (kind = 'ASSIGNMENT' AND assignment_id IS NOT NULL AND direct_key IS NULL"
            " AND trade_request_id IS NULL)"
            " OR (kind = 'DIRECT' AND direct_key IS NOT NULL AND import_request_id IS NULL"
            " AND assignment_id IS NULL AND trade_request_id IS NULL)"
            " OR (kind = 'TRADE_REQUEST' AND trade_request_id IS NOT NULL"
            " AND import_request_id IS NULL AND assignment_id IS NULL AND direct_key IS NULL)",
            name="kind_links",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    kind: Mapped[ConversationKind] = mapped_column(Enum(ConversationKind, name="conversation_kind"))
    import_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_requests.id", ondelete="CASCADE"), index=True
    )
    assignment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cnf_assignments.id", ondelete="CASCADE"), index=True
    )
    direct_key: Mapped[str | None] = mapped_column(String(80), unique=True)
    # One negotiation per trade request; kept when it turns into the order's conversation.
    trade_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trade_requests.id", ondelete="CASCADE"), unique=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    last_message_at: Mapped[datetime | None] = mapped_column(index=True)


class ConversationParticipant(Base):
    __tablename__ = "conversation_participants"
    __table_args__ = (
        UniqueConstraint("conversation_id", "user_id", name="uq_conversation_participants_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[Role] = mapped_column(Enum(Role, name="user_role", create_type=False))
    last_read_at: Mapped[datetime | None]
    muted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    joined_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at", "id"),
        CheckConstraint(f"char_length(body) <= {MAX_MESSAGE_LENGTH}", name="body_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    # Null for system messages.
    sender_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[MessageKind] = mapped_column(Enum(MessageKind, name="message_kind"))
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
    deleted_at: Mapped[datetime | None]


class MessageAttachment(Base):
    """An uploaded file (in storage, never in the database) or a reference to an existing
    Document Center version (never copied; access is re-checked on every download)."""

    __tablename__ = "message_attachments"
    __table_args__ = (
        CheckConstraint(
            "(kind = 'UPLOAD' AND storage_key IS NOT NULL AND version_id IS NULL)"
            " OR (kind = 'DOCUMENT' AND version_id IS NOT NULL AND storage_key IS NULL)",
            name="kind_source",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[AttachmentKind] = mapped_column(Enum(AttachmentKind, name="attachment_kind"))
    storage_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trade_documents.id", ondelete="CASCADE")
    )
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trade_document_versions.id", ondelete="CASCADE")
    )
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str | None] = mapped_column(CHAR(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), default=utcnow)
