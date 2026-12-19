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


class ApplicationStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class DocumentKind(enum.StrEnum):
    LICENCE = "LICENCE"
    TRADE_LICENCE = "TRADE_LICENCE"
    ETIN = "ETIN"
    BIN = "BIN"


class PaymentMethod(enum.StrEnum):
    BKASH = "BKASH"
    NAGAD = "NAGAD"
    CARD = "CARD"


class PaymentStatus(enum.StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
