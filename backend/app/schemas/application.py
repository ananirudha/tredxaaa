"""Business registration schemas.

The validators mirror source/src/validation.ts rule for rule (the frontend checks first; the
server is the authority). Rules that depend on the account type (which legal fields are
required, the business phone for C&F agents) live in application_service.
"""

import re
import unicodedata
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from app.models import (
    ApplicationDocument,
    ApplicationStatus,
    BusinessApplication,
    DocumentKind,
    Payment,
    PaymentMethod,
    PaymentStatus,
)
from app.schemas.common import Email, RoleDisplay, StrictModel, role_display
from app.schemas.user import normalize_phone

# Bangladesh has no daylight saving time: "today" is the date in UTC+6, like the browser's.
BD_TZ = timezone(timedelta(hours=6))


def today_bd() -> date:
    return datetime.now(UTC).astimezone(BD_TZ).date()


def _capitalize(text: str) -> str:
    return text[:1].upper() + text[1:]


def _compact_phone(value: str) -> str:
    return re.sub(r"[\s\-().]", "", value)


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


# ---- rules (each mirrors a function in validation.ts) ------------------------


def required_text(label: str, min_length: int = 2, max_length: int = 200) -> Callable[[str], str]:
    def check(value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError(f"Enter {label}.")
        if len(text) < min_length:
            raise ValueError(f"{_capitalize(label)} must be at least {min_length} characters.")
        if len(text) > max_length:
            raise ValueError(f"{_capitalize(label)} must be at most {max_length} characters.")
        return text

    return check


def _letters_and(extra: str) -> Callable[[str], bool]:
    """^\\p{L}[\\p{L}\\p{M}<extra>]*$ - str.isalpha() is exactly the Unicode letter classes."""

    def matches(text: str) -> bool:
        if not text or not text[0].isalpha():
            return False
        return all(
            ch.isalpha() or unicodedata.category(ch).startswith("M") or ch in extra
            for ch in text[1:]
        )

    return matches


_is_name = _letters_and(" .'-")
_is_place = _letters_and(" .'()-")


def person_name(label: str) -> Callable[[str], str]:
    base = required_text(label, 2, 100)

    def check(value: str) -> str:
        text = base(value)
        if not _is_name(text):
            raise ValueError(
                f"{_capitalize(label)} can only contain letters, spaces, dots, apostrophes "
                "and hyphens."
            )
        return text

    return check


def place(label: str) -> Callable[[str], str]:
    base = required_text(label, 2, 100)

    def check(value: str) -> str:
        text = base(value)
        if not _is_place(text):
            raise ValueError(f"{_capitalize(label)} can only contain letters.")
        return text

    return check


_BD_MOBILE = re.compile(r"^(?:\+?880|0)1[3-9]\d{8}$")
_BUSINESS_PHONE = re.compile(r"^(?:\+[1-9]\d{7,14}|0\d{8,10})$")
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-/ ]{2,28}[A-Za-z0-9]$")
_TLD = re.compile(r"\.[a-z]{2,}$", re.IGNORECASE)


def bd_mobile(value: str) -> str:
    """01XXXXXXXXX, 8801XXXXXXXXX or +8801XXXXXXXXX -> +8801XXXXXXXXX."""
    phone = _compact_phone(value)
    if not phone:
        raise ValueError("Enter your mobile number.")
    if not _BD_MOBILE.match(phone):
        raise ValueError(
            "Enter a valid Bangladeshi mobile number, e.g. 01712345678 or +8801712345678."
        )
    if phone.startswith("880"):
        phone = "+" + phone
    normalized = normalize_phone(phone)
    assert normalized is not None  # noqa: S101 - the pattern guarantees a number
    return normalized


def business_phone(value: str) -> str:
    """A Bangladeshi mobile, a local landline (0XXXXXXXX...) or an international number."""
    phone = _compact_phone(value)
    if not _BUSINESS_PHONE.match(phone):
        raise ValueError(
            "Enter a valid phone number, e.g. 01712345678, 029123456 or +8801712345678."
        )
    # Mobiles are stored in E.164 like the contact phone; landlines keep their local form.
    if re.fullmatch(r"01\d{9}", phone):
        return normalize_phone(phone) or phone
    return phone


def website(value: str) -> str:
    text = value.strip()
    message = "Enter a full website address starting with https://, e.g. https://example.com."
    if re.search(r"\s", text):
        raise ValueError(message)
    try:
        parts = urlsplit(text)
        host = parts.hostname or ""
    except ValueError:
        raise ValueError(message) from None
    if parts.scheme not in ("http", "https") or not _TLD.search(host):
        raise ValueError(message)
    if len(text) > 300:
        raise ValueError("The website address must be at most 300 characters.")
    return text


def reference(label: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError(f"Enter the {label}.")
        if not _REFERENCE.match(text):
            raise ValueError(
                f"The {label} must be 4–30 characters: letters, numbers, dashes, slashes "  # noqa: RUF001
                "or spaces."
            )
        return text

    return check


def etin(value: str) -> str:
    tin = re.sub(r"\s", "", value)
    if not tin:
        raise ValueError("Enter your e-TIN number.")
    if not re.fullmatch(r"\d{12}", tin):
        raise ValueError("The e-TIN number must be exactly 12 digits.")
    return tin


def bin_vat(value: str) -> str:
    digits = re.sub(r"[\s-]", "", value)
    if not re.fullmatch(r"\d{9}|\d{13}", digits):
        raise ValueError("The BIN/VAT number must be 9 or 13 digits.")
    return digits


def not_future(label: str) -> Callable[[date], date]:
    def check(value: date) -> date:
        if value > today_bd():
            raise ValueError(f"The {label} cannot be in the future.")
        return value

    return check


def not_expired(value: date) -> date:
    if value < today_bd():
        raise ValueError("This licence has expired. Renew it before registering.")
    return value


# ---- reusable annotated types --------------------------------------------------


def _optional[T](check: Callable[[T], T]) -> Callable[[T | None], T | None]:
    def run(value: T | None) -> T | None:
        return None if value is None else check(value)

    return run


PersonName = Annotated[str, AfterValidator(person_name("your full name"))]
Designation = Annotated[str, AfterValidator(required_text("your designation", 2, 100))]
BdMobile = Annotated[str, AfterValidator(bd_mobile)]
CompanyName = Annotated[str, AfterValidator(required_text("the company name"))]
BusinessType = Annotated[str, AfterValidator(required_text("the business type"))]
Address = Annotated[str, AfterValidator(required_text("the address", 5, 300))]
District = Annotated[str, AfterValidator(place("the district"))]
City = Annotated[str, AfterValidator(place("the city"))]
Country = Annotated[str, AfterValidator(place("the country"))]
OptionalBusinessPhone = Annotated[
    str | None, BeforeValidator(_blank_to_none), AfterValidator(_optional(business_phone))
]
OptionalWebsite = Annotated[
    str | None, BeforeValidator(_blank_to_none), AfterValidator(_optional(website))
]
LicenceNumber = Annotated[str, AfterValidator(reference("licence number"))]
TradeLicenceNumber = Annotated[str, AfterValidator(reference("Trade Licence number"))]
Etin = Annotated[str, AfterValidator(etin)]
OptionalBin = Annotated[
    str | None, BeforeValidator(_blank_to_none), AfterValidator(_optional(bin_vat))
]
OptionalIssuingAuthority = Annotated[
    str | None,
    BeforeValidator(_blank_to_none),
    AfterValidator(_optional(required_text("the issuing authority"))),
]
OptionalCustomsStation = Annotated[
    str | None,
    BeforeValidator(_blank_to_none),
    AfterValidator(_optional(required_text("the customs station or jurisdiction"))),
]
OptionalRegistrationDate = Annotated[
    date | None,
    BeforeValidator(_blank_to_none),
    AfterValidator(_optional(not_future("registration date"))),
]
OptionalIssueDate = Annotated[
    date | None,
    BeforeValidator(_blank_to_none),
    AfterValidator(_optional(not_future("licence issue date"))),
]
OptionalExpiryDate = Annotated[
    date | None, BeforeValidator(_blank_to_none), AfterValidator(_optional(not_expired))
]


# ---- requests --------------------------------------------------------------------


class PersonalIn(StrictModel):
    contact_name: PersonName = ""
    contact_email: Email
    contact_phone: BdMobile = ""
    designation: Designation = ""


class BusinessIn(StrictModel):
    company_name: CompanyName = ""
    business_type: BusinessType = ""
    address: Address = ""
    district: District = ""
    city: City = ""
    country: Country = ""
    business_phone: OptionalBusinessPhone = None
    website: OptionalWebsite = None


class LegalIn(StrictModel):
    licence_number: LicenceNumber = ""
    licence_registration_date: OptionalRegistrationDate = None
    licence_expiry_date: OptionalExpiryDate = None
    licence_issue_date: OptionalIssueDate = None
    issuing_authority: OptionalIssuingAuthority = None
    customs_station: OptionalCustomsStation = None
    trade_licence_number: TradeLicenceNumber = ""
    etin_number: Etin = ""
    bin_vat_number: OptionalBin = None


PaymentMethodDisplay = Literal["bKash", "Nagad", "Debit/Credit card"]

# The one place payment method codes meet their display strings.
PAYMENT_METHOD_TO_DISPLAY: dict[PaymentMethod, PaymentMethodDisplay] = {
    PaymentMethod.BKASH: "bKash",
    PaymentMethod.NAGAD: "Nagad",
    PaymentMethod.CARD: "Debit/Credit card",
}
DISPLAY_TO_PAYMENT_METHOD = {d: m for m, d in PAYMENT_METHOD_TO_DISPLAY.items()}


class PayIn(StrictModel):
    method: PaymentMethodDisplay
    simulate_failure: bool = False


def parse_document_kind(value: str) -> DocumentKind | None:
    try:
        return DocumentKind(value.upper())
    except ValueError:
        return None


# ---- responses -------------------------------------------------------------------

ApplicationStatusName = Literal["DRAFT", "SUBMITTED", "APPROVED", "REJECTED", "CHANGES_REQUESTED"]
DocumentKindName = Literal["LICENCE", "TRADE_LICENCE", "ETIN", "BIN"]
PaymentStatusName = Literal["PENDING", "SUCCEEDED", "FAILED"]


class DocumentOut(BaseModel):
    kind: DocumentKindName
    filename: str
    size: int
    content_type: str
    uploaded_at: datetime

    @classmethod
    def from_document(cls, doc: ApplicationDocument) -> "DocumentOut":
        return cls(
            kind=DocumentKind(doc.kind).value,
            filename=doc.original_filename,
            size=doc.size_bytes,
            content_type=doc.content_type,
            uploaded_at=doc.uploaded_at,
        )


class PaymentOut(BaseModel):
    id: uuid.UUID
    method: PaymentMethodDisplay
    status: PaymentStatusName
    amount: int = Field(description="Minor units (poisha): 100000 = 1,000 BDT.")
    currency: str
    failure_reason: str | None
    paid_at: datetime | None
    created_at: datetime
    is_test: bool = False
    provider: str = ""

    @classmethod
    def from_payment(cls, payment: Payment) -> "PaymentOut":
        return cls(
            is_test=payment.is_test,
            provider=payment.provider,
            id=payment.id,
            method=PAYMENT_METHOD_TO_DISPLAY[PaymentMethod(payment.method)],
            status=PaymentStatus(payment.status).value,
            amount=payment.amount_minor,
            currency=payment.currency,
            failure_reason=payment.failure_reason,
            paid_at=payment.paid_at,
            created_at=payment.created_at,
        )


class ChangesRequestedOut(BaseModel):
    message: str
    documents: list[DocumentKindName]
    steps: list[int]
    requested_at: datetime


class RequirementsOut(BaseModel):
    required_documents: dict[str, list[DocumentKindName]]
    fee_amount: int
    fee_currency: str
    review_sla_hours: int


class ApplicationOut(BaseModel):
    id: uuid.UUID
    reference: str | None
    status: ApplicationStatusName
    account_type: RoleDisplay
    contact_name: str | None
    contact_email: str | None
    contact_phone: str | None
    designation: str | None
    company_name: str | None
    business_type: str | None
    address: str | None
    district: str | None
    city: str | None
    country: str | None
    business_phone: str | None
    website: str | None
    licence_number: str | None
    licence_registration_date: date | None
    licence_issue_date: date | None
    licence_expiry_date: date | None
    issuing_authority: str | None
    customs_station: str | None
    trade_licence_number: str | None
    etin_number: str | None
    bin_vat_number: str | None
    documents: list[DocumentOut]
    payment: PaymentOut | None
    completed_steps: list[int]
    can_pay: bool
    fee_amount: int
    fee_currency: str
    submitted_at: datetime | None
    resubmitted_at: datetime | None = None
    reviewed_at: datetime | None
    review_note: str | None
    required_documents: list[DocumentKindName] = Field(default_factory=list)
    review_sla_hours: int = 24
    changes_requested: ChangesRequestedOut | None = None

    @classmethod
    def build(
        cls,
        app: BusinessApplication,
        *,
        completed_steps: list[int],
        can_pay: bool,
        fee_amount: int,
        fee_currency: str,
        required_documents: list[str] | None = None,
        review_sla_hours: int = 24,
        changes_requested: ChangesRequestedOut | None = None,
    ) -> "ApplicationOut":
        latest = max(app.payments, key=lambda p: p.created_at, default=None)
        return cls(
            id=app.id,
            reference=app.reference,
            status=ApplicationStatus(app.status).value,
            account_type=role_display(app.account_type),
            contact_name=app.contact_name,
            contact_email=app.contact_email,
            contact_phone=app.contact_phone,
            designation=app.designation,
            company_name=app.company_name,
            business_type=app.business_type,
            address=app.address,
            district=app.district,
            city=app.city,
            country=app.country,
            business_phone=app.business_phone,
            website=app.website,
            licence_number=app.licence_number,
            licence_registration_date=app.licence_registration_date,
            licence_issue_date=app.licence_issue_date,
            licence_expiry_date=app.licence_expiry_date,
            issuing_authority=app.issuing_authority,
            customs_station=app.customs_station,
            trade_licence_number=app.trade_licence_number,
            etin_number=app.etin_number,
            bin_vat_number=app.bin_vat_number,
            documents=[DocumentOut.from_document(d) for d in app.documents],
            payment=PaymentOut.from_payment(latest) if latest else None,
            completed_steps=completed_steps,
            can_pay=can_pay,
            fee_amount=fee_amount,
            fee_currency=fee_currency,
            submitted_at=app.submitted_at,
            resubmitted_at=app.resubmitted_at,
            reviewed_at=app.reviewed_at,
            review_note=app.review_note,
            required_documents=required_documents or [],
            review_sla_hours=review_sla_hours,
            changes_requested=changes_requested,
        )


class AdminApplicationOut(ApplicationOut):
    user_id: uuid.UUID
    reviewed_by: uuid.UUID | None
    payments: list[PaymentOut]
    created_at: datetime
    updated_at: datetime
