"""Database enums. Display strings for the frontend live in app.schemas.common."""

import enum


class Role(enum.StrEnum):
    IMPORTER = "IMPORTER"
    EXPORTER = "EXPORTER"
    CNF_AGENT = "CNF_AGENT"
    ADMINISTRATOR = "ADMINISTRATOR"
    DEVELOPER = "DEVELOPER"


class VerificationStatus(enum.StrEnum):
    EMAIL_UNVERIFIED = "EMAIL_UNVERIFIED"
    PENDING_VERIFICATION = "PENDING_VERIFICATION"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    VERIFIED = "VERIFIED"


class OtpPurpose(enum.StrEnum):
    EMAIL_VERIFY = "EMAIL_VERIFY"
    APPROVAL_LOGIN = "APPROVAL_LOGIN"
    PASSWORD_RESET = "PASSWORD_RESET"  # noqa: S105 - enum label
    EMAIL_CHANGE = "EMAIL_CHANGE"


SELF_REGISTER_ROLES = frozenset({Role.IMPORTER, Role.EXPORTER, Role.CNF_AGENT})
STAFF_ROLES = frozenset({Role.ADMINISTRATOR, Role.DEVELOPER})
