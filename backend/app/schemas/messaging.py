import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import ConversationKind


class CreateConversation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: ConversationKind = ConversationKind.TEAM
    subject: str | None = Field(default=None, max_length=200)
    shipment_id: uuid.UUID | None = None
    review_request_id: uuid.UUID | None = None


class PostMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)


class ConversationOut(BaseModel):
    id: uuid.UUID
    kind: ConversationKind
    subject: str
    counterpart: str
    shipment_id: uuid.UUID | None
    shipment_reference: str | None
    review_request_id: uuid.UUID | None
    review_reference: str | None
    last_message_preview: str | None
    last_message_sender: str | None
    last_message_at: datetime | None
    unread: int
    can_post: bool
    created_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    body: str
    sender_name: str
    sender_company: str | None
    mine: bool
    from_my_company: bool
    created_at: datetime


class MessagesUnread(BaseModel):
    conversations: int
