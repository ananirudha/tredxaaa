"""Document sharing between the parties of one order (import request).

The parties of an order are its importer, the exporter CONFIRMED on it (accepting a trade
request creates exactly that) and the C&F agent whose assignment for it is ACCEPTED (or later
COMPLETED). Nobody else can send or receive a share for that order.

Rules:
- importers share their own Document Center documents (party IMPORTER), exporters their own
  exporter-side documents, and C&F agents their clearance records for that assignment;
- the recipient must be another party of that exact order, checked on the server;
- a share points at one stored version (or clearance record): nothing is copied, the recipient
  can download it but never edit or replace it, and revoking stops future downloads without
  touching the file;
- nothing exists for the recipient until the sender submits: selecting documents in the client
  creates no record;
- every download is checked again (recipient, not revoked, not expired, document not removed,
  both companies still parties of the order) and logged.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AssignmentStatus,
    ClearanceDocument,
    CnfAssignment,
    DocumentDownloadLog,
    DocumentParty,
    DocumentShare,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    Role,
    ShareStatus,
    TradeDocument,
    TradeDocumentVersion,
    TradeRequest,
    User,
)
from app.schemas.common import (
    CLEARANCE_DOCUMENT_LABELS,
    DOCUMENT_CATEGORY_LABELS,
    TRADE_DOCUMENT_LABELS,
    role_display,
)
from app.schemas.exporter import (
    ShareableDocumentOut,
    ShareIn,
    ShareOrderOut,
    ShareOut,
    SharePartyOut,
    ShareTargetOut,
)
from app.services import activity_service, audit_service, notification_service, trade_service
from app.services.exporter_document_service import SHARE_STATUS_LABELS, effective_share_status
from app.services.uploads import read_file

AGENT_ACCESS = (AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED)
CLEARANCE_CATEGORY_LABEL = "Clearance Records"
SHARING_ROLES = (Role.IMPORTER, Role.EXPORTER, Role.CNF_AGENT)


def _not_found(what: str = "Shared document") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def _require_party(user: User) -> None:
    if user.role not in SHARING_ROLES:
        raise AppError(
            403,
            "FORBIDDEN",
            "Document sharing is between the importer, exporter and C&F agent of an order.",
        )


@dataclass
class Parties:
    importer_id: uuid.UUID
    exporter_id: uuid.UUID | None
    agent_id: uuid.UUID | None
    assignment_id: uuid.UUID | None

    @property
    def ordered(self) -> list[uuid.UUID]:
        return [i for i in (self.importer_id, self.exporter_id, self.agent_id) if i is not None]

    @property
    def ids(self) -> set[uuid.UUID]:
        return set(self.ordered)


async def order_parties(db: AsyncSession, request: ImportRequest) -> Parties:
    exporter_id = await db.scalar(
        select(ImportRequestExporter.exporter_id).where(
            ImportRequestExporter.import_request_id == request.id,
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
        )
    )
    assignment = (
        await db.execute(
            select(CnfAssignment.id, CnfAssignment.agent_id).where(
                CnfAssignment.import_request_id == request.id,
                CnfAssignment.status.in_(AGENT_ACCESS),
            )
        )
    ).first()
    return Parties(
        importer_id=request.importer_id,
        exporter_id=exporter_id,
        agent_id=assignment.agent_id if assignment else None,
        assignment_id=assignment.id if assignment else None,
    )


async def _names(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str, Role]]:
    rows = await db.execute(select(User).where(User.id.in_(ids)))
    out = {}
    for (u,) in rows:
        out[u.id] = (await trade_service.company_of(db, u), u.full_name, u.role)
    return out


async def _orders_for(db: AsyncSession, user: User) -> list[ImportRequest]:
    """Orders the user is a party of."""
    if user.role is Role.IMPORTER:
        stmt = select(ImportRequest).where(ImportRequest.importer_id == user.id)
    elif user.role is Role.EXPORTER:
        stmt = (
            select(ImportRequest)
            .join(
                ImportRequestExporter,
                ImportRequestExporter.import_request_id == ImportRequest.id,
            )
            .where(
                ImportRequestExporter.exporter_id == user.id,
                ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
            )
        )
    else:
        stmt = (
            select(ImportRequest)
            .join(CnfAssignment, CnfAssignment.import_request_id == ImportRequest.id)
            .where(CnfAssignment.agent_id == user.id, CnfAssignment.status.in_(AGENT_ACCESS))
        )
    return list(await db.scalars(stmt.order_by(ImportRequest.created_at.desc()).limit(500)))


async def targets(db: AsyncSession, user: User) -> list[ShareTargetOut]:
    """Orders the user can share documents on, with every other party of each."""
    _require_party(user)
    orders = await _orders_for(db, user)
    parties = {r.id: await order_parties(db, r) for r in orders}
    everyone: set[uuid.UUID] = set()
    for p in parties.values():
        everyone |= p.ids
    names = await _names(db, everyone) if everyone else {}
    out = []
    for r in orders:
        p = parties[r.id]
        others = [i for i in p.ordered if i != user.id]
        if not others or user.id not in p.ids:
            continue
        cards = [
            SharePartyOut(
                id=i, company=names[i][0], name=names[i][1], role=role_display(names[i][2])
            )
            for i in others
        ]
        out.append(
            ShareTargetOut(
                order=ShareOrderOut(id=r.id, reference=r.reference, title=r.title),
                counterpart=cards[0],
                parties=cards,
            )
        )
    return out


def _own_documents_stmt(user: User, request: ImportRequest):  # type: ignore[no-untyped-def]
    stmt = select(TradeDocument).where(
        TradeDocument.import_request_id == request.id,
        TradeDocument.removed_at.is_(None),
        TradeDocument.current_version_id.is_not(None),
    )
    if user.id == request.importer_id:
        return stmt.where(TradeDocument.party == DocumentParty.IMPORTER)
    return stmt.where(
        TradeDocument.party == DocumentParty.EXPORTER, TradeDocument.owner_id == user.id
    )


async def _live_recipients(
    db: AsyncSession, user: User, request_id: uuid.UUID, *, clearance: bool
) -> dict[uuid.UUID, list[uuid.UUID]]:
    column = DocumentShare.clearance_document_id if clearance else DocumentShare.version_id
    rows = await db.execute(
        select(column, DocumentShare.recipient_id).where(
            DocumentShare.sender_id == user.id,
            DocumentShare.import_request_id == request_id,
            DocumentShare.status != ShareStatus.REVOKED,
            column.is_not(None),
        )
    )
    out: dict[uuid.UUID, list[uuid.UUID]] = {}
    for key, recipient in rows:
        if key is not None:
            out.setdefault(key, []).append(recipient)
    return out


async def shareable(
    db: AsyncSession, user: User, request_id: uuid.UUID
) -> list[ShareableDocumentOut]:
    _require_party(user)
    request = await db.get(ImportRequest, request_id)
    if request is None:
        raise _not_found("Order")
    parties = await order_parties(db, request)
    if user.id not in parties.ids or len(parties.ids) < 2:
        raise _not_found("Order")
    if user.id == parties.agent_id and parties.assignment_id is not None:
        records = list(
            await db.scalars(
                select(ClearanceDocument)
                .where(ClearanceDocument.assignment_id == parties.assignment_id)
                .order_by(ClearanceDocument.created_at)
            )
        )
        live = await _live_recipients(db, user, request.id, clearance=True)
        return [
            ShareableDocumentOut(
                source="CLEARANCE",
                document_id=c.id,
                version_id=c.id,
                label=CLEARANCE_DOCUMENT_LABELS[c.document_type],
                category_label=CLEARANCE_CATEGORY_LABEL,
                filename=c.original_filename,
                version=1,
                size=c.size_bytes,
                already_shared=bool(live.get(c.id)),
                shared_with=live.get(c.id, []),
            )
            for c in records
        ]
    documents = list(
        await db.scalars(_own_documents_stmt(user, request).order_by(TradeDocument.created_at))
    )
    if not documents:
        return []
    versions = {
        v.id: v
        for v in await db.scalars(
            select(TradeDocumentVersion).where(
                TradeDocumentVersion.id.in_([d.current_version_id for d in documents])
            )
        )
    }
    live = await _live_recipients(db, user, request.id, clearance=False)
    out = []
    for d in documents:
        if d.current_version_id is None:
            continue
        v = versions[d.current_version_id]
        out.append(
            ShareableDocumentOut(
                document_id=d.id,
                version_id=v.id,
                label=TRADE_DOCUMENT_LABELS[d.document_type],
                category_label=DOCUMENT_CATEGORY_LABELS[d.category],
                filename=v.original_filename,
                version=v.version,
                size=v.size_bytes,
                already_shared=bool(live.get(v.id)),
                shared_with=live.get(v.id, []),
            )
        )
    return out


def _check_recipient(user: User, parties: Parties, recipient_id: uuid.UUID) -> None:
    if recipient_id == user.id or recipient_id not in parties.ids:
        message = "Choose a company connected to this order."
        raise AppError(422, "VALIDATION_ERROR", message, {"recipient_id": message})


async def _clear_expired(db: AsyncSession, existing: DocumentShare | None) -> None:
    if existing is None:
        return
    if effective_share_status(existing) != "EXPIRED":
        raise AppError(409, "ALREADY_SHARED", "This version is already shared with that company.")
    existing.status = ShareStatus.REVOKED  # an expired share makes way for a new one
    existing.revoked_at = now_utc()
    await db.flush()


def _link_for(request_id: uuid.UUID) -> dict[str, str]:
    return {"page": "Documents", "id": str(request_id), "action": "shared"}


async def _record(
    db: AsyncSession,
    user: User,
    request: ImportRequest,
    recipient_id: uuid.UUID,
    data: ShareIn,
    label: str,
    ip: str | None,
    *,
    document_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
    version: int = 1,
    clearance_document_id: uuid.UUID | None = None,
) -> DocumentShare:
    names = await _names(db, {user.id, recipient_id})
    trade_id = await db.scalar(
        select(TradeRequest.id).where(TradeRequest.import_request_id == request.id)
    )
    now = now_utc()
    record = DocumentShare(
        document_id=document_id,
        version_id=version_id,
        clearance_document_id=clearance_document_id,
        import_request_id=request.id,
        trade_request_id=trade_id,
        sender_id=user.id,
        sender_company=names[user.id][0],
        recipient_id=recipient_id,
        recipient_company=names[recipient_id][0],
        note=data.note,
        status=ShareStatus.SHARED,
        shared_at=now,
        expires_at=now + timedelta(days=data.expires_in_days) if data.expires_in_days else None,
    )
    db.add(record)
    await db.flush()
    audit_service.record(
        db,
        "document.shared",
        actor_id=user.id,
        target_user_id=recipient_id,
        ip=ip,
        entity_type="document_share",
        entity_id=record.id,
        details={
            "document_id": str(document_id or clearance_document_id),
            "source": "CLEARANCE" if clearance_document_id else "DOCUMENT",
            "version": version,
            "import_request": request.reference,
        },
    )
    link = _link_for(request.id)
    await notification_service.notify(
        db,
        [recipient_id],
        "document_shared",
        "New Document Shared",
        f"{record.sender_company} has shared {label} with you.",
        link=link,
        entity_type="document_share",
        entity_id=record.id,
        event_key="shared",
    )
    activity_service.record(
        db,
        [user.id],
        "document_shared",
        "Document shared",
        f"{label} shared with {record.recipient_company}.",
        reference=request.reference,
        status="Shared",
        link=link,
        entity_type="document_share",
        entity_id=record.id,
    )
    activity_service.record(
        db,
        [recipient_id],
        "document_received",
        "Document received",
        f"{record.sender_company} shared {label} with you.",
        reference=request.reference,
        status="Received",
        link=link,
        entity_type="document_share",
        entity_id=record.id,
    )
    return record


async def share(
    db: AsyncSession, user: User, document_id: uuid.UUID, data: ShareIn, ip: str | None
) -> DocumentShare:
    """Share one of the user's own Document Center documents (importer or exporter)."""
    _require_party(user)
    document = await db.scalar(
        select(TradeDocument).where(TradeDocument.id == document_id).with_for_update()
    )
    if document is None or document.removed_at is not None:
        raise _not_found("Document")
    request = await db.get(ImportRequest, document.import_request_id)
    if request is None:  # pragma: no cover - cascade
        raise _not_found("Document")
    owns = (document.party is DocumentParty.IMPORTER and request.importer_id == user.id) or (
        document.party is DocumentParty.EXPORTER and document.owner_id == user.id
    )
    if not owns:
        raise _not_found("Document")
    parties = await order_parties(db, request)
    if not parties.ids - {user.id}:
        raise AppError(
            409,
            "NOT_CONNECTED",
            "Documents can be shared once an exporter is confirmed or a C&F agent has accepted "
            "this order.",
        )
    _check_recipient(user, parties, data.recipient_id)
    version_id = data.version_id or document.current_version_id
    version = await db.scalar(
        select(TradeDocumentVersion).where(
            TradeDocumentVersion.id == version_id,
            TradeDocumentVersion.document_id == document.id,
        )
    )
    if version is None:
        raise _not_found("Document version")
    await _clear_expired(
        db,
        await db.scalar(
            select(DocumentShare).where(
                DocumentShare.version_id == version.id,
                DocumentShare.recipient_id == data.recipient_id,
                DocumentShare.status != ShareStatus.REVOKED,
            )
        ),
    )
    return await _record(
        db,
        user,
        request,
        data.recipient_id,
        data,
        TRADE_DOCUMENT_LABELS[document.document_type],
        ip,
        document_id=document.id,
        version_id=version.id,
        version=version.version,
    )


async def share_clearance(
    db: AsyncSession, agent: User, clearance_document_id: uuid.UUID, data: ShareIn, ip: str | None
) -> DocumentShare:
    """A C&F agent shares one of its clearance records with the importer or the exporter."""
    if agent.role is not Role.CNF_AGENT:
        raise _not_found("Clearance record")
    record = await db.scalar(
        select(ClearanceDocument)
        .where(ClearanceDocument.id == clearance_document_id)
        .with_for_update()
    )
    if record is None:
        raise _not_found("Clearance record")
    assignment = await db.get(CnfAssignment, record.assignment_id)
    if (
        assignment is None
        or assignment.agent_id != agent.id
        or assignment.status not in AGENT_ACCESS
    ):
        raise _not_found("Clearance record")
    request = await db.get(ImportRequest, assignment.import_request_id)
    if request is None:  # pragma: no cover - cascade
        raise _not_found("Clearance record")
    parties = await order_parties(db, request)
    _check_recipient(agent, parties, data.recipient_id)
    await _clear_expired(
        db,
        await db.scalar(
            select(DocumentShare).where(
                DocumentShare.clearance_document_id == record.id,
                DocumentShare.recipient_id == data.recipient_id,
                DocumentShare.status != ShareStatus.REVOKED,
            )
        ),
    )
    return await _record(
        db,
        agent,
        request,
        data.recipient_id,
        data,
        CLEARANCE_DOCUMENT_LABELS[record.document_type],
        ip,
        clearance_document_id=record.id,
    )


async def shares_out(db: AsyncSession, user: User, shares: list[DocumentShare]) -> list[ShareOut]:
    if not shares:
        return []
    documents = {
        d.id: d
        for d in await db.scalars(
            select(TradeDocument).where(
                TradeDocument.id.in_({s.document_id for s in shares if s.document_id})
            )
        )
    }
    versions = {
        v.id: v
        for v in await db.scalars(
            select(TradeDocumentVersion).where(
                TradeDocumentVersion.id.in_({s.version_id for s in shares if s.version_id})
            )
        )
    }
    clearance = {
        c.id: c
        for c in await db.scalars(
            select(ClearanceDocument).where(
                ClearanceDocument.id.in_(
                    {s.clearance_document_id for s in shares if s.clearance_document_id}
                )
            )
        )
    }
    orders = {
        r.id: r
        for r in await db.scalars(
            select(ImportRequest).where(ImportRequest.id.in_({s.import_request_id for s in shares}))
        )
    }
    trades = dict(
        (
            await db.execute(
                select(TradeRequest.id, TradeRequest.reference).where(
                    TradeRequest.id.in_({s.trade_request_id for s in shares if s.trade_request_id})
                )
            )
        ).all()
    )
    people = {
        u.id: u
        for u in await db.scalars(
            select(User).where(
                User.id.in_({s.sender_id for s in shares} | {s.recipient_id for s in shares})
            )
        )
    }
    out = []
    for s in shares:
        order = orders[s.import_request_id]
        status = effective_share_status(s)
        received = s.recipient_id == user.id
        sender, recipient = people[s.sender_id], people[s.recipient_id]
        if s.clearance_document_id is not None:
            c = clearance[s.clearance_document_id]
            source = "CLEARANCE"
            document_type = CLEARANCE_DOCUMENT_LABELS[c.document_type]
            category, category_label = "CLEARANCE", CLEARANCE_CATEGORY_LABEL
            filename, size, content_type, number = (
                c.original_filename,
                c.size_bytes,
                c.content_type,
                1,
            )
            available = True
        else:
            if s.document_id is None or s.version_id is None:  # pragma: no cover - one_source
                continue
            document, version = documents[s.document_id], versions[s.version_id]
            source = "DOCUMENT"
            document_type = TRADE_DOCUMENT_LABELS[document.document_type]
            category = document.category.value
            category_label = DOCUMENT_CATEGORY_LABELS[document.category]
            filename, size, content_type, number = (
                version.original_filename,
                version.size_bytes,
                version.content_type,
                version.version,
            )
            available = document.removed_at is None
        out.append(
            ShareOut(
                id=s.id,
                direction="RECEIVED" if received else "SENT",
                status=status,
                status_label=SHARE_STATUS_LABELS[status],
                source="CLEARANCE" if source == "CLEARANCE" else "DOCUMENT",
                document_id=s.document_id,
                version_id=s.version_id,
                clearance_document_id=s.clearance_document_id,
                document_type=document_type,
                category=category,
                category_label=category_label,
                filename=filename,
                size=size,
                content_type=content_type,
                version=number,
                sender=SharePartyOut(
                    id=sender.id,
                    company=s.sender_company,
                    name=sender.full_name,
                    role=role_display(sender.role),
                ),
                recipient=SharePartyOut(
                    id=recipient.id,
                    company=s.recipient_company,
                    name=recipient.full_name,
                    role=role_display(recipient.role),
                ),
                order=ShareOrderOut(id=order.id, reference=order.reference, title=order.title),
                trade_request_reference=trades.get(s.trade_request_id)
                if s.trade_request_id
                else None,
                note=s.note,
                shared_at=s.shared_at,
                expires_at=s.expires_at,
                revoked_at=s.revoked_at,
                last_downloaded_at=s.last_downloaded_at,
                download_count=s.download_count,
                can_download=received and status in ("SHARED", "DOWNLOADED") and available,
                can_revoke=not received and status in ("SHARED", "DOWNLOADED"),
            )
        )
    return out


async def list_shares(
    db: AsyncSession, user: User, direction: str | None, request_id: uuid.UUID | None
) -> list[DocumentShare]:
    _require_party(user)
    if direction == "sent":
        condition = DocumentShare.sender_id == user.id
    elif direction == "received":
        condition = DocumentShare.recipient_id == user.id
    else:
        condition = or_(DocumentShare.sender_id == user.id, DocumentShare.recipient_id == user.id)
    stmt = select(DocumentShare).where(condition)
    if request_id is not None:
        stmt = stmt.where(DocumentShare.import_request_id == request_id)
    return list(await db.scalars(stmt.order_by(DocumentShare.shared_at.desc()).limit(500)))


async def get_share(
    db: AsyncSession, user: User, share_id: uuid.UUID, *, for_update: bool = False
) -> DocumentShare:
    _require_party(user)
    stmt = select(DocumentShare).where(
        DocumentShare.id == share_id,
        or_(DocumentShare.sender_id == user.id, DocumentShare.recipient_id == user.id),
    )
    if for_update:
        stmt = stmt.with_for_update()
    record = await db.scalar(stmt)
    if record is None:
        raise _not_found()
    return record


async def live_shares_to(
    db: AsyncSession, user: User, request_id: uuid.UUID
) -> list[DocumentShare]:
    """Document Center shares to the user on this order that can still be downloaded."""
    return [
        s
        for s in await db.scalars(
            select(DocumentShare).where(
                DocumentShare.import_request_id == request_id,
                DocumentShare.recipient_id == user.id,
                DocumentShare.version_id.is_not(None),
                DocumentShare.status != ShareStatus.REVOKED,
            )
        )
        if effective_share_status(s) in ("SHARED", "DOWNLOADED")
    ]


async def download(
    db: AsyncSession, user: User, share_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    """(bytes, content type, filename) of a shared file, for its recipient only."""
    record = await get_share(db, user, share_id, for_update=True)
    if record.recipient_id != user.id:
        raise _not_found()  # senders download their own documents from their own workspace
    status = effective_share_status(record)
    if status == "REVOKED":
        raise AppError(403, "SHARE_REVOKED", "The sender revoked access to this document.")
    if status == "EXPIRED":
        raise AppError(403, "SHARE_EXPIRED", "Access to this shared document has expired.")
    unavailable = AppError(403, "SHARE_UNAVAILABLE", "This shared document is no longer available.")
    request = await db.get(ImportRequest, record.import_request_id)
    if request is None:
        raise unavailable
    parties = await order_parties(db, request)
    if not {user.id, record.sender_id} <= parties.ids:
        raise unavailable
    if record.clearance_document_id is not None:
        clearance = await db.get(ClearanceDocument, record.clearance_document_id)
        if clearance is None:  # pragma: no cover - cascade
            raise unavailable
        data = await read_file(clearance.storage_key)
        label, number = CLEARANCE_DOCUMENT_LABELS[clearance.document_type], 1
        content_type, filename = clearance.content_type, clearance.original_filename
    else:
        document = await db.get(TradeDocument, record.document_id)
        version = await db.get(TradeDocumentVersion, record.version_id)
        if document is None or document.removed_at is not None or version is None:
            raise unavailable
        data = await read_file(version.storage_key)
        label, number = TRADE_DOCUMENT_LABELS[document.document_type], version.version
        content_type, filename = version.content_type, version.original_filename
    now = now_utc()
    first = record.first_downloaded_at is None
    record.first_downloaded_at = record.first_downloaded_at or now
    record.last_downloaded_at = now
    record.download_count += 1
    record.status = ShareStatus.DOWNLOADED
    db.add(DocumentDownloadLog(share_id=record.id, downloaded_by=user.id, downloaded_at=now))
    audit_service.record(
        db,
        "document.share_downloaded",
        actor_id=user.id,
        target_user_id=record.sender_id,
        ip=ip,
        entity_type="document_share",
        entity_id=record.id,
        details={"version": number, "import_request": request.reference},
    )
    if first:
        link = _link_for(request.id)
        activity_service.record(
            db,
            [record.sender_id],
            "document_downloaded",
            "Shared document downloaded",
            f"{record.recipient_company} downloaded {label}.",
            reference=request.reference,
            status="Downloaded",
            link=link,
            entity_type="document_share",
            entity_id=record.id,
        )
        activity_service.record(
            db,
            [user.id],
            "document_downloaded",
            "Document downloaded",
            f"You downloaded {label} shared by {record.sender_company}.",
            reference=request.reference,
            status="Downloaded",
            link=link,
            entity_type="document_share",
            entity_id=record.id,
        )
    return data, content_type, filename


async def revoke(
    db: AsyncSession, user: User, share_id: uuid.UUID, ip: str | None
) -> DocumentShare:
    record = await get_share(db, user, share_id, for_update=True)
    if record.sender_id != user.id:
        raise _not_found()
    if record.status is ShareStatus.REVOKED:
        return record
    record.status = ShareStatus.REVOKED
    record.revoked_at = now_utc()
    label = "A document"
    if record.clearance_document_id is not None:
        clearance = await db.get(ClearanceDocument, record.clearance_document_id)
        if clearance is not None:
            label = CLEARANCE_DOCUMENT_LABELS[clearance.document_type]
    else:
        document = await db.get(TradeDocument, record.document_id)
        if document is not None:
            label = TRADE_DOCUMENT_LABELS[document.document_type]
    request = await db.get(ImportRequest, record.import_request_id)
    reference = request.reference if request else ""
    audit_service.record(
        db,
        "document.share_revoked",
        actor_id=user.id,
        target_user_id=record.recipient_id,
        ip=ip,
        entity_type="document_share",
        entity_id=record.id,
        details={"import_request": reference},
    )
    link = _link_for(record.import_request_id)
    await notification_service.notify(
        db,
        [record.recipient_id],
        "document_share_revoked",
        "Document share revoked",
        f"{record.sender_company} revoked your access to {label}.",
        link=link,
        entity_type="document_share",
        entity_id=record.id,
        event_key="revoked",
    )
    activity_service.record(
        db,
        [user.id, record.recipient_id],
        "document_share_revoked",
        "Document share revoked",
        f"Access to {label} ({record.sender_company} → {record.recipient_company}) was revoked.",
        reference=reference,
        status="Revoked",
        link=link,
        entity_type="document_share",
        entity_id=record.id,
    )
    return record
