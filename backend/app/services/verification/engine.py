"""Tradexa's built-in verification of one import request's documents.

For every document: read its text (PDF text layer / OCR), identify the document type,
extract its fields, check that the fields a complete document must show are present, then
compare the fields that several documents share (values, quantities, weights, parties, L/C
number, HS code, origin, BIN, ports, dates) and apply a few trade rules.

Statuses:
  Verified        the type matches, every required field was found and no check failed
  Issues Found    a mismatch, a wrong document type or a failed rule
  Pending Review  text or required fields couldn't be read, the type couldn't be
                  identified, or the document is "Other": a person has to look at it

This is a consistency check of the documents against each other. It does not prove that a
document is authentic, and it is not a Customs decision.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.models import TradeDocumentType as T
from app.models import VerificationResult
from app.schemas.common import TRADE_DOCUMENT_LABELS
from app.services.verification import fields as F
from app.services.verification import gemini
from app.services.verification.text import DocumentText, extract_text

ENGINE_NAME = "tradexa-local-1"

# Which document is taken as the reference when two disagree and neither has a majority.
PRIORITY = [
    T.LETTER_OF_CREDIT,
    T.PROFORMA_INVOICE,
    T.PURCHASE_ORDER,
    T.COMMERCIAL_INVOICE,
    T.PACKING_LIST,
    T.BILL_OF_LADING,
    T.CERTIFICATE_OF_ORIGIN,
    T.INSURANCE_CERTIFICATE,
    T.BIN_CERTIFICATE,
    T.IMPORT_PERMIT,
]


@dataclass
class DocInput:
    key: str  # caller's id for the document
    kind: T
    filename: str
    data: bytes
    content_type: str


@dataclass
class DocResult:
    status: VerificationResult
    identified_type: str | None
    issues: list[dict[str, Any]]
    extracted: dict[str, dict[str, Any]]
    notes: list[str]


@dataclass
class _Doc:
    input: DocInput
    text: DocumentText
    identified: T | None = None
    fields: dict[str, F.Found] = field(default_factory=dict)
    issues: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    comparisons: int = 0
    comparable: bool = False
    read_by_ai: bool = False  # Gemini read the file (no PDF text or OCR needed)

    @property
    def kind(self) -> T:
        return self.input.kind

    @property
    def label(self) -> str:
        return f"{TRADE_DOCUMENT_LABELS[self.kind]} ({self.input.filename})"

    def add_issue(
        self,
        kind: str,
        key: str,
        field_label: str,
        explanation: str,
        extracted: str | None = None,
        expected: str | None = None,
        source: str | None = None,
        page: int | None = None,
    ) -> None:
        issue_id = f"{kind}-{key}"
        if any(i["id"] == issue_id for i in self.issues):
            return
        self.issues.append(
            {
                "id": issue_id,
                "kind": kind,
                "field": field_label,
                "extractedValue": extracted,
                "expectedValue": expected,
                "explanation": explanation,
                "sourceDocument": source,
                "page": page,
            }
        )


def _priority(kind: T) -> int:
    return PRIORITY.index(kind) if kind in PRIORITY else len(PRIORITY)


# ---- comparisons ---------------------------------------------------------------------------


def _same_money(a: Any, b: Any) -> bool:
    return bool(a[0] == b[0] and abs(a[1] - b[1]) <= Decimal("0.01"))


def _same_quantity(a: Any, b: Any) -> bool:
    if a[0] != b[0]:
        return False
    tolerance = Decimal("0.005") * max(a[1], b[1])  # 0.5 % for rounding of weights
    return bool(abs(a[1] - b[1]) <= max(tolerance, Decimal("0.001")))


def _same_names(a: frozenset[str], b: frozenset[str]) -> bool:
    if not a or not b:
        return False
    if a <= b or b <= a:
        return True
    return len(a & b) / len(a | b) >= 0.6


def _same_hs(a: str, b: str) -> bool:
    digits = 6 if len(a) >= 6 and len(b) >= 6 else 4
    return a[:digits] == b[:digits]


def _equal(a: Any, b: Any) -> bool:
    return bool(a == b)


@dataclass(frozen=True)
class Comparison:
    key: str
    label: str
    types: frozenset[T]
    same: Callable[[Any, Any], bool]
    # Values whose first element differs (units, currencies) aren't compared with each other.
    dimension: Callable[[Any], Any] | None = None


COMPARISONS = [
    Comparison(
        "amount",
        "Total value",
        frozenset({T.PROFORMA_INVOICE, T.PURCHASE_ORDER, T.COMMERCIAL_INVOICE}),
        _same_money,
    ),
    Comparison(
        "lc_number",
        "L/C number",
        frozenset(
            {T.LETTER_OF_CREDIT, T.COMMERCIAL_INVOICE, T.BILL_OF_LADING, T.INSURANCE_CERTIFICATE}
        ),
        _equal,
    ),
    Comparison(
        "quantity",
        "Quantity",
        frozenset({T.PROFORMA_INVOICE, T.PURCHASE_ORDER, T.COMMERCIAL_INVOICE, T.PACKING_LIST}),
        _same_quantity,
        dimension=lambda v: v[0],
    ),
    Comparison(
        "gross_weight",
        "Gross weight",
        frozenset({T.PACKING_LIST, T.BILL_OF_LADING, T.COMMERCIAL_INVOICE}),
        _same_quantity,
    ),
    Comparison(
        "net_weight",
        "Net weight",
        frozenset({T.PACKING_LIST, T.COMMERCIAL_INVOICE}),
        _same_quantity,
    ),
    Comparison(
        "packages",
        "Number of packages",
        frozenset({T.PACKING_LIST, T.BILL_OF_LADING, T.COMMERCIAL_INVOICE}),
        _equal,
    ),
    Comparison(
        "hs_code",
        "HS code",
        frozenset(
            {
                T.PROFORMA_INVOICE,
                T.PURCHASE_ORDER,
                T.LETTER_OF_CREDIT,
                T.COMMERCIAL_INVOICE,
                T.CERTIFICATE_OF_ORIGIN,
                T.IMPORT_PERMIT,
            }
        ),
        _same_hs,
    ),
    Comparison(
        "importer",
        "Importer",
        frozenset(
            {
                T.PROFORMA_INVOICE,
                T.PURCHASE_ORDER,
                T.LETTER_OF_CREDIT,
                T.COMMERCIAL_INVOICE,
                T.PACKING_LIST,
                T.BILL_OF_LADING,
                T.CERTIFICATE_OF_ORIGIN,
                T.BIN_CERTIFICATE,
                T.IMPORT_PERMIT,
            }
        ),
        _same_names,
    ),
    Comparison(
        "exporter",
        "Exporter",
        frozenset(
            {
                T.PROFORMA_INVOICE,
                T.PURCHASE_ORDER,
                T.LETTER_OF_CREDIT,
                T.COMMERCIAL_INVOICE,
                T.PACKING_LIST,
                T.BILL_OF_LADING,
                T.CERTIFICATE_OF_ORIGIN,
            }
        ),
        _same_names,
    ),
    Comparison(
        "origin_country",
        "Country of origin",
        frozenset({T.PROFORMA_INVOICE, T.COMMERCIAL_INVOICE, T.CERTIFICATE_OF_ORIGIN}),
        _equal,
    ),
    Comparison(
        "bin",
        "BIN",
        frozenset(
            {
                T.BIN_CERTIFICATE,
                T.PROFORMA_INVOICE,
                T.LETTER_OF_CREDIT,
                T.COMMERCIAL_INVOICE,
                T.IMPORT_PERMIT,
            }
        ),
        _equal,
    ),
    Comparison(
        "port_of_loading",
        "Port of loading",
        frozenset({T.LETTER_OF_CREDIT, T.COMMERCIAL_INVOICE, T.BILL_OF_LADING}),
        _same_names,
    ),
    Comparison(
        "port_of_discharge",
        "Port of discharge",
        frozenset({T.LETTER_OF_CREDIT, T.COMMERCIAL_INVOICE, T.BILL_OF_LADING}),
        _same_names,
    ),
]


def _compare(docs: list[_Doc], comparison: Comparison) -> None:
    values = [
        (doc, doc.fields[comparison.key])
        for doc in docs
        if doc.kind in comparison.types and comparison.key in doc.fields
    ]
    if comparison.dimension is not None and values:
        # Compare within the unit most documents use (kg with kg, pieces with pieces).
        dims = [comparison.dimension(found.norm) for _, found in values]
        common = max(set(dims), key=lambda d: (dims.count(d), d == "KG"))
        values = [(d, f) for d, f in values if comparison.dimension(f.norm) == common]
    if len(values) < 2:
        return
    groups: list[list[tuple[_Doc, F.Found]]] = []
    for item in values:
        for group in groups:
            if comparison.same(group[0][1].norm, item[1].norm):
                group.append(item)
                break
        else:
            groups.append([item])
    reference = max(groups, key=lambda g: (len(g), -min(_priority(d.kind) for d, _ in g)))
    ref_doc, ref_found = min(reference, key=lambda item: _priority(item[0].kind))
    majority = len(reference) > 1
    for group in groups:
        for doc, found in group:
            doc.comparisons += 1
            if group is reference:
                continue
            basis = (
                f"{len(reference)} other documents show {ref_found.value}."
                if majority
                else f"Tradexa can't tell which value is right, so the {ref_doc.label} is used "
                "as the reference."
            )
            doc.add_issue(
                "mismatch",
                comparison.key,
                comparison.label,
                f"The {comparison.label.lower()} on this document ({found.value}) doesn't match "
                f"the {ref_doc.label} ({ref_found.value}). {basis}",
                extracted=found.value,
                expected=ref_found.value,
                source=f"{ref_doc.label}, page {ref_found.page}",
                page=found.page,
            )


def _rules(docs: list[_Doc], today: date) -> None:
    def first(kind: T, key: str) -> tuple[_Doc, F.Found] | None:
        for doc in docs:
            if doc.kind is kind and key in doc.fields:
                return doc, doc.fields[key]
        return None

    lc_amount = first(T.LETTER_OF_CREDIT, "amount")
    lc_expiry = first(T.LETTER_OF_CREDIT, "expiry_date")
    lc_latest = first(T.LETTER_OF_CREDIT, "latest_shipment")
    for doc in docs:
        amount = doc.fields.get("amount")
        if doc.kind is T.COMMERCIAL_INVOICE and amount and lc_amount:
            lc_doc, lc = lc_amount
            doc.comparisons += 1
            if amount.norm[0] == lc.norm[0] and amount.norm[1] > lc.norm[1]:
                doc.add_issue(
                    "rule",
                    "lc_limit",
                    "Invoice value exceeds L/C amount",
                    f"The invoice value ({amount.value}) is higher than the amount of the "
                    f"letter of credit ({lc.value}). Banks normally refuse documents above the "
                    "credit amount.",
                    extracted=amount.value,
                    expected=f"At most {lc.value}",
                    source=f"{lc_doc.label}, page {lc.page}",
                    page=amount.page,
                )
        insured = doc.fields.get("insured_amount")
        if doc.kind is T.INSURANCE_CERTIFICATE and insured:
            invoice = first(T.COMMERCIAL_INVOICE, "amount")
            if invoice:
                inv_doc, inv = invoice
                doc.comparisons += 1
                if insured.norm[0] == inv.norm[0] and insured.norm[1] < inv.norm[1]:
                    doc.add_issue(
                        "rule",
                        "insurance_cover",
                        "Insured amount below invoice value",
                        f"The insured amount ({insured.value}) is lower than the invoice value "
                        f"({inv.value}), so the goods are under-insured. Cover is usually at "
                        "least 110 % of the invoice value.",
                        extracted=insured.value,
                        expected=f"At least {inv.value}",
                        source=f"{inv_doc.label}, page {inv.page}",
                        page=insured.page,
                    )
        shipped = doc.fields.get("shipment_date")
        if doc.kind is T.BILL_OF_LADING and shipped:
            for limit, what in ((lc_latest, "latest shipment date"), (lc_expiry, "expiry date")):
                if limit is None:
                    continue
                lc_doc, lc = limit
                doc.comparisons += 1
                if shipped.norm > lc.norm:
                    doc.add_issue(
                        "rule",
                        f"shipped_after_{what.split()[0]}",
                        "Shipment date",
                        f"The goods were shipped on {shipped.value}, after the L/C {what} "
                        f"({lc.value}).",
                        extracted=shipped.value,
                        expected=f"On or before {lc.value}",
                        source=f"{lc_doc.label}, page {lc.page}",
                        page=shipped.page,
                    )
        expiry = doc.fields.get("expiry_date")
        if doc.kind in (T.LETTER_OF_CREDIT, T.IMPORT_PERMIT) and expiry and expiry.norm < today:
            doc.add_issue(
                "rule",
                "expired",
                "Expiry date",
                f"This {TRADE_DOCUMENT_LABELS[doc.kind]} expired on {expiry.value}.",
                extracted=expiry.value,
                page=expiry.page,
            )


# ---- the run ---------------------------------------------------------------------------------


def _read_with_gemini(item: DocInput) -> tuple[gemini.GeminiRead | None, str | None]:
    if not gemini.enabled() or item.kind is T.OTHER or item.kind not in F.FIELDS:
        return None, None
    try:
        return gemini.read_document(item.data, item.content_type, item.kind), None
    except gemini.GeminiError as exc:
        return None, f"Gemini AI couldn't read this file ({exc}), so the built-in reader was used."


def _prepare(item: DocInput) -> _Doc:
    ai, ai_note = _read_with_gemini(item)
    if ai is not None:
        doc = _Doc(item, DocumentText(), read_by_ai=True)
        doc.notes.append(f"Fields read by Gemini AI ({ai.model}).")
    else:
        doc = _Doc(item, extract_text(item.data, item.content_type))
        if ai_note:
            doc.notes.append(ai_note)
        doc.notes.extend(doc.text.notes)
    if item.kind is T.OTHER:
        doc.notes.append("Documents of type Other aren't checked automatically.")
        return doc
    if ai is None and not doc.text.readable:
        doc.notes.append(
            "Information couldn't be reliably extracted from this file, so it needs a person "
            "to review it."
        )
        return doc
    lines = F.to_lines(doc.text.pages) if ai is None else []
    doc.identified = ai.identified if ai is not None else F.identify(lines)
    selected = TRADE_DOCUMENT_LABELS[item.kind]
    if doc.identified is None:
        doc.notes.append(f"The text doesn't clearly identify the document as a {selected}.")
    elif doc.identified is not item.kind:
        found = TRADE_DOCUMENT_LABELS[doc.identified]
        doc.add_issue(
            "type",
            "document_type",
            "Document type",
            f"This file was uploaded as a {selected}, but its text reads as a {found}. "
            "Upload it under the right type, or upload the correct document.",
            extracted=found,
            expected=selected,
            page=1,
        )
        return doc  # its fields would be read with the wrong labels
    doc.fields = ai.fields if ai is not None else F.extract(item.kind, lines)
    doc.comparable = True
    _, required = F.FIELDS[item.kind]
    for key in sorted(required - doc.fields.keys()):
        name = F.FIELD_LABELS[key]
        doc.add_issue(
            "missing",
            key,
            name,
            f"Tradexa couldn't find the {name.lower()} in this {selected}. Check that the "
            "document shows it clearly; a scan may need to be uploaded again at better "
            "quality.",
        )
    return doc


def _status(doc: _Doc) -> VerificationResult:
    if any(i["kind"] in ("mismatch", "type", "rule") for i in doc.issues):
        return VerificationResult.ISSUES_FOUND
    if (
        doc.kind is T.OTHER
        or not (doc.read_by_ai or doc.text.readable)
        or doc.identified is None
        or any(i["kind"] == "missing" for i in doc.issues)
    ):
        return VerificationResult.PENDING_REVIEW
    return VerificationResult.VERIFIED


def verify(items: list[DocInput], targets: set[str], today: date) -> dict[str, DocResult]:
    """Checks every document in `items` against the others; returns results for `targets`."""
    docs = [_prepare(item) for item in items]
    comparable = [doc for doc in docs if doc.comparable]
    for comparison in COMPARISONS:
        _compare(comparable, comparison)
    _rules(comparable, today)
    results: dict[str, DocResult] = {}
    for doc in docs:
        if doc.input.key not in targets:
            continue
        status = _status(doc)
        notes = list(doc.notes)
        if doc.comparable:
            _, required = F.FIELDS[doc.kind]
            notes.append(
                f"Checks run: document type, {len(required)} required field(s), "
                f"{doc.comparisons} cross-document comparison(s)."
            )
            if doc.comparisons == 0 and status is VerificationResult.VERIFIED:
                notes.append("No other uploaded document shares fields with this one.")
        methods = sorted(doc.text.methods)
        if methods:
            readable = {"pdf_text": "PDF text", "ocr": "OCR"}
            notes.append("Text read with " + " and ".join(readable[m] for m in methods) + ".")
        results[doc.input.key] = DocResult(
            status=status,
            identified_type=TRADE_DOCUMENT_LABELS[doc.identified] if doc.identified else None,
            issues=doc.issues,
            extracted={
                key: {"label": F.FIELD_LABELS[key], "value": found.value, "page": found.page}
                for key, found in doc.fields.items()
            },
            notes=notes,
        )
    return results


def suggestion_for(issue: dict[str, Any], document_label: str) -> dict[str, str] | None:
    """A correction only when another document shows the value; otherwise none."""
    if issue.get("kind") != "mismatch":
        return None
    original, suggested = issue.get("extractedValue"), issue.get("expectedValue")
    source = issue.get("sourceDocument")
    if not original or not suggested or not source:
        return None
    return {
        "originalValue": original,
        "suggestedValue": suggested,
        "explanation": (
            f"{source} shows {suggested}. If that value is right, the {document_label} should "
            f"read {suggested} instead of {original}. Confirming records the correction in the "
            "verification history; your uploaded file is not changed, so ask the issuer for a "
            "corrected document if the bank or Customs needs one."
        ),
    }
