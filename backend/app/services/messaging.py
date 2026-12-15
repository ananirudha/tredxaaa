"""Conversations and messages.

* Team threads belong to one importer company; only its members see them.
* A review thread belongs to one human review request. The importer's team always sees it. The
  review partner sees it only while they may see the review itself (an active access grant, or a
  completed review within its visibility window), and can post only while the grant is active.

Message bodies are stored as written; they never go into logs, audit details or notifications.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import Principal
from app.core.errors import AppError, not_found
from app.core.permissions import Permission
from app.models import (
    Company,
    CompanyKind,
    CompanyMember,
    Conversation,
    ConversationKind,
    ConversationRead,
    MembershipStatus,
    Message,
    Notification,
    ReviewRequest,
    ReviewStatus,
    Shipment,
    User,
)
from app.schemas.messaging import (
    ConversationOut,
    CreateConversation,
    MessageOut,
)
from app.services import reviews as review_service

MESSAGE_LIMIT = 300


def now() -> datetime:
    return datetime.now(UTC)


def _is_reviewer(principal: Principal) -> bool:
    return principal.company.kind == CompanyKind.CNF and principal.has(Permission.REVIEW_ASSIGNED)


def _is_importer(principal: Principal) -> bool:
    return principal.has(Permission.TRADE_READ)


def _reviewer_access(db: Session, principal: Principal, req: ReviewRequest) -> tuple[bool, bool]:
    """(can see, can post) for a reviewer on this review's thread."""
    try:
        _, grant = review_service._reviewer_request(db, principal, req.id, need_access=False)
    except AppError:
        return False, False
    return True, grant is not None


def _access(db: Session, principal: Principal, conv: Conversation) -> tuple[bool, bool]:
    if _is_importer(principal) and conv.company_id == principal.company_id:
        return True, principal.has(Permission.TRADE_WRITE)
    if _is_reviewer(principal) and conv.kind == ConversationKind.REVIEW and conv.review_request_id:
        req = db.get(ReviewRequest, conv.review_request_id)
        if req is not None and req.reviewer_company_id == principal.company_id:
            return _reviewer_access(db, principal, req)
    return False, False


def _get(db: Session, principal: Principal, conversation_id: uuid.UUID) -> tuple[Conversation, bool]:
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise not_found("Conversation")
    can_see, can_post = _access(db, principal, conv)
    if not can_see:
        raise not_found("Conversation")
    return conv, can_post


def _out(db: Session, principal: Principal, conv: Conversation, can_post: bool) -> ConversationOut:
    last = db.scalar(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at.desc()).limit(1)
    )
    read = db.get(ConversationRead, (conv.id, principal.user.id))
    unread_q = select(func.count()).select_from(Message).where(Message.conversation_id == conv.id)
    unread_q = unread_q.where(
        or_(Message.sender_user_id.is_(None), Message.sender_user_id != principal.user.id)
    )
    if read is not None:
        unread_q = unread_q.where(Message.created_at > read.last_read_at)
    shipment = db.get(Shipment, conv.shipment_id) if conv.shipment_id else None
    req = db.get(ReviewRequest, conv.review_request_id) if conv.review_request_id else None
    importer = db.get(Company, conv.company_id)
    if conv.kind == ConversationKind.REVIEW and req is not None:
        partner = db.get(Company, req.reviewer_company_id)
        counterpart = (
            (importer.name if importer else None)
            if _is_reviewer(principal)
            else (partner.name if partner else None)
        ) or ("Importer" if _is_reviewer(principal) else "Review partner")
    else:
        counterpart = "Your team"
    sender = db.get(User, last.sender_user_id) if last and last.sender_user_id else None
    return ConversationOut(
        id=conv.id,
        kind=conv.kind,
        subject=conv.subject,
        counterpart=counterpart,
        shipment_id=conv.shipment_id if not _is_reviewer(principal) else None,
        shipment_reference=shipment.reference if shipment else None,
        review_request_id=conv.review_request_id,
        review_reference=req.reference if req else None,
        last_message_preview=(last.body[:140] if last else None),
        last_message_sender=((sender.full_name or sender.email) if sender else None),
        last_message_at=conv.last_message_at,
        unread=db.scalar(unread_q) or 0,
        can_post=can_post,
        created_at=conv.created_at,
    )


def list_conversations(db: Session, principal: Principal) -> list[ConversationOut]:
    if _is_importer(principal):
        convs = db.scalars(
            select(Conversation)
            .where(Conversation.company_id == principal.company_id)
            .order_by(func.coalesce(Conversation.last_message_at, Conversation.created_at).desc())
            .limit(200)
        ).all()
        return [_out(db, principal, c, principal.has(Permission.TRADE_WRITE)) for c in convs]
    if _is_reviewer(principal):
        rows = db.execute(
            select(Conversation, ReviewRequest)
            .join(ReviewRequest, ReviewRequest.id == Conversation.review_request_id)
            .where(
                Conversation.kind == ConversationKind.REVIEW,
                ReviewRequest.reviewer_company_id == principal.company_id,
            )
            .order_by(func.coalesce(Conversation.last_message_at, Conversation.created_at).desc())
            .limit(200)
        ).all()
        out = []
        for conv, req in rows:
            can_see, can_post = _reviewer_access(db, principal, req)
            if can_see:
                out.append(_out(db, principal, conv, can_post))
        return out
    return []


def unread_total(db: Session, principal: Principal) -> int:
    return sum(1 for c in list_conversations(db, principal) if c.unread)


def create(db: Session, principal: Principal, body: CreateConversation) -> ConversationOut:
    if body.kind == ConversationKind.REVIEW:
        if body.review_request_id is None:
            raise AppError(422, "review_required", "Choose the review this conversation is about.")
        req = db.get(ReviewRequest, body.review_request_id)
        if req is None:
            raise not_found("Review request")
        if _is_importer(principal) and req.company_id == principal.company_id:
            if not principal.has(Permission.TRADE_WRITE):
                raise AppError(403, "forbidden", "You do not have permission to do this.")
            if req.status == ReviewStatus.CANCELLED:
                raise AppError(409, "review_cancelled", "This review was cancelled.")
            can_post = True
        elif _is_reviewer(principal) and req.reviewer_company_id == principal.company_id:
            can_see, can_post = _reviewer_access(db, principal, req)
            if not can_see:
                raise not_found("Review request")
        else:
            raise not_found("Review request")
        existing = db.scalar(select(Conversation).where(Conversation.review_request_id == req.id))
        if existing is not None:
            return _out(db, principal, existing, can_post)
        conv = Conversation(
            company_id=req.company_id,
            kind=ConversationKind.REVIEW,
            subject=f"Review {req.reference}",
            shipment_id=req.shipment_id,
            review_request_id=req.id,
            created_by_user_id=principal.user.id,
        )
    else:
        if not (_is_importer(principal) and principal.has(Permission.TRADE_WRITE)):
            raise AppError(403, "forbidden", "Only your company's team can start a team conversation.")
        if not body.subject:
            raise AppError(422, "subject_required", "Give the conversation a subject.")
        if body.shipment_id is not None:
            owned = db.scalar(
                select(Shipment.id).where(
                    Shipment.id == body.shipment_id, Shipment.company_id == principal.company_id
                )
            )
            if owned is None:
                raise not_found("Shipment")
        conv = Conversation(
            company_id=principal.company_id,
            kind=ConversationKind.TEAM,
            subject=body.subject,
            shipment_id=body.shipment_id,
            created_by_user_id=principal.user.id,
        )
        can_post = True
    db.add(conv)
    db.commit()
    return _out(db, principal, conv, can_post)


def get(db: Session, principal: Principal, conversation_id: uuid.UUID) -> ConversationOut:
    conv, can_post = _get(db, principal, conversation_id)
    return _out(db, principal, conv, can_post)


def messages(db: Session, principal: Principal, conversation_id: uuid.UUID) -> list[MessageOut]:
    conv, _ = _get(db, principal, conversation_id)
    rows = db.execute(
        select(Message, User, Company)
        .outerjoin(User, User.id == Message.sender_user_id)
        .join(Company, Company.id == Message.sender_company_id)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.created_at.desc())
        .limit(MESSAGE_LIMIT)
    ).all()
    return [
        MessageOut(
            id=m.id,
            body=m.body,
            sender_name=(u.full_name or u.email) if u else "Former member",
            sender_company=c.name,
            mine=m.sender_user_id == principal.user.id,
            from_my_company=m.sender_company_id == principal.company_id,
            created_at=m.created_at,
        )
        for m, u, c in reversed(rows)
    ]


def _recipients(db: Session, conv: Conversation, sender: Principal) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(user_id, company_id) of everyone who should hear about a new message."""
    companies = [conv.company_id]
    if conv.kind == ConversationKind.REVIEW and conv.review_request_id:
        req = db.get(ReviewRequest, conv.review_request_id)
        if req is not None and review_service._active_grant(db, req) is not None:
            companies.append(req.reviewer_company_id)
    rows = db.execute(
        select(CompanyMember.user_id, CompanyMember.company_id).where(
            CompanyMember.company_id.in_(companies), CompanyMember.status == MembershipStatus.ACTIVE
        )
    ).all()
    return [(u, c) for u, c in rows if u != sender.user.id]


def post(db: Session, principal: Principal, conversation_id: uuid.UUID, body: str) -> MessageOut:
    conv, can_post = _get(db, principal, conversation_id)
    if not can_post:
        raise AppError(409, "read_only", "You can read this conversation but no longer post in it.")
    text_ = body.strip()
    if not text_:
        raise AppError(422, "empty_message", "Write a message first.")
    stamp = now()
    message = Message(
        conversation_id=conv.id,
        sender_user_id=principal.user.id,
        sender_company_id=principal.company_id,
        body=text_,
        created_at=stamp,
    )
    db.add(message)
    conv.last_message_at = stamp
    _mark_read(db, conv.id, principal.user.id, stamp)
    name = principal.user.full_name or principal.user.email
    for user_id, company_id in _recipients(db, conv, principal):
        db.add(
            Notification(
                user_id=user_id,
                company_id=company_id,
                kind="message.received",
                level="UPDATE",
                title="New message",
                body=f"{name} wrote in “{conv.subject}”"[:300],
                shipment_id=conv.shipment_id if company_id == conv.company_id else None,
                target_type="conversation",
                target_id=conv.id,
            )
        )
    db.commit()
    return MessageOut(
        id=message.id,
        body=message.body,
        sender_name=name,
        sender_company=principal.company.name,
        mine=True,
        from_my_company=True,
        created_at=message.created_at,
    )


def _mark_read(db: Session, conversation_id: uuid.UUID, user_id: uuid.UUID, at: datetime) -> None:
    read = db.get(ConversationRead, (conversation_id, user_id))
    if read is None:
        db.add(ConversationRead(conversation_id=conversation_id, user_id=user_id, last_read_at=at))
    elif read.last_read_at < at:
        read.last_read_at = at


def mark_read(db: Session, principal: Principal, conversation_id: uuid.UUID) -> ConversationOut:
    conv, can_post = _get(db, principal, conversation_id)
    _mark_read(db, conv.id, principal.user.id, now())
    # Reading the conversation also clears its message notifications.
    for n in db.scalars(
        select(Notification).where(
            and_(
                Notification.user_id == principal.user.id,
                Notification.target_type == "conversation",
                Notification.target_id == conv.id,
                Notification.read_at.is_(None),
            )
        )
    ):
        n.read_at = now()
    db.commit()
    return _out(db, principal, conv, can_post)
