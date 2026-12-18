import re
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.schemas.common import Email, Name, OtpCode, RoleDisplay, SelfRegisterRole, StrictModel
from app.schemas.user import UserOut

# Registration matches the "Minimum 8 characters" hint on the register screen.
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
AnyPassword = Annotated[str, StringConstraints(min_length=1, max_length=128)]

PASSWORD_RULES = (
    (re.compile(r".{8,}", re.S), "at least 8 characters"),
    (re.compile(r"[A-Z]"), "an uppercase letter"),
    (re.compile(r"[a-z]"), "a lowercase letter"),
    (re.compile(r"\d"), "a number"),
    (re.compile(r"[^A-Za-z0-9]"), "a special character"),
)


def check_strong_password(value: str) -> str:
    """The rules the ChangePassword screen shows."""
    missing = [label for rule, label in PASSWORD_RULES if not rule.search(value)]
    if missing:
        raise ValueError("The new password needs " + ", ".join(missing) + ".")
    return value


class SendOtpIn(StrictModel):
    email: Email


class VerifyEmailOtpIn(StrictModel):
    email: Email
    code: OtpCode


class EmailVerificationOut(BaseModel):
    email_verification_token: str
    expires_in: int


class RegisterIn(StrictModel):
    first_name: Name
    last_name: Name
    email: Email
    password: Password
    account_type: SelfRegisterRole
    accept_terms: bool
    email_verification_token: str | None = Field(default=None, max_length=2048)

    @field_validator("accept_terms")
    @classmethod
    def _terms(cls, value: bool) -> bool:
        if not value:
            raise ValueError("You must accept the Terms of Service and Privacy Policy.")
        return value


class LoginIn(StrictModel):
    email: Email
    password: AnyPassword
    remember_me: bool = False


class LoginOtpIn(StrictModel):
    email: Email
    code: OtpCode
    remember_me: bool = False


class GoogleIn(StrictModel):
    credential: Annotated[str, StringConstraints(min_length=10, max_length=8192)]
    remember_me: bool = False


class ForgotPasswordIn(StrictModel):
    email: Email


class ResetPasswordIn(StrictModel):
    email: Email
    code: OtpCode
    new_password: Password


class ChangePasswordIn(StrictModel):
    current_password: AnyPassword
    new_password: Annotated[str, StringConstraints(max_length=128)]

    @field_validator("new_password")
    @classmethod
    def _strong(cls, value: str) -> str:
        return check_strong_password(value)


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int
    user: UserOut


class GoogleTokenOut(TokenOut):
    """isGoogleAuthUser in the frontend checks top-level name, email and role."""

    name: str
    email: str
    role: RoleDisplay


class OtpRequiredOut(BaseModel):
    otp_required: Literal[True] = True
    email: str
