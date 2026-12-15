import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models import JobStatus, Readability


class ConsentOut(BaseModel):
    granted_at: datetime
    granted_by: str | None
    policy_version: str
    current: bool


class AiStatusOut(BaseModel):
    configured: bool
    provider: str
    policy_version: str
    policy_text: str
    consent: ConsentOut | None
    can_manage: bool


class GrantConsentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accept: bool
    policy_version: str


class JobOut(BaseModel):
    status: JobStatus
    attempts: int
    error_code: str | None
    updated_at: datetime


class ExtractedFieldOut(BaseModel):
    key: str
    label: str
    value: str
    page: int | None
    quote: str | None


class SuggestedType(BaseModel):
    code: str
    name: str


class ExtractionOut(BaseModel):
    model: str
    created_at: datetime
    readability: Readability
    detected_type: str | None
    suggested_type: SuggestedType | None
    fields: list[ExtractedFieldOut]
    notes: list[str]


class DocumentExtractionResponse(BaseModel):
    document_id: uuid.UUID
    version_id: uuid.UUID
    job: JobOut | None
    extraction: ExtractionOut | None
