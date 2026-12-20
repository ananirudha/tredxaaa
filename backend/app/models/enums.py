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


class AccountStatus(enum.StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DEACTIVATED = "DEACTIVATED"


class ApplicationStatus(enum.StrEnum):
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"


# Statuses in which the applicant may edit their application.
EDITABLE_APPLICATION_STATUSES = frozenset(
    {ApplicationStatus.DRAFT, ApplicationStatus.CHANGES_REQUESTED}
)


class ReviewDecision(enum.StrEnum):
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    RESUBMITTED = "RESUBMITTED"


class AuditOutcome(enum.StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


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


class PaymentPurpose(enum.StrEnum):
    REGISTRATION = "REGISTRATION"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    RENEWAL = "RENEWAL"
    HUMAN_CHECK = "HUMAN_CHECK"


class AiJobKind(enum.StrEnum):
    DOCUMENT_VERIFICATION = "DOCUMENT_VERIFICATION"
    CORRECTION_SUGGEST = "CORRECTION_SUGGEST"
    CORRECTION_CONFIRM = "CORRECTION_CONFIRM"
    HUMAN_REVIEW_QUOTE = "HUMAN_REVIEW_QUOTE"
    HUMAN_REVIEW_REQUEST = "HUMAN_REVIEW_REQUEST"
    HUMAN_REVIEW_STATUS = "HUMAN_REVIEW_STATUS"
    BILL_OF_ENTRY_DRAFT = "BILL_OF_ENTRY_DRAFT"


class AiJobStatus(enum.StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"


class ImportRequestStatus(enum.StrEnum):
    OPEN = "OPEN"
    IN_CLEARANCE = "IN_CLEARANCE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class PortOfEntry(enum.StrEnum):
    CHATTOGRAM = "CHATTOGRAM"
    MONGLA = "MONGLA"
    BENAPOLE = "BENAPOLE"
    DHAKA_ICD = "DHAKA_ICD"
    HSIA = "HSIA"
    PANGAON = "PANGAON"
    OTHER = "OTHER"


class ExporterLinkStatus(enum.StrEnum):
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    DECLINED = "DECLINED"


class TradeDocumentType(enum.StrEnum):
    PROFORMA_INVOICE = "PROFORMA_INVOICE"
    PURCHASE_ORDER = "PURCHASE_ORDER"
    LETTER_OF_CREDIT = "LETTER_OF_CREDIT"
    COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE"
    PACKING_LIST = "PACKING_LIST"
    BILL_OF_LADING = "BILL_OF_LADING"
    CERTIFICATE_OF_ORIGIN = "CERTIFICATE_OF_ORIGIN"
    INSURANCE_CERTIFICATE = "INSURANCE_CERTIFICATE"
    BIN_CERTIFICATE = "BIN_CERTIFICATE"
    IMPORT_PERMIT = "IMPORT_PERMIT"
    OTHER = "OTHER"
    # Exporter Document Center (transaction documents)
    SALES_CONTRACT = "SALES_CONTRACT"
    LC_AMENDMENT = "LC_AMENDMENT"
    LC_AMENDMENT_ADVICE = "LC_AMENDMENT_ADVICE"
    EXPORT_LC_ADVICE = "EXPORT_LC_ADVICE"
    BILL_NEGOTIATION_ADVICE = "BILL_NEGOTIATION_ADVICE"
    DISCREPANCY_NOTICE = "DISCREPANCY_NOTICE"
    PAYMENT_ADVICE = "PAYMENT_ADVICE"
    OTHER_TRANSACTION = "OTHER_TRANSACTION"
    # Exporter Document Center (shipment documents)
    EXP_FORM = "EXP_FORM"
    EXP_FORM_BANK_CERTIFIED = "EXP_FORM_BANK_CERTIFIED"
    BILL_OF_EXPORT = "BILL_OF_EXPORT"
    AIRWAY_BILL = "AIRWAY_BILL"
    INSPECTION_CERTIFICATE = "INSPECTION_CERTIFICATE"
    PRODUCT_CERTIFICATE = "PRODUCT_CERTIFICATE"
    DESTINATION_CERTIFICATE = "DESTINATION_CERTIFICATE"
    OTHER_SHIPMENT = "OTHER_SHIPMENT"


# The types the importer's Document Center offers (unchanged by the exporter types above).
IMPORTER_DOCUMENT_TYPES: tuple[TradeDocumentType, ...] = (
    TradeDocumentType.PROFORMA_INVOICE,
    TradeDocumentType.PURCHASE_ORDER,
    TradeDocumentType.LETTER_OF_CREDIT,
    TradeDocumentType.COMMERCIAL_INVOICE,
    TradeDocumentType.PACKING_LIST,
    TradeDocumentType.BILL_OF_LADING,
    TradeDocumentType.CERTIFICATE_OF_ORIGIN,
    TradeDocumentType.INSURANCE_CERTIFICATE,
    TradeDocumentType.BIN_CERTIFICATE,
    TradeDocumentType.IMPORT_PERMIT,
    TradeDocumentType.OTHER,
)


class DocumentParty(enum.StrEnum):
    """Whose Document Center a trade document belongs to. The other party never sees it
    unless it is explicitly shared."""

    IMPORTER = "IMPORTER"
    EXPORTER = "EXPORTER"


class DocumentCategory(enum.StrEnum):
    TRANSACTION = "TRANSACTION"
    SHIPMENT = "SHIPMENT"


class DocumentIssuer(enum.StrEnum):
    """Who originally issued a document; the uploader is recorded separately."""

    SELF = "SELF"
    COUNTERPARTY = "COUNTERPARTY"
    BANK = "BANK"
    AUTHORITY = "AUTHORITY"
    OTHER = "OTHER"


class VerificationResult(enum.StrEnum):
    PROCESSING = "PROCESSING"
    VERIFIED = "VERIFIED"
    ISSUES_FOUND = "ISSUES_FOUND"
    PENDING_REVIEW = "PENDING_REVIEW"
    FAILED = "FAILED"


class HumanReviewStatus(enum.StrEnum):
    AWAITING_PAYMENT = "AWAITING_PAYMENT"
    ASSIGNED = "ASSIGNED"
    IN_REVIEW = "IN_REVIEW"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class HumanCheckStatus(enum.StrEnum):
    """Administrator-managed manual document checking by a C&F professional."""

    SUBMITTED = "SUBMITTED"  # created; payment not confirmed yet
    AWAITING_ASSIGNMENT = "AWAITING_ASSIGNMENT"
    ASSIGNED = "ASSIGNED"
    UNDER_REVIEW = "UNDER_REVIEW"
    SUBMITTED_TO_ADMIN = "SUBMITTED_TO_ADMIN"
    REVISION_REQUIRED = "REVISION_REQUIRED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"  # payment failed


OPEN_HUMAN_CHECK_STATUSES = frozenset(
    set(HumanCheckStatus) - {HumanCheckStatus.COMPLETED, HumanCheckStatus.CANCELLED}
)


class HumanCheckAssignmentStatus(enum.StrEnum):
    ACTIVE = "ACTIVE"  # the agent is working on it (or waiting for the admin's decision)
    COMPLETED = "COMPLETED"  # the administrator accepted the corrected file
    CANCELLED = "CANCELLED"  # the administrator withdrew it


class HumanCheckReturnDecision(enum.StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REVISION_REQUESTED = "REVISION_REQUESTED"


class AssignmentStatus(enum.StrEnum):
    AWAITING_ACCEPTANCE = "AWAITING_ACCEPTANCE"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


ACTIVE_ASSIGNMENT_STATUSES = frozenset(
    {AssignmentStatus.AWAITING_ACCEPTANCE, AssignmentStatus.ACCEPTED, AssignmentStatus.COMPLETED}
)


class DraftKind(enum.StrEnum):
    AI_DRAFT = "AI_DRAFT"
    MANUAL_DRAFT = "MANUAL_DRAFT"
    AGENT_REVISION = "AGENT_REVISION"
    FINALIZED = "FINALIZED"


class ClearanceDocumentType(enum.StrEnum):
    FINAL_BILL_OF_ENTRY = "FINAL_BILL_OF_ENTRY"
    CUSTOMS_ASSESSMENT_NOTICE = "CUSTOMS_ASSESSMENT_NOTICE"
    DUTY_PAYMENT_CHALLAN = "DUTY_PAYMENT_CHALLAN"
    INSPECTION_REPORT = "INSPECTION_REPORT"
    CUSTOMS_RELEASE_ORDER = "CUSTOMS_RELEASE_ORDER"
    PORT_GATE_PASS = "PORT_GATE_PASS"  # noqa: S105 - a document name, not a secret
    OTHER_SUPPORTING = "OTHER_SUPPORTING"


class ClearanceStage(enum.StrEnum):
    BOE_SUBMITTED = "BOE_SUBMITTED"
    ASSESSMENT_RECEIVED = "ASSESSMENT_RECEIVED"
    DUTIES_PAID = "DUTIES_PAID"
    PHYSICAL_INSPECTION = "PHYSICAL_INSPECTION"
    RELEASE_ORDER_ISSUED = "RELEASE_ORDER_ISSUED"
    GATE_PASS_ISSUED = "GATE_PASS_ISSUED"  # noqa: S105 - a stage name, not a secret


# The document each stage records, and whether it may be left out (CLEARANCE_STAGES).
STAGE_DOCUMENTS: dict[ClearanceStage, tuple[ClearanceDocumentType, bool]] = {
    ClearanceStage.BOE_SUBMITTED: (ClearanceDocumentType.FINAL_BILL_OF_ENTRY, False),
    ClearanceStage.ASSESSMENT_RECEIVED: (ClearanceDocumentType.CUSTOMS_ASSESSMENT_NOTICE, False),
    ClearanceStage.DUTIES_PAID: (ClearanceDocumentType.DUTY_PAYMENT_CHALLAN, False),
    ClearanceStage.PHYSICAL_INSPECTION: (ClearanceDocumentType.INSPECTION_REPORT, True),
    ClearanceStage.RELEASE_ORDER_ISSUED: (ClearanceDocumentType.CUSTOMS_RELEASE_ORDER, False),
    ClearanceStage.GATE_PASS_ISSUED: (ClearanceDocumentType.PORT_GATE_PASS, False),
}


class ComplaintCategory(enum.StrEnum):
    SERVICE_ISSUE = "SERVICE_ISSUE"
    DOCUMENT_ISSUE = "DOCUMENT_ISSUE"
    PAYMENT_ISSUE = "PAYMENT_ISSUE"
    REVIEW_REPORT = "REVIEW_REPORT"
    FRAUD_SUSPICION = "FRAUD_SUSPICION"
    OTHER = "OTHER"


class ComplaintStatus(enum.StrEnum):
    OPEN = "OPEN"
    IN_REVIEW = "IN_REVIEW"
    RESOLVED = "RESOLVED"
    DISMISSED = "DISMISSED"


class ShipmentMilestone(enum.StrEnum):
    BOOKED = "BOOKED"
    DEPARTED = "DEPARTED"
    IN_TRANSIT = "IN_TRANSIT"
    ARRIVED_AT_PORT = "ARRIVED_AT_PORT"
    CUSTOMS_CLEARANCE = "CUSTOMS_CLEARANCE"
    RELEASED = "RELEASED"
    DELIVERED = "DELIVERED"
    OTHER = "OTHER"


class ShipmentEventSource(enum.StrEnum):
    IMPORTER = "IMPORTER"
    EXPORTER = "EXPORTER"
    CNF_AGENT = "CNF_AGENT"
    # Reserved for a future authorized carrier or Customs integration; never set by a user.
    OFFICIAL = "OFFICIAL"


class ConversationKind(enum.StrEnum):
    DIRECT = "DIRECT"
    IMPORT_REQUEST = "IMPORT_REQUEST"
    ASSIGNMENT = "ASSIGNMENT"
    # Negotiation before an order exists; becomes IMPORT_REQUEST when the request is accepted.
    TRADE_REQUEST = "TRADE_REQUEST"


class MessageKind(enum.StrEnum):
    TEXT = "TEXT"
    SYSTEM = "SYSTEM"
    # Reserved: there is no terms/quotation table yet, so the API refuses this kind.
    TERMS_PROPOSED = "TERMS_PROPOSED"
    FILE = "FILE"


class AttachmentKind(enum.StrEnum):
    UPLOAD = "UPLOAD"
    DOCUMENT = "DOCUMENT"


class ProductStatus(enum.StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"
    # "Deleted" while trade requests still reference it: hidden, never discoverable.
    ARCHIVED = "ARCHIVED"


class TradeRequestStatus(enum.StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class ShareStatus(enum.StrEnum):
    SHARED = "SHARED"
    DOWNLOADED = "DOWNLOADED"
    REVOKED = "REVOKED"


class DocumentReviewStatus(enum.StrEnum):
    """A C&F agent's review of one document version."""

    REVIEWED = "REVIEWED"
    CORRECTION_REQUIRED = "CORRECTION_REQUIRED"
    PENDING_INFORMATION = "PENDING_INFORMATION"


class VerificationRunStatus(enum.StrEnum):
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class SubmissionPurpose(enum.StrEnum):
    RENEWAL = "RENEWAL"
    REVERIFICATION = "REVERIFICATION"


class SubmissionStatus(enum.StrEnum):
    REQUESTED = "REQUESTED"  # a re-verification asked for by an administrator
    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


OPEN_SUBMISSION_STATUSES = frozenset(
    {
        SubmissionStatus.REQUESTED,
        SubmissionStatus.DRAFT,
        SubmissionStatus.SUBMITTED,
        SubmissionStatus.UNDER_REVIEW,
    }
)
