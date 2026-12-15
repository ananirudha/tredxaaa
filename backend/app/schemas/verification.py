import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import FindingSeverity


class EvidenceOut(BaseModel):
    source: str
    label: str
    value: str
    page: int | None = None
    quote: str | None = None
    document_id: str | None = None
    version_id: str | None = None
    field_key: str | None = None


class FindingOut(BaseModel):
    id: uuid.UUID
    check_code: str
    field_label: str
    severity: FindingSeverity
    title: str
    message: str
    evidence: list[EvidenceOut]
    document_ids: list[str]
    acknowledged: bool
    accepted_note: str | None = None
    accepted_in_review: str | None = Field(
        default=None, description="Reference of the human review that accepted this result, if any."
    )


class RunOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    trigger: str
    rules_version: str
    summary: dict


class VerificationOut(BaseModel):
    run: RunOut | None
    findings: list[FindingOut]


class AcknowledgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str = Field(min_length=1, max_length=1000)
