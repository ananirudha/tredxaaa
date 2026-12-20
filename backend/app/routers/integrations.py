"""Inbound integrations: official carrier / Customs updates (see official_updates_service)."""

from typing import Annotated

from fastapi import APIRouter, Header, Request
from pydantic import ValidationError

from app.core.deps import Client, DbSession
from app.core.errors import AppError
from app.core.rate_limit import enforce
from app.services import official_updates_service as official
from app.services.official_updates_service import OfficialUpdatesIn, OfficialUpdatesOut

router = APIRouter(prefix="/integrations", tags=["integrations"])
MAX_BODY_BYTES = 256 * 1024


@router.post("/official-updates", response_model=OfficialUpdatesOut)
async def official_updates(
    request: Request,
    db: DbSession,
    client: Client,
    x_tradexa_timestamp: Annotated[str | None, Header()] = None,
    x_tradexa_signature: Annotated[str | None, Header()] = None,
) -> OfficialUpdatesOut:
    enforce("official_updates", ["120/minute"], f"ip:{client.ip}")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise AppError(413, "PAYLOAD_TOO_LARGE", "The request body is too large.")
    # The signature is checked over the exact bytes received, before anything is parsed.
    official.verify_signature(raw, x_tradexa_timestamp, x_tradexa_signature)
    try:
        data = OfficialUpdatesIn.model_validate_json(raw)
    except ValidationError as exc:
        fields = {".".join(str(p) for p in e["loc"]): e["msg"] for e in exc.errors()}
        raise AppError(422, "VALIDATION_ERROR", "The update is not valid.", fields) from None
    return await official.ingest(db, data, client.ip)
