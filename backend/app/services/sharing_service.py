"""Two-way document sharing between the importer and the exporter of a confirmed order.

Rules:
- the two companies are connected only through an order (import request) on which the
  exporter is CONFIRMED (accepting a trade request creates exactly that);
- a party shares only its own documents of that order (importer: party IMPORTER on its
  request; exporter: its own party EXPORTER documents), and only with the other party;
- a share points at one stored version: nothing is copied, the recipient can download it but
  never edit or replace it, and revoking stops future downloads without touching the file;
- every download is checked again (recipient, not revoked, not expired, document not
  removed, order connection still in place) and logged.
"""

import uuid
from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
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
from app.schemas.common import DOCUMENT_CATEGORY_LABELS, TRADE_DOCUMENT_LABELS, role_display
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


def _not_found(what: str = "Shared document") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def _require_party(user: User) -> None:
    if user.role not in (Role.IMPORTER, Role.EXPORTER):
        raise AppError(403, "FORBIDDEN", "Document sharing is between importers and exporters.")


async def _confirmed_exporter(db: AsyncSession, request_id: uuid.UUID) -> uuid.UUID | None:
    return await db.scalar(
        select(ImportRequestExporter.exporter_id).where(
            ImportRequestExporter.import_request_id == request_id,
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
        )
    )


async def _counterpart(db: AsyncSession, user: User, request: ImportRequest) -> uuid.UUID | None:
    """The other party of the order for this user, or None if the user isn't a party."""
    exporter_id = await _confirmed_exporter(db, request.id)
    if exporter_id is None:
        return None
    if user.id == request.importer_id:
        return exporter_id
    if user.id == exporter_id:
        return request.importer_id
    return None


async def _names(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str, Role]]:
    rows = await db.execute(select(User).where(User.id.in_(ids)))
    out = {}
    for (u,) in rows:
        out[u.id] = (await trade_service.company_of(db, u), u.full_name, u.role)
    return out


async def targets(db: AsyncSession, user: User) -> list[ShareTargetOut]:
    """Orders the user can share documents on, with the company on the other side."""
    _require_party(user)
    if user.role is Role.IMPORTER:
        rows = (
            await db.execute(
                select(ImportRequest, ImportRequestExporter.exporter_id)
                .join(
                    ImportRequestExporter,
                    ImportRequestExporter.import_request_id == ImportRequest.id,
                )
                .where(
                    ImportRequest.importer_id == user.id,
                    ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
                )
                .order_by(ImportRequest.created_at.desc())
            )
        ).all()
    else:
        rows = (
            await db.execute(
                select(ImportRequest, ImportRequest.importer_id)
                .join(
                    ImportRequestExporter,
                    ImportRequestExporter.import_request_id == ImportRequest.id,
                )
                .where(
                    ImportRequestExporter.exporter_id == user.id,
                    ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
                )
                .order_by(ImportRequest.created_at.desc())
            )
        ).all()
    names = await _names(db, {other for _, other in rows})
    return [
        ShareTargetOut(
            order=ShareOrderOut(id=r.id, reference=r.reference, title=r.title),
            counterpart=SharePartyOut(
                id=other,
                company=names[other][0],
                name=names[other][1],
                role=role_display(names[other][2]),
            ),
        )
        for r, other in rows
    ]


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


async def shareable(
    db: AsyncSession, user: User, request_id: uuid.UUID
) -> list[ShareableDocumentOut]:
    _require_party(user)
    request = await db.get(ImportRequest, request_id)
    if request is None or await _counterpart(db, user, request) is None:
        raise _not_found("Order")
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
    shared = set(
        await db.scalars(
            select(DocumentShare.version_id).where(
                DocumentShare.sender_id == user.id,
                DocumentShare.import_request_id == request.id,
                DocumentShare.status != ShareStatus.REVOKED,
            )
        )
    )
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
                already_shared=v.id in shared,
            )
        )
    return out


async def share(
    db: AsyncSession, user: User, document_id: uuid.UUID, data: ShareIn, ip: str | None
) -> DocumentShare:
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
    counterpart = await _counterpart(db, user, request)
    if counterpart is None:
        raise AppError(
            409,
            "NOT_CONNECTED",
            "Documents can be shared once the exporter is confirmed on this order.",
        )
    if data.recipient_id != counterpart:
        message = "Choose the other party of this order."
        raise AppError(422, "VALIDATION_ERROR", message, {"recipient_id": message})
    version_id = data.version_id or document.current_version_id
    version = await db.scalar(
        select(TradeDocumentVersion).where(
            TradeDocumentVersion.id == version_id,
            TradeDocumentVersion.document_id == document.id,
        )
    )
    if version is None:
        raise _not_found("Document version")
    existing = await db.scalar(
        select(DocumentShare).where(
            DocumentShare.version_id == version.id,
            DocumentShare.recipient_id == counterpart,
            DocumentShare.status != ShareStatus.REVOKED,
        )
    )
    if existing is not None:
        if effective_share_status(existing) != "EXPIRED":
            raise AppError(
                409, "ALREADY_SHARED", "This version is already shared with that company."
            )
        existing.status = ShareStatus.REVOKED  # an expired share makes way for a new one
        existing.revoked_at = now_utc()
        await db.flush()
    names = await _names(db, {user.id, counterpart})
    trade_id = await db.scalar(
        select(TradeRequest.id).where(TradeRequest.import_request_id == request.id)
    )
    now = now_utc()
    record = DocumentShare(
        document_id=document.id,
        version_id=version.id,
        import_request_id=request.id,
        trade_request_id=trade_id,
        sender_id=user.id,
        sender_company=names[user.id][0],
        recipient_id=counterpart,
        recipient_company=names[counterpart][0],
        note=data.note,
        status=ShareStatus.SHARED,
        shared_at=now,
        expires_at=now + timedelta(days=data.expires_in_days) if data.expires_in_days else None,
    )
    db.add(record)
    await db.flush()
    label = TRADE_DOCUMENT_LABELS[document.document_type]
    audit_service.record(
        db,
        "document.shared",
        actor_id=user.id,
        target_user_id=counterpart,
        ip=ip,
        entity_type="document_share",
        entity_id=record.id,
        details={
            "document_id": str(document.id),
            "version": version.version,
            "import_request": request.reference,
        },
    )
    link = {"page": "Documents", "id": str(request.id), "action": "shared"}
    await notification_service.notify(
        db,
        [counterpart],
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
        [counterpart],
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


async def shares_out(db: AsyncSession, user: User, shares: list[DocumentShare]) -> list[ShareOut]:
    if not shares:
        return []
    documents = {
        d.id: d
        for d in await db.scalars(
            select(TradeDocument).where(TradeDocument.id.in_({s.document_id for s in shares}))
        )
    }
    versions = {
        v.id: v
        for v in await db.scalars(
            select(TradeDocumentVersion).where(
                TradeDocumentVersion.id.in_({s.version_id for s in shares})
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
        document, version, order = (
            documents[s.document_id],
            versions[s.version_id],
            orders[s.import_request_id],
        )
        status = effective_share_status(s)
        received = s.recipient_id == user.id
        sender, recipient = people[s.sender_id], people[s.recipient_id]
        out.append(
            ShareOut(
                id=s.id,
                direction="RECEIVED" if received else "SENT",
                status=status,
                status_label=SHARE_STATUS_LABELS[status],
                document_id=document.id,
                version_id=version.id,
                document_type=TRADE_DOCUMENT_LABELS[document.document_type],
                category=document.category.value,
                category_label=DOCUMENT_CATEGORY_LABELS[document.category],
                filename=version.original_filename,
                size=version.size_bytes,
                content_type=version.content_type,
                version=version.version,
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
                can_download=received
                and status in ("SHARED", "DOWNLOADED")
                and document.removed_at is None,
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


async def download(
    db: AsyncSession, user: User, share_id: uuid.UUID, ip: str | None
) -> tuple[bytes, TradeDocumentVersion]:
    record = await get_share(db, user, share_id, for_update=True)
    if record.recipient_id != user.id:
        raise _not_found()  # senders download their own documents from their Document Center
    status = effective_share_status(record)
    if status == "REVOKED":
        raise AppError(403, "SHARE_REVOKED", "The sender revoked access to this document.")
    if status == "EXPIRED":
        raise AppError(403, "SHARE_EXPIRED", "Access to this shared document has expired.")
    document = await db.get(TradeDocument, record.document_id)
    request = await db.get(ImportRequest, record.import_request_id)
    if (
        document is None
        or document.removed_at is not None
        or request is None
        or await _counterpart(db, user, request) != record.sender_id
    ):
        raise AppError(403, "SHARE_UNAVAILABLE", "This shared document is no longer available.")
    version = await db.get(TradeDocumentVersion, record.version_id)
    if version is None:  # pragma: no cover - cascade
        raise _not_found()
    data = await read_file(version.storage_key)
    now = now_utc()
    first = record.first_downloaded_at is None
    record.first_downloaded_at = record.first_downloaded_at or now
    record.last_downloaded_at = now
    record.download_count += 1
    record.status = ShareStatus.DOWNLOADED
    db.add(DocumentDownloadLog(share_id=record.id, downloaded_by=user.id, downloaded_at=now))
    label = TRADE_DOCUMENT_LABELS[document.document_type]
    audit_service.record(
        db,
        "document.share_downloaded",
        actor_id=user.id,
        target_user_id=record.sender_id,
        ip=ip,
        entity_type="document_share",
        entity_id=record.id,
        details={"version": version.version, "import_request": request.reference},
    )
    if first:
        activity_service.record(
            db,
            [record.sender_id],
            "document_downloaded",
            "Shared document downloaded",
            f"{record.recipient_company} downloaded {label}.",
            reference=request.reference,
            status="Downloaded",
            link={"page": "Documents", "id": str(request.id), "action": "shared"},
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
            link={"page": "Documents", "id": str(request.id), "action": "shared"},
            entity_type="document_share",
            entity_id=record.id,
        )
    return data, version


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
    document = await db.get(TradeDocument, record.document_id)
    request = await db.get(ImportRequest, record.import_request_id)
    label = TRADE_DOCUMENT_LABELS[document.document_type] if document else "A document"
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
    link = {"page": "Documents", "id": str(record.import_request_id), "action": "shared"}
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
