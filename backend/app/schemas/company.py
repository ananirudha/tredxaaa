import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models import MemberRole


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class UpdateCompanyRequest(_Strict):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=40)
    address: str | None = Field(default=None, max_length=2000)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class MemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role: MemberRole
    joined_at: datetime


class CreateInvitationRequest(_Strict):
    email: EmailStr
    role: MemberRole = MemberRole.IMPORTER_STAFF


class UpdateMemberRequest(_Strict):
    role: MemberRole


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: MemberRole
    expires_at: datetime
    accepted_at: datetime | None
    status: Literal["PENDING", "ACCEPTED", "EXPIRED"] = "PENDING"
    invited_by_name: str | None = None
    created_at: datetime | None = None
    email_sent: bool | None = Field(
        default=None,
        description="Only on create and resend: whether the invitation email went out. False when email "
        "is not configured on this server; the operator can then create a link with `tradexa invite`.",
    )
