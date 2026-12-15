import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.deps import DbSession, Principal, require
from app.core.permissions import Permission
from app.schemas.messaging import ConversationOut, CreateConversation, MessageOut, MessagesUnread, PostMessage
from app.services import messaging as service

router = APIRouter(prefix="/conversations", tags=["messages"])

# Importer staff and C&F reviewers both use messages; the service decides what each may see.
Anyone = Annotated[Principal, Depends(require(Permission.PROFILE_MANAGE))]


@router.get("", response_model=list[ConversationOut])
def list_conversations(principal: Anyone, db: DbSession):
    """Your conversations, most recent first, with unread counts."""
    return service.list_conversations(db, principal)


@router.get("/unread-count", response_model=MessagesUnread)
def unread(principal: Anyone, db: DbSession) -> MessagesUnread:
    return MessagesUnread(conversations=service.unread_total(db, principal))


@router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
def create_conversation(body: CreateConversation, principal: Anyone, db: DbSession):
    """Start a team thread, or open the thread on a human review (returns the existing one if any)."""
    return service.create(db, principal, body)


@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(conversation_id: uuid.UUID, principal: Anyone, db: DbSession):
    return service.get(db, principal, conversation_id)


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
def list_messages(conversation_id: uuid.UUID, principal: Anyone, db: DbSession):
    """The latest 300 messages, oldest first."""
    return service.messages(db, principal, conversation_id)


@router.post("/{conversation_id}/messages", response_model=MessageOut, status_code=status.HTTP_201_CREATED)
def post_message(conversation_id: uuid.UUID, body: PostMessage, principal: Anyone, db: DbSession):
    return service.post(db, principal, conversation_id, body.body)


@router.post("/{conversation_id}/read", response_model=ConversationOut)
def mark_read(conversation_id: uuid.UUID, principal: Anyone, db: DbSession):
    return service.mark_read(db, principal, conversation_id)
