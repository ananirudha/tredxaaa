import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.deps import DbSession, Meta, Principal, require
from app.core.errors import AppError
from app.core.permissions import Permission
from app.schemas.ai import AiStatusOut, DocumentExtractionResponse, GrantConsentRequest
from app.schemas.auth import MessageResponse
from app.services import ai_processing as service

router = APIRouter(tags=["ai"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]
Owner = Annotated[Principal, Depends(require(Permission.COMPANY_MANAGE))]


@router.get("/ai/status", response_model=AiStatusOut)
def ai_status(principal: Reader, db: DbSession) -> AiStatusOut:
    """Whether AI processing is configured on this server and whether the company has consented."""
    return AiStatusOut(**service.status(db, principal), can_manage=principal.has(Permission.COMPANY_MANAGE))


@router.post("/ai/consent", response_model=MessageResponse)
def grant_consent(body: GrantConsentRequest, principal: Owner, db: DbSession, meta: Meta) -> MessageResponse:
    """Turn AI processing on for the company. Only account owners can do this."""
    if not body.accept:
        raise AppError(422, "consent_not_accepted", "Tick the box to agree before turning AI processing on.")
    service.grant_consent(db, principal, body.policy_version, meta)
    return MessageResponse(message="AI processing is on.")


@router.delete("/ai/consent", response_model=MessageResponse)
def withdraw_consent(principal: Owner, db: DbSession, meta: Meta) -> MessageResponse:
    """Turn AI processing off. Queued documents are not sent."""
    cancelled = service.withdraw_consent(db, principal, meta)
    suffix = (
        f" {cancelled} queued document{'s' if cancelled != 1 else ''} will not be sent." if cancelled else ""
    )
    return MessageResponse(message="AI processing is off." + suffix)


@router.post("/documents/{document_id}/process", response_model=MessageResponse, status_code=202)
def process_document(document_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta) -> MessageResponse:
    """Queue the current version of a document for AI reading."""
    service.request_processing(db, principal, document_id, meta)
    return MessageResponse(message="Queued for AI reading.")


@router.get("/documents/{document_id}/extraction", response_model=DocumentExtractionResponse)
def document_extraction(
    document_id: uuid.UUID, principal: Reader, db: DbSession
) -> DocumentExtractionResponse:
    """What the AI read from the current version, as written in the document (not verified)."""
    return DocumentExtractionResponse(**service.extraction_for(db, principal, document_id))
