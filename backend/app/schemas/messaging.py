"""Messaging schemas. Message bodies are plain text (never HTML) of at most 5000 characters."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.models.messaging import MAX_MESSAGE_LENGTH
from app.schemas.common import StrictModel


class ConversationIn(StrictModel):
    kind: Literal["DIRECT", "IMPORT_REQUEST", "ASSIGNMENT", "TRADE_REQUEST"]
    import_request_id: uuid.UUID | None = None
    assignment_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    trade_request_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _target(self) -> "ConversationIn":
        needed = {
            "DIRECT": ("user_id", self.user_id),
            "IMPORT_REQUEST": ("import_request_id", self.import_request_id),
            "ASSIGNMENT": ("assignment_id", self.assignment_id),
            "TRADE_REQUEST": ("trade_request_id", self.trade_request_id),
        }[self.kind]
        if needed[1] is None:
            raise ValueError(f"{needed[0]} is required for a {self.kind} conversation.")
        return self


Body = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_MESSAGE_LENGTH)]


class MessageIn(StrictModel):
    body: Body = ""
    # TERMS_PROPOSED is reserved until quotation terms exist; the service refuses it.
    kind: Literal["TEXT", "TERMS_PROPOSED"] = "TEXT"
    document_version_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def _content(self) -> "MessageIn":
        if not self.body and not self.document_version_ids:
            raise ValueError("Write a message or attach a document.")
        return self


class ParticipantOut(BaseModel):
    user_id: uuid.UUID
    name: str
    company: str
    role: str
    last_read_at: datetime | None
    is_me: bool


class LinkedRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    status: str
    port_of_entry: str


class LinkedTradeRequestOut(BaseModel):
    id: uuid.UUID
    reference: str
    status: str
    status_label: str


class LastMessageOut(BaseModel):
    preview: str
    kind: str
    is_mine: bool
    deleted: bool
    created_at: datetime


class ConversationOut(BaseModel):
    id: uuid.UUID
    kind: str
    kind_label: str
    title: str
    counterpart: ParticipantOut | None
    participants: list[ParticipantOut]
    unread_count: int
    last_message: LastMessageOut | None
    last_message_at: datetime | None
    import_request: LinkedRequestOut | None
    trade_request: LinkedTradeRequestOut | None = None
    assignment_id: uuid.UUID | None
    can_send: bool
    can_reference_documents: bool
    created_at: datetime


class AttachmentOut(BaseModel):
    id: uuid.UUID
    kind: str  # UPLOAD or DOCUMENT
    filename: str
    content_type: str
    size: int
    document_label: str | None
    version: int | None
    available: bool  # whether the caller may download it right now


class ChatMessageOut(BaseModel):
    id: uuid.UUID
    sender_id: uuid.UUID | None
    sender_company: str | None
    is_mine: bool
    kind: str
    body: str
    created_at: datetime
    deleted: bool
    can_delete_until: datetime | None
    attachments: list[AttachmentOut]


class MessagePage(BaseModel):
    items: list[ChatMessageOut]
    has_more: bool
    next_before: uuid.UUID | None
    participants: list[ParticipantOut]


class ReadOut(BaseModel):
    unread_count: int
    last_read_at: datetime


class ReferenceableDocumentOut(BaseModel):
    document_id: uuid.UUID
    version_id: uuid.UUID
    label: str
    filename: str
    version: int
    size: int
