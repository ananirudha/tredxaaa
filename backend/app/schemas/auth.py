import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.security import MIN_PASSWORD_LENGTH
from app.models import CompanyKind, MemberRole

Password = Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)
Name = Field(min_length=1, max_length=100)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(_Strict):
    first_name: str = Name
    last_name: str = Name
    email: EmailStr
    password: str = Password
    accepted_terms: bool
    company_name: str | None = Field(default=None, max_length=200)

    @field_validator("accepted_terms")
    @classmethod
    def _must_accept(cls, value: bool) -> bool:
        if not value:
            raise ValueError("You must accept the Terms of Service and Privacy Policy.")
        return value


class LoginRequest(_Strict):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = False


class GoogleLoginRequest(_Strict):
    credential: str = Field(min_length=10, max_length=8000)


class ForgotPasswordRequest(_Strict):
    email: EmailStr


class ResetPasswordRequest(_Strict):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Password


class ChangePasswordRequest(_Strict):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Password


class AcceptInvitationRequest(_Strict):
    token: str = Field(min_length=10, max_length=200)
    first_name: str = Name
    last_name: str = Name
    password: str = Password


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: CompanyKind
    name: str | None
    contact_email: str | None
    contact_phone: str | None
    address: str | None
    country: str | None


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    first_name: str
    last_name: str
    full_name: str
    phone: str | None
    role: MemberRole
    role_label: str
    permissions: list[str]
    company: CompanyOut


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: MeResponse


class UpdateMeRequest(_Strict):
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    phone: str | None = Field(default=None, max_length=40)


class SessionOut(BaseModel):
    id: uuid.UUID
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_used_at: datetime
    current: bool


class MessageResponse(BaseModel):
    message: str
