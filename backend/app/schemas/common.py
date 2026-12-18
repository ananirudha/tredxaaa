"""Shared schema pieces. The role code <-> display-string mapping lives only here."""

from typing import Annotated, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.models.enums import Role

RoleDisplay = Literal["Importer", "Exporter", "C&F Agent", "Administrator", "Developer"]
SelfRegisterRole = Literal["Importer", "Exporter", "C&F Agent"]

ROLE_TO_DISPLAY: dict[Role, RoleDisplay] = {
    Role.IMPORTER: "Importer",
    Role.EXPORTER: "Exporter",
    Role.CNF_AGENT: "C&F Agent",
    Role.ADMINISTRATOR: "Administrator",
    Role.DEVELOPER: "Developer",
}
DISPLAY_TO_ROLE: dict[str, Role] = {display: role for role, display in ROLE_TO_DISPLAY.items()}


def role_display(role: Role) -> RoleDisplay:
    return ROLE_TO_DISPLAY[role]


def role_from_display(display: str) -> Role:
    return DISPLAY_TO_ROLE[display]


def _normalize_email(value: str) -> str:
    """Full syntax validation, lower-cased.

    email-validator rejects special-use domains. The one exception made here is *.local,
    used by the seeded staff accounts (developer@tradexa.local): it is checked as if it
    were a .com address, then returned unchanged.
    """
    candidate = value
    local_suffix = ".local"
    if candidate.lower().endswith(local_suffix):
        candidate = candidate[: -len(local_suffix)] + ".com"
    try:
        validate_email(candidate, check_deliverability=False)
    except EmailNotValidError:
        raise ValueError("Enter a valid email address.") from None
    return value.lower()


Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3, max_length=254),
    AfterValidator(_normalize_email),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
OtpCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MessageOut(BaseModel):
    message: str
