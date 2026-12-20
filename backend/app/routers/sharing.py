"""Document sharing between the parties of an order (importer, confirmed exporter, accepted
C&F agent). The same endpoints serve every role; the service decides from the session who may
do what."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.schemas.exporter import ShareableDocumentOut, ShareIn, ShareOut, ShareTargetOut
from app.services import sharing_service

router = APIRouter(tags=["document sharing"])


@router.get("/documents/share-targets", response_model=list[ShareTargetOut])
async def share_targets(user: VerifiedBusiness, db: DbSession) -> list[ShareTargetOut]:
    return await sharing_service.targets(db, user)


@router.get("/documents/shareable", response_model=list[ShareableDocumentOut])
async def shareable(
    import_request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> list[ShareableDocumentOut]:
    return await sharing_service.shareable(db, user, import_request_id)


@router.get("/documents/shared", response_model=list[ShareOut])
async def shared(
    user: VerifiedBusiness,
    db: DbSession,
    direction: Annotated[str | None, Query(pattern="^(sent|received)$")] = None,
    import_request_id: uuid.UUID | None = None,
) -> list[ShareOut]:
    shares = await sharing_service.list_shares(db, user, direction, import_request_id)
    return await sharing_service.shares_out(db, user, shares)


@router.get("/documents/shared/sent", response_model=list[ShareOut])
async def shared_sent(user: VerifiedBusiness, db: DbSession) -> list[ShareOut]:
    shares = await sharing_service.list_shares(db, user, "sent", None)
    return await sharing_service.shares_out(db, user, shares)


@router.get("/documents/shared/received", response_model=list[ShareOut])
async def shared_received(user: VerifiedBusiness, db: DbSession) -> list[ShareOut]:
    shares = await sharing_service.list_shares(db, user, "received", None)
    return await sharing_service.shares_out(db, user, shares)


@router.post("/documents/{document_id}/share", response_model=ShareOut, status_code=201)
async def share_document(
    document_id: uuid.UUID, data: ShareIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ShareOut:
    enforce("document_share", ["30/minute"], str(user.id))
    record = await sharing_service.share(db, user, document_id, data, client.ip)
    return (await sharing_service.shares_out(db, user, [record]))[0]


@router.post(
    "/clearance-documents/{clearance_document_id}/share", response_model=ShareOut, status_code=201
)
async def share_clearance_document(
    clearance_document_id: uuid.UUID,
    data: ShareIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ShareOut:
    """A C&F agent shares a clearance record with the importer or the connected exporter."""
    enforce("document_share", ["30/minute"], str(user.id))
    record = await sharing_service.share_clearance(db, user, clearance_document_id, data, client.ip)
    return (await sharing_service.shares_out(db, user, [record]))[0]


@router.get("/documents/shared/{share_id}", response_model=ShareOut)
async def get_share(share_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> ShareOut:
    record = await sharing_service.get_share(db, user, share_id)
    return (await sharing_service.shares_out(db, user, [record]))[0]


@router.get("/documents/shared/{share_id}/download", response_class=Response)
async def download_share(
    share_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    data, content_type, filename = await sharing_service.download(db, user, share_id, client.ip)
    return attachment(data, content_type, filename)


@router.patch("/documents/shared/{share_id}/revoke", response_model=ShareOut)
async def revoke_share(
    share_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> ShareOut:
    record = await sharing_service.revoke(db, user, share_id, client.ip)
    return (await sharing_service.shares_out(db, user, [record]))[0]
