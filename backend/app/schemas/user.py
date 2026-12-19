import re
import uuid
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.models import User
from app.models.enums import ApplicationStatus, VerificationStatus
from app.schemas.common import Email, Name, OtpCode, RoleDisplay, StrictModel, role_display

StatusName = Literal["EMAIL_UNVERIFIED", "PENDING_VERIFICATION", "APPROVED", "REJECTED", "VERIFIED"]


def photo_url(user: User) -> str | None:
    if not user.photo_path:
        return None
    # The file name changes on every upload, so it doubles as a cache-buster.
    return f"/api/users/{user.id}/photo?v={PurePosixPath(user.photo_path).stem[:12]}"


class UserOut(BaseModel):
    id: uuid.UUID
    name: str
    first_name: str
    last_name: str
    email: str
    phone: str | None
    company: str | None
    photo_url: str | None
    role: RoleDisplay
    verification_status: StatusName
    must_change_password: bool

    @classmethod
    def from_user(cls, user: User) -> "UserOut":
        return cls(
            id=user.id,
            name=user.full_name,
            first_name=user.first_name,
            last_name=user.last_name,
            email=user.email,
            phone=user.phone,
            company=user.company_name,
            photo_url=photo_url(user),
            role=role_display(user.role),
            verification_status=VerificationStatus(user.verification_status).value,
            must_change_password=user.must_change_password,
        )


_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
_BD_LOCAL = re.compile(r"^01\d{9}$")


def normalize_phone(value: str | None) -> str | None:
    if value is None:
        return None
    compact = re.sub(r"[\s\-().]", "", value)
    if not compact:
        return None
    if _BD_LOCAL.match(compact):  # 01XXXXXXXXX -> +8801XXXXXXXXX
        compact = "+880" + compact[1:]
    elif compact.startswith("00"):
        compact = "+" + compact[2:]
    if not _E164.match(compact):
        raise ValueError("Enter the phone number in international format, e.g. +8801712345678.")
    return compact


class ProfileUpdateIn(StrictModel):
    first_name: Name | None = None
    last_name: Annotated[str, StringConstraints(max_length=100)] | None = None
    name: Annotated[str, StringConstraints(min_length=1, max_length=201)] | None = None
    phone: Annotated[str, StringConstraints(max_length=32)] | None = None
    company: Annotated[str, StringConstraints(max_length=200)] | None = None
    # Accepted only so the server can refuse it explicitly; see user_service.update_profile.
    role: str | None = None
    email: str | None = None

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        return normalize_phone(value) if value is not None else None


class EmailChangeIn(StrictModel):
    new_email: Email
    password: Annotated[str, StringConstraints(max_length=128)] | None = None


class EmailChangeConfirmIn(StrictModel):
    new_email: Email
    code: OtpCode


class DeleteAccountIn(StrictModel):
    password: Annotated[str, StringConstraints(max_length=128)] | None = None


class PhotoOut(BaseModel):
    photo_url: str


class AdminUserOut(UserOut):
    created_at: datetime
    is_active: bool
    account_status: Literal["ACTIVE", "SUSPENDED", "DEACTIVATED"] = "ACTIVE"
    last_login_at: datetime | None = None
    email_verified: bool = False
    application_id: uuid.UUID | None = None
    application_status: (
        Literal["DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "CHANGES_REQUESTED"] | None
    ) = None
    application_reference: str | None = None
    import_request_count: int = 0
    assignment_count: int = 0

    @classmethod
    def from_user(
        cls,
        user: User,
        application_status: ApplicationStatus | None = None,
        application_reference: str | None = None,
        *,
        application_id: uuid.UUID | None = None,
        import_request_count: int = 0,
        assignment_count: int = 0,
    ) -> "AdminUserOut":
        base = UserOut.from_user(user).model_dump()
        return cls(
            **base,
            created_at=user.created_at,
            is_active=user.is_active,
            account_status=user.account_status.value,
            last_login_at=user.last_login_at,
            email_verified=user.email_verified_at is not None,
            application_id=application_id,
            application_status=(
                ApplicationStatus(application_status).value if application_status else None
            ),
            application_reference=application_reference,
            import_request_count=import_request_count,
            assignment_count=assignment_count,
        )


class AdminUserPage(BaseModel):
    items: list[AdminUserOut]
    total: int
    page: int
    size: int


class RejectIn(StrictModel):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


class AdminListQuery(BaseModel):
    status: StatusName | None = None
    role: RoleDisplay | None = None
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)
