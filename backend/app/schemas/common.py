"""Shared schema pieces. The role code <-> display-string mapping lives only here."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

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


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
OtpCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{6}$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MessageOut(BaseModel):
    message: str
