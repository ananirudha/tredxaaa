"""Messaging between trade parties.

Conversations:
- IMPORT_REQUEST: the importer and the exporter whose link is CONFIRMED (a confirmed link is
  permanent, so a later exporter can never read an earlier one's messages);
- ASSIGNMENT: the importer and the C&F agent of an ACCEPTED or COMPLETED assignment;
- DIRECT: two verified businesses, one per unordered pair;
- TRADE_REQUEST: the exporter and importer of a trade request, for negotiating before an
  order exists. When the request is accepted the same row becomes the order's IMPORT_REQUEST
  conversation, so the whole negotiation stays with the order and nothing is duplicated.
Only participants can read a conversation; anyone else, administrators included, gets 404.
Creation is race-safe: the database's unique keys decide, and every caller gets the same row.

Messages are plain text, soft-deleted by their sender within 15 minutes. Attachments are
uploads (stored with storage.py, same checks as trade documents, 10 MB) or references to a
Document Center version, never copied, with access re-checked on every download.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import UploadFile
from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import VERIFIED_BUSINESS_STATUSES
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    AssignmentStatus,
    AttachmentKind,
    BusinessApplication,
    CnfAssignment,
    Conversation,
    ConversationKind,
    ConversationParticipant,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    Message,
    MessageAttachment,
    MessageKind,
    Role,
    TradeDocument,
    TradeDocumentVersion,
    TradeRequest,
    TradeRequestStatus,
    User,
)
from app.models.enums import SELF_REGISTER_ROLES, DocumentParty
from app.schemas.common import (
    CONVERSATION_KIND_LABELS,
    PORT_LABELS,
    TRADE_DOCUMENT_LABELS,
    role_display,
)
from app.schemas.messaging import (
    AttachmentOut,
    ChatMessageOut,
    ConversationIn,
    ConversationOut,
    LastMessageOut,
    LinkedRequestOut,
    LinkedTradeRequestOut,
    MessageIn,
    MessagePage,
    ParticipantOut,
    ReadOut,
    ReferenceableDocumentOut,
)
from app.services import audit_service, notification_service, trade_service
from app.services.uploads import read_file, store_upload

PAGE_SIZE = 30
DELETE_WINDOW = timedelta(minutes=15)
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
AGENT_ACCESS = (AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED)


def _not_found(what: str = "Conversation") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def _is_verified_business(user: User | None) -> bool:
    return (
        user is not None
        and user.role in SELF_REGISTER_ROLES
        and user.verification_status in VERIFIED_BUSINESS_STATUSES
        and user.account_status is AccountStatus.ACTIVE
    )


# ---- relationships -------------------------------------------------------------------------


@dataclass
class Target:
    kind: ConversationKind
    import_request_id: uuid.UUID | None
    assignment_id: uuid.UUID | None
    direct_key: str | None
    members: list[User]
    trade_request_id: uuid.UUID | None = None


async def _request_target(db: AsyncSession, user: User, request_id: uuid.UUID) -> Target:
    request = await db.get(ImportRequest, request_id)
    if request is None:
        raise _not_found("Import request")
    link = await db.scalar(
        select(ImportRequestExporter).where(ImportRequestExporter.import_request_id == request.id)
    )
    is_importer = request.importer_id == user.id
    is_exporter = link is not None and link.exporter_id == user.id
    if not (is_importer or is_exporter):
        raise _not_found("Import request")
    if link is None or link.status is not ExporterLinkStatus.CONFIRMED:
        raise AppError(
            409,
            "EXPORTER_NOT_CONFIRMED",
            "Messaging opens once the exporter has confirmed this import request.",
        )
    importer = await db.get(User, request.importer_id)
    exporter = await db.get(User, link.exporter_id)
    if importer is None or exporter is None:  # pragma: no cover - RESTRICT foreign keys
        raise _not_found("Import request")
    return Target(ConversationKind.IMPORT_REQUEST, request.id, None, None, [importer, exporter])


async def _assignment_target(db: AsyncSession, user: User, assignment_id: uuid.UUID) -> Target:
    assignment = await db.get(CnfAssignment, assignment_id)
    if assignment is None or user.id not in (assignment.importer_id, assignment.agent_id):
        raise _not_found("Assignment")
    if assignment.status not in AGENT_ACCESS:
        raise AppError(
            409,
            "ASSIGNMENT_NOT_ACTIVE",
            "Messaging opens once the agent has accepted the assignment.",
        )
    importer = await db.get(User, assignment.importer_id)
    agent = await db.get(User, assignment.agent_id)
    if importer is None or agent is None:  # pragma: no cover - RESTRICT foreign keys
        raise _not_found("Assignment")
    return Target(
        ConversationKind.ASSIGNMENT,
        assignment.import_request_id,
        assignment.id,
        None,
        [importer, agent],
    )


async def _direct_target(db: AsyncSession, user: User, other_id: uuid.UUID) -> Target:
    if other_id == user.id:
        message = "You can't start a conversation with yourself."
        raise AppError(422, "VALIDATION_ERROR", message, {"user_id": message})
    other = await db.get(User, other_id)
    if not _is_verified_business(other) or other is None:
        raise _not_found("Business")
    low, high = sorted((str(user.id), str(other.id)))
    return Target(ConversationKind.DIRECT, None, None, f"{low}:{high}", [user, other])


TRADE_REQUEST_STATUS_LABELS = {
    TradeRequestStatus.PENDING: "Awaiting importer decision",
    TradeRequestStatus.ACCEPTED: "Accepted",
    TradeRequestStatus.REJECTED: "Rejected",
    TradeRequestStatus.CANCELLED: "Cancelled",
}


async def _trade_target(db: AsyncSession, user: User, trade_request_id: uuid.UUID) -> Target:
    trade = await db.get(TradeRequest, trade_request_id)
    if trade is None or user.id not in (trade.exporter_id, trade.importer_id):
        raise _not_found("Trade request")
    if trade.import_request_id is not None:  # accepted: the order's conversation
        return await _request_target(db, user, trade.import_request_id)
    importer = await db.get(User, trade.importer_id)
    exporter = await db.get(User, trade.exporter_id)
    if importer is None or exporter is None:  # pragma: no cover - RESTRICT foreign keys
        raise _not_found("Trade request")
    return Target(ConversationKind.TRADE_REQUEST, None, None, None, [importer, exporter], trade.id)


async def _target(db: AsyncSession, user: User, data: ConversationIn) -> Target:
    if data.kind == "IMPORT_REQUEST" and data.import_request_id:
        return await _request_target(db, user, data.import_request_id)
    if data.kind == "ASSIGNMENT" and data.assignment_id:
        return await _assignment_target(db, user, data.assignment_id)
    if data.kind == "DIRECT" and data.user_id:
        return await _direct_target(db, user, data.user_id)
    if data.kind == "TRADE_REQUEST" and data.trade_request_id:
        return await _trade_target(db, user, data.trade_request_id)
    raise AppError(422, "VALIDATION_ERROR", "Choose who the conversation is with.")


async def _can_send(db: AsyncSession, conversation: Conversation, user: User) -> bool:
    """The relationship that allowed the conversation must still hold."""
    if conversation.kind is ConversationKind.ASSIGNMENT:
        status = await db.scalar(
            select(CnfAssignment.status).where(CnfAssignment.id == conversation.assignment_id)
        )
        return status in AGENT_ACCESS
    if conversation.kind is ConversationKind.TRADE_REQUEST:
        trade_status = await db.scalar(
            select(TradeRequest.status).where(TradeRequest.id == conversation.trade_request_id)
        )
        if trade_status is not TradeRequestStatus.PENDING:
            return False
    others = await db.scalars(
        select(User)
        .join(ConversationParticipant, ConversationParticipant.user_id == User.id)
        .where(
            ConversationParticipant.conversation_id == conversation.id,
            ConversationParticipant.user_id != user.id,
        )
    )
    return all(_is_verified_business(o) for o in others)


# ---- create / access -------------------------------------------------------------------------


async def open_conversation(
    db: AsyncSession, user: User, data: ConversationIn, ip: str | None
) -> ConversationOut:
    target = await _target(db, user, data)
    inserted = await db.scalar(
        insert(Conversation)
        .values(
            id=uuid.uuid4(),
            kind=target.kind,
            import_request_id=target.import_request_id,
            assignment_id=target.assignment_id,
            direct_key=target.direct_key,
            trade_request_id=target.trade_request_id,
            created_by=user.id,
            created_at=now_utc(),
        )
        .on_conflict_do_nothing()
        .returning(Conversation.id)
    )
    if target.kind is ConversationKind.IMPORT_REQUEST:
        where = and_(
            Conversation.kind == target.kind,
            Conversation.import_request_id == target.import_request_id,
        )
    elif target.kind is ConversationKind.ASSIGNMENT:
        where = and_(
            Conversation.kind == target.kind, Conversation.assignment_id == target.assignment_id
        )
    elif target.kind is ConversationKind.TRADE_REQUEST:
        where = Conversation.trade_request_id == target.trade_request_id
    else:
        where = Conversation.direct_key == target.direct_key
    conversation = await db.scalar(select(Conversation).where(where).with_for_update())
    if conversation is None:  # pragma: no cover - inserted or already there
        raise RuntimeError("conversation is missing")
    await db.execute(
        insert(ConversationParticipant)
        .values(
            [
                {
                    "id": uuid.uuid4(),
                    "conversation_id": conversation.id,
                    "user_id": member.id,
                    "role": member.role,
                    "joined_at": now_utc(),
                }
                for member in target.members
            ]
        )
        .on_conflict_do_nothing(constraint="uq_conversation_participants_user")
    )
    if inserted is not None:
        audit_service.record(
            db,
            "conversation.created",
            actor_id=user.id,
            ip=ip,
            entity_type="conversation",
            entity_id=conversation.id,
            details={"kind": target.kind.value},
        )
    return (await conversations_out(db, user, [conversation]))[0]


async def _membership(
    db: AsyncSession, user: User, conversation_id: uuid.UUID, *, for_update: bool = False
) -> tuple[Conversation, ConversationParticipant]:
    stmt = (
        select(Conversation, ConversationParticipant)
        .join(
            ConversationParticipant,
            ConversationParticipant.conversation_id == Conversation.id,
        )
        .where(Conversation.id == conversation_id, ConversationParticipant.user_id == user.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    row = (await db.execute(stmt)).first()
    if row is None:
        raise _not_found()
    return row[0], row[1]


# ---- output ---------------------------------------------------------------------------------


async def _companies(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
    """user id -> (company, person's name)."""
    if not ids:
        return {}
    rows = await db.execute(
        select(User, BusinessApplication.company_name)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .where(User.id.in_(ids))
    )
    return {
        u.id: ((company or u.company_name or u.full_name)[:200], u.full_name) for u, company in rows
    }


async def conversations_out(
    db: AsyncSession, user: User, conversations: list[Conversation]
) -> list[ConversationOut]:
    if not conversations:
        return []
    ids = [c.id for c in conversations]
    members = list(
        (
            await db.execute(
                select(ConversationParticipant).where(
                    ConversationParticipant.conversation_id.in_(ids)
                )
            )
        ).scalars()
    )
    names = await _companies(db, {m.user_id for m in members})
    mine = {m.conversation_id: m for m in members if m.user_id == user.id}
    unread_rows = await db.execute(
        select(Message.conversation_id, func.count())
        .join(
            ConversationParticipant,
            and_(
                ConversationParticipant.conversation_id == Message.conversation_id,
                ConversationParticipant.user_id == user.id,
            ),
        )
        .where(
            Message.conversation_id.in_(ids),
            Message.deleted_at.is_(None),
            or_(Message.sender_id.is_(None), Message.sender_id != user.id),
            or_(
                ConversationParticipant.last_read_at.is_(None),
                Message.created_at > ConversationParticipant.last_read_at,
            ),
        )
        .group_by(Message.conversation_id)
    )
    unread = {cid: int(n) for cid, n in unread_rows}
    last_rows = await db.scalars(
        select(Message)
        .where(Message.conversation_id.in_(ids))
        .order_by(Message.conversation_id, Message.created_at.desc(), Message.id.desc())
        .ext(distinct_on(Message.conversation_id))
    )
    last = {m.conversation_id: m for m in last_rows}
    request_ids = {c.import_request_id for c in conversations if c.import_request_id}
    requests = {
        r.id: r
        for r in (
            await db.scalars(select(ImportRequest).where(ImportRequest.id.in_(request_ids)))
            if request_ids
            else []
        )
    }
    trade_ids = {c.trade_request_id for c in conversations if c.trade_request_id}
    trades = {
        t.id: t
        for t in (
            await db.scalars(select(TradeRequest).where(TradeRequest.id.in_(trade_ids)))
            if trade_ids
            else []
        )
    }
    out: list[ConversationOut] = []
    for c in conversations:
        trade = trades.get(c.trade_request_id) if c.trade_request_id else None
        people = [
            ParticipantOut(
                user_id=m.user_id,
                name=names.get(m.user_id, ("", ""))[1],
                company=names.get(m.user_id, ("Tradexa user", ""))[0],
                role=role_display(m.role),
                last_read_at=m.last_read_at,
                is_me=m.user_id == user.id,
            )
            for m in members
            if m.conversation_id == c.id
        ]
        counterpart = next((p for p in people if not p.is_me), None)
        request = requests.get(c.import_request_id) if c.import_request_id else None
        message = last.get(c.id)
        out.append(
            ConversationOut(
                id=c.id,
                kind=c.kind.value,
                kind_label=CONVERSATION_KIND_LABELS[c.kind],
                title=counterpart.company if counterpart else "Conversation",
                counterpart=counterpart,
                participants=people,
                unread_count=unread.get(c.id, 0) if c.id in mine else 0,
                last_message=(
                    LastMessageOut(
                        preview="" if message.deleted_at else _preview(message),
                        kind=message.kind.value,
                        is_mine=message.sender_id == user.id,
                        deleted=message.deleted_at is not None,
                        created_at=message.created_at,
                    )
                    if message
                    else None
                ),
                last_message_at=c.last_message_at,
                import_request=(
                    LinkedRequestOut(
                        id=request.id,
                        reference=request.reference,
                        title=request.title,
                        status=request.status.value,
                        port_of_entry=PORT_LABELS[request.port_of_entry],
                    )
                    if request
                    else None
                ),
                trade_request=(
                    LinkedTradeRequestOut(
                        id=trade.id,
                        reference=trade.reference,
                        status=trade.status.value,
                        status_label=TRADE_REQUEST_STATUS_LABELS[trade.status],
                    )
                    if trade
                    else None
                ),
                assignment_id=c.assignment_id,
                can_send=await _can_send(db, c, user),
                can_reference_documents=c.import_request_id is not None
                and user.role in (Role.IMPORTER, Role.CNF_AGENT),
                created_at=c.created_at,
            )
        )
    return out


def _preview(message: Message) -> str:
    text = " ".join(message.body.split())
    if not text and message.kind is MessageKind.FILE:
        return "Shared a file"
    return text[:140]


async def list_conversations(db: AsyncSession, user: User) -> list[ConversationOut]:
    conversations = list(
        await db.scalars(
            select(Conversation)
            .join(
                ConversationParticipant,
                ConversationParticipant.conversation_id == Conversation.id,
            )
            .where(ConversationParticipant.user_id == user.id)
            .order_by(
                func.coalesce(Conversation.last_message_at, Conversation.created_at).desc(),
                Conversation.id,
            )
            .limit(200)
        )
    )
    return await conversations_out(db, user, conversations)


async def get_conversation(
    db: AsyncSession, user: User, conversation_id: uuid.UUID
) -> ConversationOut:
    conversation, _ = await _membership(db, user, conversation_id)
    return (await conversations_out(db, user, [conversation]))[0]


# ---- documents ------------------------------------------------------------------------------


async def _sender_reads(
    db: AsyncSession, sender_id: uuid.UUID | None, document_id: uuid.UUID | None
) -> TradeDocument | None:
    """The document if the person who shared it can still read it (and it isn't removed)."""
    if sender_id is None or document_id is None:
        return None
    sender = await db.get(User, sender_id)
    if sender is None or sender.account_status is not AccountStatus.ACTIVE:
        return None
    try:
        document, _ = await trade_service.readable_document(db, sender, document_id)
    except AppError:
        return None
    return None if document.removed_at else document


async def _still_party(db: AsyncSession, conversation: Conversation, user: User) -> bool:
    if conversation.kind is ConversationKind.ASSIGNMENT:
        assignment = await db.get(CnfAssignment, conversation.assignment_id)
        return (
            assignment is not None
            and assignment.status in AGENT_ACCESS
            and user.id in (assignment.importer_id, assignment.agent_id)
        )
    if conversation.kind is ConversationKind.IMPORT_REQUEST:
        request = await db.get(ImportRequest, conversation.import_request_id)
        if request is None:
            return False
        if request.importer_id == user.id:
            return True
        exporter = await db.scalar(
            select(ImportRequestExporter.exporter_id).where(
                ImportRequestExporter.import_request_id == request.id,
                ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
            )
        )
        return exporter == user.id
    if conversation.kind is ConversationKind.TRADE_REQUEST:
        trade = await db.get(TradeRequest, conversation.trade_request_id)
        return trade is not None and user.id in (trade.exporter_id, trade.importer_id)
    return True


async def open_assignment_chat(
    db: AsyncSession, assignment: CnfAssignment, agent: User, reference: str
) -> Conversation:
    """When the agent accepts: the private importer ↔ agent conversation for this one order
    (one per assignment, never reused across orders), with a system note. Idempotent."""
    target = await _assignment_target(db, agent, assignment.id)
    inserted = await db.scalar(
        insert(Conversation)
        .values(
            id=uuid.uuid4(),
            kind=ConversationKind.ASSIGNMENT,
            import_request_id=target.import_request_id,
            assignment_id=assignment.id,
            created_by=agent.id,
            created_at=now_utc(),
        )
        .on_conflict_do_nothing()
        .returning(Conversation.id)
    )
    conversation = await db.scalar(
        select(Conversation)
        .where(
            Conversation.kind == ConversationKind.ASSIGNMENT,
            Conversation.assignment_id == assignment.id,
        )
        .with_for_update()
    )
    if conversation is None:  # pragma: no cover - inserted or already there
        raise RuntimeError("conversation is missing")
    await db.execute(
        insert(ConversationParticipant)
        .values(
            [
                {
                    "id": uuid.uuid4(),
                    "conversation_id": conversation.id,
                    "user_id": member.id,
                    "role": member.role,
                    "joined_at": now_utc(),
                }
                for member in target.members
            ]
        )
        .on_conflict_do_nothing(constraint="uq_conversation_participants_user")
    )
    if inserted is not None:
        now = now_utc()
        db.add(
            Message(
                conversation_id=conversation.id,
                sender_id=None,
                kind=MessageKind.SYSTEM,
                body=f"{assignment.agent_company} accepted the C&F assignment for {reference}. "
                "This private conversation is for this order only.",
                created_at=now,
            )
        )
        conversation.last_message_at = now
        audit_service.record(
            db,
            "conversation.created",
            actor_id=agent.id,
            entity_type="conversation",
            entity_id=conversation.id,
            details={"kind": "ASSIGNMENT", "automatic": True},
        )
    await db.flush()
    return conversation


async def move_to_order(
    db: AsyncSession, trade: TradeRequest, request: ImportRequest
) -> Conversation | None:
    """On acceptance: the negotiation becomes the order's conversation (same row and
    messages), with a system note marking the moment. None if they never wrote."""
    conversation = await db.scalar(
        select(Conversation)
        .where(
            Conversation.trade_request_id == trade.id,
            Conversation.kind == ConversationKind.TRADE_REQUEST,
        )
        .with_for_update()
    )
    if conversation is None:
        return None
    conversation.kind = ConversationKind.IMPORT_REQUEST
    conversation.import_request_id = request.id
    now = now_utc()
    db.add(
        Message(
            conversation_id=conversation.id,
            sender_id=None,
            kind=MessageKind.SYSTEM,
            body=f"Trade request {trade.reference} was accepted. Order {request.reference} "
            "was created and this conversation now belongs to it.",
            created_at=now,
        )
    )
    conversation.last_message_at = now
    await db.flush()
    return conversation


async def referenceable_documents(
    db: AsyncSession, user: User, conversation_id: uuid.UUID
) -> list[ReferenceableDocumentOut]:
    conversation, _ = await _membership(db, user, conversation_id)
    if conversation.import_request_id is None:
        return []
    rows = await db.execute(
        select(TradeDocument, TradeDocumentVersion)
        .join(TradeDocumentVersion, TradeDocumentVersion.id == TradeDocument.current_version_id)
        .where(
            TradeDocument.import_request_id == conversation.import_request_id,
            TradeDocument.party == DocumentParty.IMPORTER,
            TradeDocument.removed_at.is_(None),
        )
        .order_by(TradeDocument.document_type, TradeDocument.created_at)
    )
    out = []
    for document, version in rows:
        try:
            await trade_service.readable_document(db, user, document.id)
        except AppError:
            return []  # the caller can't read this request's documents at all
        out.append(
            ReferenceableDocumentOut(
                document_id=document.id,
                version_id=version.id,
                label=TRADE_DOCUMENT_LABELS[document.document_type],
                filename=version.original_filename,
                version=version.version,
                size=version.size_bytes,
            )
        )
    return out


# ---- messages -------------------------------------------------------------------------------


async def _messages_out(
    db: AsyncSession, user: User, conversation: Conversation, messages: list[Message]
) -> list[ChatMessageOut]:
    ids = [m.id for m in messages]
    attachments: dict[uuid.UUID, list[MessageAttachment]] = {}
    if ids:
        for a in await db.scalars(
            select(MessageAttachment)
            .where(MessageAttachment.message_id.in_(ids))
            .order_by(MessageAttachment.created_at)
        ):
            attachments.setdefault(a.message_id, []).append(a)
    doc_ids = {a.document_id for items in attachments.values() for a in items if a.document_id}
    doc_types = (
        dict(
            (
                await db.execute(
                    select(TradeDocument.id, TradeDocument.document_type).where(
                        TradeDocument.id.in_(doc_ids)
                    )
                )
            ).all()
        )
        if doc_ids
        else {}
    )
    version_ids = {a.version_id for items in attachments.values() for a in items if a.version_id}
    versions = (
        dict(
            (
                await db.execute(
                    select(TradeDocumentVersion.id, TradeDocumentVersion.version).where(
                        TradeDocumentVersion.id.in_(version_ids)
                    )
                )
            ).all()
        )
        if version_ids
        else {}
    )
    names = await _companies(db, {m.sender_id for m in messages if m.sender_id})
    party = await _still_party(db, conversation, user)
    now = now_utc()
    out = []
    for m in messages:
        files = []
        if m.deleted_at is None:
            for a in attachments.get(m.id, []):
                if a.kind is AttachmentKind.DOCUMENT:
                    available = (
                        party and await _sender_reads(db, m.sender_id, a.document_id) is not None
                    )
                else:
                    available = True
                files.append(
                    AttachmentOut(
                        id=a.id,
                        kind=a.kind.value,
                        filename=a.filename,
                        content_type=a.content_type,
                        size=a.size_bytes,
                        document_label=(
                            TRADE_DOCUMENT_LABELS[doc_types[a.document_id]]
                            if a.document_id in doc_types
                            else None
                        ),
                        version=versions.get(a.version_id) if a.version_id else None,
                        available=available,
                    )
                )
        deadline = m.created_at + DELETE_WINDOW
        out.append(
            ChatMessageOut(
                id=m.id,
                sender_id=m.sender_id,
                sender_company=names[m.sender_id][0] if m.sender_id in names else None,
                is_mine=m.sender_id == user.id,
                kind=m.kind.value,
                body="" if m.deleted_at else m.body,
                created_at=m.created_at,
                deleted=m.deleted_at is not None,
                can_delete_until=(
                    deadline
                    if m.sender_id == user.id and m.deleted_at is None and deadline > now
                    else None
                ),
                attachments=files,
            )
        )
    return out


async def messages_page(
    db: AsyncSession, user: User, conversation_id: uuid.UUID, before: uuid.UUID | None
) -> MessagePage:
    conversation, _ = await _membership(db, user, conversation_id)
    stmt = select(Message).where(Message.conversation_id == conversation.id)
    if before is not None:
        cursor = await db.scalar(
            select(Message).where(Message.id == before, Message.conversation_id == conversation.id)
        )
        if cursor is None:
            message = "This page cursor is not part of the conversation."
            raise AppError(422, "VALIDATION_ERROR", message, {"before": message})
        stmt = stmt.where(
            tuple_(Message.created_at, Message.id) < tuple_(cursor.created_at, cursor.id)
        )
    rows = list(
        await db.scalars(
            stmt.order_by(Message.created_at.desc(), Message.id.desc()).limit(PAGE_SIZE + 1)
        )
    )
    has_more = len(rows) > PAGE_SIZE
    rows = list(reversed(rows[:PAGE_SIZE]))
    summary = (await conversations_out(db, user, [conversation]))[0]
    return MessagePage(
        items=await _messages_out(db, user, conversation, rows),
        has_more=has_more,
        next_before=rows[0].id if has_more and rows else None,
        participants=summary.participants,
    )


async def _post(
    db: AsyncSession,
    user: User,
    conversation: Conversation,
    me: ConversationParticipant,
    *,
    kind: MessageKind,
    body: str,
    ip: str | None,
) -> Message:
    if not await _can_send(db, conversation, user):
        raise AppError(
            409,
            "CONVERSATION_CLOSED",
            "You can read this conversation, but new messages can't be sent any more.",
        )
    now = now_utc()
    message = Message(
        conversation_id=conversation.id, sender_id=user.id, kind=kind, body=body, created_at=now
    )
    db.add(message)
    conversation.last_message_at = now
    me.last_read_at = now
    await db.flush()
    audit_service.record(
        db,
        "message.sent",
        actor_id=user.id,
        ip=ip,
        entity_type="conversation",
        entity_id=conversation.id,
        details={"message_id": str(message.id), "kind": kind.value, "length": len(body)},
    )
    return message


async def _notify(
    db: AsyncSession, user: User, conversation: Conversation, message: Message
) -> None:
    """One notification per recipient per unread stretch, not one per message."""
    others = list(
        await db.scalars(
            select(ConversationParticipant).where(
                ConversationParticipant.conversation_id == conversation.id,
                ConversationParticipant.user_id != user.id,
                ConversationParticipant.muted.is_(False),
            )
        )
    )
    company = await trade_service.company_of(db, user)
    for p in others:
        since = p.last_read_at or conversation.created_at
        await notification_service.notify(
            db,
            [p.user_id],
            "new_message",
            f"New message from {company}",
            _preview(message),
            link={"page": "Messages", "id": str(conversation.id)},
            entity_type="conversation",
            entity_id=conversation.id,
            event_key=f"unread:{since.isoformat()}",
        )


async def send_message(
    db: AsyncSession, user: User, conversation_id: uuid.UUID, data: MessageIn, ip: str | None
) -> ChatMessageOut:
    if data.kind == "TERMS_PROPOSED":
        message = "Proposing terms isn't available yet. Send the terms as a message."
        raise AppError(422, "VALIDATION_ERROR", message, {"kind": message})
    conversation, me = await _membership(db, user, conversation_id, for_update=True)
    references: list[tuple[TradeDocument, TradeDocumentVersion]] = []
    if data.document_version_ids:
        if conversation.import_request_id is None:
            message = "Document Center files can only be shared in a trade conversation."
            raise AppError(422, "VALIDATION_ERROR", message, {"document_version_ids": message})
        for version_id in dict.fromkeys(data.document_version_ids):
            row = (
                await db.execute(
                    select(TradeDocument, TradeDocumentVersion)
                    .join(TradeDocument, TradeDocument.id == TradeDocumentVersion.document_id)
                    .where(TradeDocumentVersion.id == version_id)
                )
            ).first()
            readable = row is not None and await _sender_reads(db, user.id, row[0].id) is not None
            if (
                row is None
                or not readable
                or row[0].import_request_id != conversation.import_request_id
            ):
                message = "Share a document from this import request's Document Center."
                raise AppError(422, "VALIDATION_ERROR", message, {"document_version_ids": message})
            references.append((row[0], row[1]))
    kind = MessageKind.FILE if references else MessageKind.TEXT
    sent = await _post(db, user, conversation, me, kind=kind, body=data.body, ip=ip)
    for document, version in references:
        db.add(
            MessageAttachment(
                message_id=sent.id,
                kind=AttachmentKind.DOCUMENT,
                document_id=document.id,
                version_id=version.id,
                filename=version.original_filename,
                content_type=version.content_type,
                size_bytes=version.size_bytes,
                sha256=version.sha256,
            )
        )
    await db.flush()
    await _notify(db, user, conversation, sent)
    return (await _messages_out(db, user, conversation, [sent]))[0]


async def send_upload(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
    upload: UploadFile,
    body: str,
    ip: str | None,
) -> ChatMessageOut:
    conversation, me = await _membership(db, user, conversation_id, for_update=True)
    if not await _can_send(db, conversation, user):
        raise AppError(
            409,
            "CONVERSATION_CLOSED",
            "You can read this conversation, but new messages can't be sent any more.",
        )
    stored = await store_upload(
        db,
        upload,
        key_prefix=f"messages/{conversation.id}/file",
        max_bytes=MAX_ATTACHMENT_BYTES,
    )
    message = await _post(db, user, conversation, me, kind=MessageKind.FILE, body=body, ip=ip)
    db.add(
        MessageAttachment(
            message_id=message.id,
            kind=AttachmentKind.UPLOAD,
            storage_key=stored.key,
            filename=stored.filename,
            content_type=stored.content_type,
            size_bytes=stored.size,
            sha256=stored.sha256,
        )
    )
    await db.flush()
    await _notify(db, user, conversation, message)
    return (await _messages_out(db, user, conversation, [message]))[0]


async def delete_message(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    ip: str | None,
) -> ChatMessageOut:
    conversation, _ = await _membership(db, user, conversation_id)
    message = await db.scalar(
        select(Message)
        .where(Message.id == message_id, Message.conversation_id == conversation.id)
        .with_for_update()
    )
    if message is None:
        raise _not_found("Message")
    if message.sender_id != user.id:
        raise AppError(403, "FORBIDDEN", "You can only delete your own messages.")
    if message.deleted_at is not None:
        raise AppError(409, "ALREADY_DELETED", "This message was already deleted.")
    if now_utc() - message.created_at > DELETE_WINDOW:
        raise AppError(
            409,
            "DELETE_WINDOW_PASSED",
            "Messages can only be deleted within 15 minutes of sending.",
        )
    message.deleted_at = now_utc()
    await db.flush()
    audit_service.record(
        db,
        "message.deleted",
        actor_id=user.id,
        ip=ip,
        entity_type="conversation",
        entity_id=conversation.id,
        details={"message_id": str(message.id)},
    )
    return (await _messages_out(db, user, conversation, [message]))[0]


async def mark_read(db: AsyncSession, user: User, conversation_id: uuid.UUID) -> ReadOut:
    conversation, me = await _membership(db, user, conversation_id, for_update=True)
    now = now_utc()
    if me.last_read_at is None or me.last_read_at < now:
        me.last_read_at = now
    await db.flush()
    summary = (await conversations_out(db, user, [conversation]))[0]
    return ReadOut(unread_count=summary.unread_count, last_read_at=me.last_read_at)


async def read_attachment(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
    attachment_id: uuid.UUID,
    ip: str | None,
) -> tuple[bytes, MessageAttachment]:
    conversation, _ = await _membership(db, user, conversation_id)
    row = (
        await db.execute(
            select(MessageAttachment, Message)
            .join(Message, Message.id == MessageAttachment.message_id)
            .where(
                MessageAttachment.id == attachment_id,
                Message.conversation_id == conversation.id,
            )
        )
    ).first()
    if row is None or row[1].deleted_at is not None:
        raise _not_found("Attachment")
    attachment, message = row
    if attachment.kind is AttachmentKind.DOCUMENT:
        # Re-checked on every download: the reader is still a party to the trade, and the
        # person who shared the document can still read it.
        if not await _still_party(db, conversation, user):
            raise _not_found("Attachment")
        if await _sender_reads(db, message.sender_id, attachment.document_id) is None:
            raise _not_found("Attachment")
        version = await db.get(TradeDocumentVersion, attachment.version_id)
        if version is None:
            raise _not_found("Attachment")
        data = await read_file(version.storage_key)
    else:
        if attachment.storage_key is None:  # pragma: no cover - check constraint
            raise _not_found("Attachment")
        data = await read_file(attachment.storage_key)
    audit_service.record(
        db,
        "message.attachment_downloaded",
        actor_id=user.id,
        ip=ip,
        entity_type="conversation",
        entity_id=conversation.id,
        details={"attachment_id": str(attachment.id), "kind": attachment.kind.value},
    )
    return data, attachment
