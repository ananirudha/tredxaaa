import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import ProcessingStatus, RequirementLevel, RequirementSource, VerificationStatus


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class DocumentCategoryOut(_Out):
    code: str
    name: str
    position: int


class DocumentTypeOut(_Out):
    code: str
    name: str
    category: str
    typical_issuer: str | None
    uploadable: bool


class DocumentTypesResponse(BaseModel):
    categories: list[DocumentCategoryOut]
    types: list[DocumentTypeOut]


class DocumentVersionOut(_Out):
    id: uuid.UUID
    version_number: int
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    uploaded_at: datetime
    uploaded_by: str | None
    processing_status: ProcessingStatus
    verification_status: VerificationStatus
    superseded_at: datetime | None
    change_note: str | None


class DocumentOut(BaseModel):
    id: uuid.UUID
    shipment_id: uuid.UUID
    shipment_reference: str
    document_type: str
    document_type_name: str
    category: str
    issuer: str | None
    associated_party: str | None
    document_date: date | None
    processing_status: ProcessingStatus
    verification_status: VerificationStatus
    current_version: DocumentVersionOut | None
    version_count: int
    created_at: datetime
    updated_at: datetime


class UploadResult(BaseModel):
    filename: str
    ok: bool
    document: DocumentOut | None = None
    error: dict | None = None


class UploadResponse(BaseModel):
    results: list[UploadResult]


class UpdateDocumentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    document_type: str | None = Field(default=None, max_length=40)
    issuer: str | None = Field(default=None, max_length=200)
    associated_party: str | None = Field(default=None, max_length=200)
    document_date: date | None = None


class DownloadLink(BaseModel):
    url: str
    expires_in: int
    filename: str


class RequirementOut(BaseModel):
    document_type: str
    document_type_name: str
    category: str
    requirement: RequirementLevel
    condition: str | None
    condition_applies: bool | None
    needed: bool
    set_by: RequirementSource
    note: str | None
    source: str | None
    source_verified: bool
    document_ids: list[uuid.UUID]
    state: str = Field(description="missing | uploaded | processing | needs_attention | ready | not_needed")


class ReadinessOut(BaseModel):
    shipment_id: uuid.UUID
    readiness_percent: int = Field(
        description="Needed documents that are processed and verified, as a percent."
    )
    upload_percent: int = Field(description="Needed documents that have a file uploaded, as a percent.")
    needed: int
    ready: int
    uploaded: int
    missing: int
    needs_attention: int
    unconfirmed_conditions: int
    not_applicable: int
    verification_available: bool
    formula: str
    requirements: list[RequirementOut]


class UpdateRequirementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    condition_applies: bool | None = None
    requirement: RequirementLevel | None = None
    note: str | None = Field(default=None, max_length=1000)
