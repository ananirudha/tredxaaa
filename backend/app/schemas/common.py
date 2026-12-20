"""Shared schema pieces. The role code <-> display-string mapping lives only here."""

from typing import Annotated, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from app.models.enums import (
    IMPORTER_DOCUMENT_TYPES,
    ClearanceDocumentType,
    ClearanceStage,
    ConversationKind,
    DocumentCategory,
    DocumentIssuer,
    DocumentKind,
    PortOfEntry,
    Role,
    ShipmentEventSource,
    ShipmentMilestone,
    TradeDocumentType,
)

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


# Trade labels, exactly as the importer and C&F screens show them.
TRADE_DOCUMENT_LABELS: dict[TradeDocumentType, str] = {
    TradeDocumentType.PROFORMA_INVOICE: "Proforma Invoice (PI)",
    TradeDocumentType.PURCHASE_ORDER: "Purchase Order (PO)",
    TradeDocumentType.LETTER_OF_CREDIT: "Letter of Credit (LC)",
    TradeDocumentType.COMMERCIAL_INVOICE: "Commercial Invoice",
    TradeDocumentType.PACKING_LIST: "Packing List",
    TradeDocumentType.BILL_OF_LADING: "Bill of Lading (B/L)",
    TradeDocumentType.CERTIFICATE_OF_ORIGIN: "Certificate of Origin (COO)",
    TradeDocumentType.INSURANCE_CERTIFICATE: "Insurance Certificate",
    TradeDocumentType.BIN_CERTIFICATE: "BIN Certificate",
    TradeDocumentType.IMPORT_PERMIT: "Import Permit / NOC",
    TradeDocumentType.OTHER: "Other",
    TradeDocumentType.SALES_CONTRACT: "Sales Contract",
    TradeDocumentType.LC_AMENDMENT: "LC Amendment",
    TradeDocumentType.LC_AMENDMENT_ADVICE: "LC Amendment Advice",
    TradeDocumentType.EXPORT_LC_ADVICE: "Export LC Advice",
    TradeDocumentType.BILL_NEGOTIATION_ADVICE: "Export Bill Negotiation / Collection Advice",
    TradeDocumentType.DISCREPANCY_NOTICE: "Discrepancy Notice",
    TradeDocumentType.PAYMENT_ADVICE: "Payment / Credit Advice",
    TradeDocumentType.OTHER_TRANSACTION: "Other transaction document",
    TradeDocumentType.EXP_FORM: "EXP Form",
    TradeDocumentType.EXP_FORM_BANK_CERTIFIED: "Bank-certified EXP Form",
    TradeDocumentType.BILL_OF_EXPORT: "Bill of Export / Shipping Bill",
    TradeDocumentType.AIRWAY_BILL: "Airway Bill (AWB)",
    TradeDocumentType.INSPECTION_CERTIFICATE: "Inspection / Quality Certificate",
    TradeDocumentType.PRODUCT_CERTIFICATE: "Product-specific certificate",
    TradeDocumentType.DESTINATION_CERTIFICATE: "Destination-specific certificate",
    TradeDocumentType.OTHER_SHIPMENT: "Other shipment document",
}

# The exporter's Document Center: each order has these two tabs, in this order.
EXPORTER_DOCUMENT_TYPES: dict[DocumentCategory, tuple[TradeDocumentType, ...]] = {
    DocumentCategory.TRANSACTION: (
        TradeDocumentType.PROFORMA_INVOICE,
        TradeDocumentType.SALES_CONTRACT,
        TradeDocumentType.COMMERCIAL_INVOICE,
        TradeDocumentType.PURCHASE_ORDER,
        TradeDocumentType.LETTER_OF_CREDIT,
        TradeDocumentType.LC_AMENDMENT,
        TradeDocumentType.LC_AMENDMENT_ADVICE,
        TradeDocumentType.EXPORT_LC_ADVICE,
        TradeDocumentType.BILL_NEGOTIATION_ADVICE,
        TradeDocumentType.DISCREPANCY_NOTICE,
        TradeDocumentType.PAYMENT_ADVICE,
        TradeDocumentType.OTHER_TRANSACTION,
    ),
    DocumentCategory.SHIPMENT: (
        TradeDocumentType.PACKING_LIST,
        TradeDocumentType.EXP_FORM,
        TradeDocumentType.EXP_FORM_BANK_CERTIFIED,
        TradeDocumentType.BILL_OF_EXPORT,
        TradeDocumentType.CERTIFICATE_OF_ORIGIN,
        TradeDocumentType.BILL_OF_LADING,
        TradeDocumentType.AIRWAY_BILL,
        TradeDocumentType.INSURANCE_CERTIFICATE,
        TradeDocumentType.INSPECTION_CERTIFICATE,
        TradeDocumentType.PRODUCT_CERTIFICATE,
        TradeDocumentType.DESTINATION_CERTIFICATE,
        TradeDocumentType.OTHER_SHIPMENT,
    ),
}
_TRANSACTION_TYPES = frozenset(EXPORTER_DOCUMENT_TYPES[DocumentCategory.TRANSACTION])
# Documents the importer or its bank normally issues: the exporter receives them by share
# and only uploads its own copy (the issuer is then recorded as the counterparty or bank).
ISSUED_BY_BUYER_SIDE = frozenset(
    {
        TradeDocumentType.PURCHASE_ORDER,
        TradeDocumentType.LETTER_OF_CREDIT,
        TradeDocumentType.LC_AMENDMENT,
    }
)


def document_category(kind: TradeDocumentType) -> DocumentCategory:
    return DocumentCategory.TRANSACTION if kind in _TRANSACTION_TYPES else DocumentCategory.SHIPMENT


DOCUMENT_CATEGORY_LABELS: dict[DocumentCategory, str] = {
    DocumentCategory.TRANSACTION: "Transaction Documents",
    DocumentCategory.SHIPMENT: "Shipment Documents",
}
DOCUMENT_ISSUER_LABELS: dict[DocumentIssuer, str] = {
    DocumentIssuer.SELF: "Issued by us",
    DocumentIssuer.COUNTERPARTY: "Issued by the trade partner",
    DocumentIssuer.BANK: "Issued by a bank",
    DocumentIssuer.AUTHORITY: "Issued by an authority",
    DocumentIssuer.OTHER: "Issued by another organization",
}
BUSINESS_DOCUMENT_LABELS: dict[DocumentKind, str] = {
    DocumentKind.LICENCE: "IRC / ERC / C&F licence",
    DocumentKind.TRADE_LICENCE: "Trade Licence",
    DocumentKind.ETIN: "TIN Certificate",
    DocumentKind.BIN: "BIN Certificate",
}
CLEARANCE_DOCUMENT_LABELS: dict[ClearanceDocumentType, str] = {
    ClearanceDocumentType.FINAL_BILL_OF_ENTRY: "Final Bill of Entry",
    ClearanceDocumentType.CUSTOMS_ASSESSMENT_NOTICE: "Customs Assessment Notice",
    ClearanceDocumentType.DUTY_PAYMENT_CHALLAN: "Duty/Tax Payment Challan",
    ClearanceDocumentType.INSPECTION_REPORT: "Inspection Report",
    ClearanceDocumentType.CUSTOMS_RELEASE_ORDER: "Customs Release Order",
    ClearanceDocumentType.PORT_GATE_PASS: "Port Gate Pass",
    ClearanceDocumentType.OTHER_SUPPORTING: "Other supporting document",
}
CLEARANCE_STAGE_LABELS: dict[ClearanceStage, str] = {
    ClearanceStage.BOE_SUBMITTED: "Bill of Entry submitted to Customs",
    ClearanceStage.ASSESSMENT_RECEIVED: "Customs assessment received",
    ClearanceStage.DUTIES_PAID: "Duties and taxes paid",
    ClearanceStage.PHYSICAL_INSPECTION: "Physical inspection",
    ClearanceStage.RELEASE_ORDER_ISSUED: "Customs release order issued",
    ClearanceStage.GATE_PASS_ISSUED: "Port gate pass issued",
}
PORT_LABELS: dict[PortOfEntry, str] = {
    PortOfEntry.CHATTOGRAM: "Chattogram",
    PortOfEntry.MONGLA: "Mongla",
    PortOfEntry.BENAPOLE: "Benapole",
    PortOfEntry.DHAKA_ICD: "Dhaka ICD",
    PortOfEntry.HSIA: "Hazrat Shahjalal Airport",
    PortOfEntry.PANGAON: "Pangaon",
    PortOfEntry.OTHER: "Other",
}

SHIPMENT_MILESTONE_LABELS: dict[ShipmentMilestone, str] = {
    ShipmentMilestone.BOOKED: "Shipment booked",
    ShipmentMilestone.DEPARTED: "Departed port of loading",
    ShipmentMilestone.IN_TRANSIT: "In transit",
    ShipmentMilestone.ARRIVED_AT_PORT: "Arrived at port of discharge",
    ShipmentMilestone.CUSTOMS_CLEARANCE: "Customs clearance",
    ShipmentMilestone.RELEASED: "Released from port",
    ShipmentMilestone.DELIVERED: "Delivery received",
    ShipmentMilestone.OTHER: "Other update",
}
SHIPMENT_SOURCE_LABELS: dict[ShipmentEventSource, str] = {
    ShipmentEventSource.IMPORTER: "Reported by the importer",
    ShipmentEventSource.EXPORTER: "Reported by the exporter",
    ShipmentEventSource.CNF_AGENT: "Reported by the C&F agent",
    ShipmentEventSource.OFFICIAL: "Official tracking source",
}
# Exact wording required for clearance stages shown on the importer's shipment timeline.
CLEARANCE_REPORTED_BY_AGENT = "Reported by your C&F agent"
NO_TRACKING_SOURCE = "No official tracking source connected."
CONVERSATION_KIND_LABELS: dict[ConversationKind, str] = {
    ConversationKind.DIRECT: "Direct conversation",
    ConversationKind.IMPORT_REQUEST: "Import request",
    ConversationKind.ASSIGNMENT: "C&F assignment",
    ConversationKind.TRADE_REQUEST: "Trade request",
}


def _reverse[K](labels: dict[K, str]) -> dict[str, K]:
    return {label.lower(): code for code, label in labels.items()}


_TRADE_DOCUMENT_BY_LABEL = _reverse(TRADE_DOCUMENT_LABELS)
_CLEARANCE_DOCUMENT_BY_LABEL = _reverse(CLEARANCE_DOCUMENT_LABELS)
_STAGE_BY_LABEL = _reverse(CLEARANCE_STAGE_LABELS)
_PORT_BY_LABEL = _reverse(PORT_LABELS)
_MILESTONE_BY_LABEL = _reverse(SHIPMENT_MILESTONE_LABELS)


def parse_label[K](value: str, labels: dict[str, K], codes: type[K]) -> K | None:
    """Accept the display label (any case) or the code."""
    text = value.strip()
    if text.lower() in labels:
        return labels[text.lower()]
    try:
        return codes(text.upper())  # type: ignore[call-arg]
    except ValueError:
        return None


def trade_document_type(value: str) -> TradeDocumentType | None:
    """A type the importer's Document Center offers."""
    kind = parse_label(value, _TRADE_DOCUMENT_BY_LABEL, TradeDocumentType)
    return kind if kind in IMPORTER_DOCUMENT_TYPES else None


def exporter_document_type(value: str) -> TradeDocumentType | None:
    kind = parse_label(value, _TRADE_DOCUMENT_BY_LABEL, TradeDocumentType)
    return (
        kind
        if kind is not None and any(kind in types for types in EXPORTER_DOCUMENT_TYPES.values())
        else None
    )


def clearance_document_type(value: str) -> ClearanceDocumentType | None:
    return parse_label(value, _CLEARANCE_DOCUMENT_BY_LABEL, ClearanceDocumentType)


def clearance_stage(value: str) -> ClearanceStage | None:
    return parse_label(value, _STAGE_BY_LABEL, ClearanceStage)


def port_of_entry(value: str) -> PortOfEntry | None:
    return parse_label(value, _PORT_BY_LABEL, PortOfEntry)


def shipment_milestone(value: str) -> ShipmentMilestone | None:
    return parse_label(value, _MILESTONE_BY_LABEL, ShipmentMilestone)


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
