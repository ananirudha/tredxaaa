import uuid
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status

from app.core.deps import DbSession, Meta, Principal, require
from app.core.errors import AppError, not_found
from app.core.pagination import Page, clamp_limit
from app.core.permissions import Permission
from app.core.security import decode_file_token
from app.models import ProcessingStatus, VerificationStatus
from app.schemas.auth import MessageResponse
from app.schemas.documents import (
    DocumentOut,
    DocumentTypesResponse,
    DocumentVersionOut,
    DownloadLink,
    ReadinessOut,
    UpdateDocumentRequest,
    UpdateRequirementRequest,
    UploadResponse,
)
from app.services import documents as service
from app.services.storage import StorageError, content_disposition, get_storage

router = APIRouter(tags=["documents"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]


@router.get("/document-types", response_model=DocumentTypesResponse)
def document_types(principal: Reader, db: DbSession) -> DocumentTypesResponse:
    return service.list_types(db)


@router.post(
    "/shipments/{shipment_id}/documents", response_model=UploadResponse, status_code=status.HTTP_201_CREATED
)
async def upload_documents(
    shipment_id: uuid.UUID,
    principal: Writer,
    db: DbSession,
    meta: Meta,
    files: Annotated[list[UploadFile], File(description="PDF, JPG, JPEG or PNG files")],
    document_type: Annotated[str | None, Form(max_length=40)] = None,
) -> UploadResponse:
    """Upload one or more files. Each file becomes a document; each file gets its own result."""
    results = await service.upload_documents(db, principal, shipment_id, files, document_type, meta)
    return UploadResponse(results=results)


@router.get("/documents", response_model=Page[DocumentOut])
def list_documents(
    principal: Reader,
    db: DbSession,
    shipment_id: uuid.UUID | None = None,
    category: str | None = Query(default=None, max_length=40),
    document_type: str | None = Query(default=None, max_length=40),
    processing_status: ProcessingStatus | None = None,
    verification_status: VerificationStatus | None = None,
    q: str | None = Query(
        default=None, max_length=100, description="Search type, file name, issuer or shipment"
    ),
    cursor: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=100),
) -> Page[DocumentOut]:
    return service.list_documents(
        db,
        principal,
        shipment_id=shipment_id,
        category=category,
        document_type=document_type,
        processing_status=processing_status,
        verification_status=verification_status,
        q=q,
        cursor=cursor,
        limit=clamp_limit(limit),
    )


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(document_id: uuid.UUID, principal: Reader, db: DbSession) -> DocumentOut:
    return service.documents_out(db, [service.get_owned(db, principal, document_id)])[0]


@router.patch("/documents/{document_id}", response_model=DocumentOut)
def update_document(
    document_id: uuid.UUID, body: UpdateDocumentRequest, principal: Writer, db: DbSession, meta: Meta
) -> DocumentOut:
    return service.update_document(db, principal, document_id, body, meta)


@router.delete("/documents/{document_id}", response_model=MessageResponse)
def delete_document(document_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta) -> MessageResponse:
    service.delete_document(db, principal, document_id, meta)
    return MessageResponse(message="Document removed.")


@router.get("/documents/{document_id}/versions", response_model=list[DocumentVersionOut])
def list_versions(document_id: uuid.UUID, principal: Reader, db: DbSession) -> list[DocumentVersionOut]:
    return service.list_versions(db, principal, document_id)


@router.post(
    "/documents/{document_id}/versions", response_model=DocumentOut, status_code=status.HTTP_201_CREATED
)
async def add_version(
    document_id: uuid.UUID,
    principal: Writer,
    db: DbSession,
    meta: Meta,
    file: Annotated[UploadFile, File(description="The corrected or replacement file")],
    note: Annotated[str | None, Form(max_length=1000)] = None,
) -> DocumentOut:
    """Replace a document with a new version. Earlier versions are kept."""
    return await service.add_version(db, principal, document_id, file, note, meta)


@router.get("/document-versions/{version_id}/download", response_model=DownloadLink)
def download_link(version_id: uuid.UUID, principal: Reader, db: DbSession, meta: Meta) -> DownloadLink:
    """A short-lived private link to the file. Files are never public."""
    return service.download_link(db, principal, version_id, meta)


@router.get("/files/{token}", include_in_schema=False)
def serve_file(token: str, db: DbSession) -> Response:
    """Serves a file for a signed, short-lived link (local storage only)."""
    try:
        version_id = decode_file_token(token)
    except (jwt.InvalidTokenError, ValueError, KeyError) as exc:
        raise AppError(
            403, "link_expired", "This download link has expired. Open the document again."
        ) from exc
    version = service.version_for_file_token(db, version_id)
    try:
        data = get_storage().get(version.storage_key)
    except StorageError as exc:
        raise not_found("File") from exc
    return Response(
        content=data,
        media_type=version.mime_type,
        headers={
            "Content-Disposition": content_disposition(version.original_filename),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


@router.get("/shipments/{shipment_id}/readiness", response_model=ReadinessOut)
def shipment_readiness(shipment_id: uuid.UUID, principal: Reader, db: DbSession) -> ReadinessOut:
    """Document checklist and readiness for one shipment. The formula is returned with the result."""
    return service.readiness(db, principal, shipment_id)


@router.patch("/shipments/{shipment_id}/requirements/{type_code}", response_model=ReadinessOut)
def update_requirement(
    shipment_id: uuid.UUID,
    type_code: str,
    body: UpdateRequirementRequest,
    principal: Writer,
    db: DbSession,
    meta: Meta,
) -> ReadinessOut:
    """Confirm whether a conditional document applies, or change what this shipment needs (with a note)."""
    return service.update_requirement(db, principal, shipment_id, type_code, body, meta)
