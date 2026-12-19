"""Messaging endpoints for business accounts. Only participants can reach a conversation;
anyone else, administrators included, gets 404."""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status

from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.models.messaging import MAX_MESSAGE_LENGTH
from app.schemas.messaging import (
    ChatMessageOut,
    ConversationIn,
    ConversationOut,
    MessageIn,
    MessagePage,
    ReadOut,
    ReferenceableDocumentOut,
)
from app.services import messaging_service

router = APIRouter(tags=["messages"])

SEND_LIMITS = ["30/minute"]


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(user: VerifiedBusiness, db: DbSession) -> list[ConversationOut]:
    return await messaging_service.list_conversations(db, user)


@router.post("/conversations", response_model=ConversationOut)
async def open_conversation(
    data: ConversationIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ConversationOut:
    """Returns the existing conversation if there is one; creates it otherwise."""
    enforce("conversation_open", ["30/minute"], str(user.id))
    return await messaging_service.open_conversation(db, user, data, client.ip)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
async def get_conversation(
    conversation_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> ConversationOut:
    return await messaging_service.get_conversation(db, user, conversation_id)


@router.get("/conversations/{conversation_id}/messages", response_model=MessagePage)
async def list_messages(
    conversation_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    before: Annotated[uuid.UUID | None, Query()] = None,
) -> MessagePage:
    return await messaging_service.messages_page(db, user, conversation_id, before)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=ChatMessageOut,
    status_code=status.HTTP_201_CREATED,
)
async def send_message(
    conversation_id: uuid.UUID,
    data: MessageIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ChatMessageOut:
    enforce("message_send", SEND_LIMITS, str(user.id))
    return await messaging_service.send_message(db, user, conversation_id, data, client.ip)


@router.post(
    "/conversations/{conversation_id}/attachments",
    response_model=ChatMessageOut,
    status_code=status.HTTP_201_CREATED,
)
async def send_attachment(
    conversation_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    file: Annotated[UploadFile, File()],
    body: Annotated[str, Form(max_length=MAX_MESSAGE_LENGTH)] = "",
) -> ChatMessageOut:
    enforce("message_send", SEND_LIMITS, str(user.id))
    return await messaging_service.send_upload(
        db, user, conversation_id, file, body.strip(), client.ip
    )


@router.get(
    "/conversations/{conversation_id}/attachments/{attachment_id}/file",
    response_class=Response,
)
async def download_attachment(
    conversation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> Response:
    data, item = await messaging_service.read_attachment(
        db, user, conversation_id, attachment_id, client.ip
    )
    return attachment(data, item.content_type, item.filename)


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}", response_model=ChatMessageOut
)
async def delete_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ChatMessageOut:
    return await messaging_service.delete_message(db, user, conversation_id, message_id, client.ip)


@router.post("/conversations/{conversation_id}/read", response_model=ReadOut)
async def mark_read(conversation_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> ReadOut:
    return await messaging_service.mark_read(db, user, conversation_id)


@router.get(
    "/conversations/{conversation_id}/documents", response_model=list[ReferenceableDocumentOut]
)
async def referenceable_documents(
    conversation_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> list[ReferenceableDocumentOut]:
    """Document Center files the caller may share in this conversation."""
    return await messaging_service.referenceable_documents(db, user, conversation_id)
