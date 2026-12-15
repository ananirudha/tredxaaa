"""Cross-document checks. Pure functions: no database, no AI.

Each check compares one field between two documents of a shipment (or a document and the shipment
record) and returns PASS, NEEDS_REVIEW or MISMATCH with the values and pages it compared. A check is
skipped when either side is missing the value: absence is not evidence of a match.

The rules are a starting point written for Bangladesh sea imports. They are not a legal or customs
determination, and every result says which values were compared so a person can judge it.
"""

import difflib
import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime

PASS = "PASS"
NEEDS_REVIEW = "NEEDS_REVIEW"
MISMATCH = "MISMATCH"


@dataclass
class FieldValue:
    value: str
    page: int | None = None
    quote: str | None = None


@dataclass
class DocInput:
    document_id: str
    version_id: str
    type_code: str
    type_name: str
    fields: dict[str, FieldValue]


@dataclass
class Evidence:
    source: str  # "document" or "shipment"
    label: str
    value: str
    page: int | None = None
    quote: str | None = None
    document_id: str | None = None
    version_id: str | None = None
    field_key: str | None = None


@dataclass
class Finding:
    check_code: str
    field_label: str
    severity: str
    title: str
    message: str
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def document_ids(self) -> list[str]:
        return [e.document_id for e in self.evidence if e.document_id]

    def fingerprint(self) -> str:
        """Identifies 'the same finding' across runs, so an acknowledgement survives re-runs."""
        parts = [self.check_code] + sorted(f"{e.version_id}:{e.value}" for e in self.evidence)
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


# ---------- normalising ----------

_COMPANY_SUFFIXES = {
    "LTD",
    "LIMITED",
    "CO",
    "COMPANY",
    "INC",
    "CORP",
    "CORPORATION",
    "PVT",
    "PRIVATE",
    "LLC",
    "PLC",
    "GMBH",
    "SA",
    "AG",
    "BV",
    "THE",
    "AND",
    "M/S",
    "MS",
    "INTERNATIONAL",
    "INTL",
    "TRADING",
    "INDUSTRIES",
}
_PORT_ALIASES = {"CHITTAGONG": "CHATTOGRAM", "CTG": "CHATTOGRAM", "BENAPOLE": "BENAPOLE", "DACCA": "DHAKA"}
_PORT_WORDS = {"PORT", "OF", "SEAPORT", "SEA", "HARBOUR", "HARBOR", "TERMINAL", "ANY", "CHINESE", "INDIAN"}
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1
    )
}
_WEIGHT_TO_KG = {
    "KG": 1.0,
    "KGS": 1.0,
    "KILOGRAM": 1.0,
    "KILOGRAMS": 1.0,
    "KILO": 1.0,
    "KILOS": 1.0,
    "MT": 1000.0,
    "MTS": 1000.0,
    "TON": 1000.0,
    "TONS": 1000.0,
    "TONNE": 1000.0,
    "TONNES": 1000.0,
    "G": 0.001,
    "GRAM": 0.001,
    "GRAMS": 0.001,
    "LB": 0.45359237,
    "LBS": 0.45359237,
}
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?|\.\d+")


def fmt(number: float) -> str:
    """1500.0 -> '1,500'; 12.5 -> '12.5'."""
    text = f"{number:,.2f}".rstrip("0").rstrip(".")
    return text or "0"


def norm_ref(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def parse_number(value: str) -> float | None:
    match = _NUMBER.search(value.replace(" ", ""))
    if not match:
        return None
    raw = match.group(0)
    # "1.234,56" style (comma decimal) is rare on English-language trade documents; treat commas as thousands.
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def parse_quantity(value: str, unit_hint: str | None = None) -> tuple[float, str] | None:
    """Returns (amount, unit). Weights are converted to KG; other units are kept as written."""
    amount = parse_number(value)
    if amount is None:
        return None
    words = re.findall(r"[A-Za-z]+", value.upper()) or re.findall(r"[A-Za-z]+", (unit_hint or "").upper())
    unit = next((w for w in words if w in _WEIGHT_TO_KG), None)
    if unit is not None:
        return amount * _WEIGHT_TO_KG[unit], "KG"
    other = next((w for w in words if len(w) > 1), None)
    return amount, (other.rstrip("S") if other else "")


def norm_name(value: str) -> str:
    first = re.split(r"[\n,;]", value, maxsplit=1)[0]
    first = re.sub(r"\bM\s*/\s*S\b\.?", " ", first.upper())
    tokens = [t for t in re.findall(r"[A-Z0-9&]+", first.upper()) if t not in _COMPANY_SUFFIXES]
    return " ".join(tokens)


def norm_port(value: str) -> str:
    first = re.split(r"[,(/]", value, maxsplit=1)[0]
    tokens = [_PORT_ALIASES.get(t, t) for t in re.findall(r"[A-Z]+", first.upper())]
    return " ".join(t for t in tokens if t not in _PORT_WORDS)


def parse_date(value: str) -> date | None:
    text = value.strip().upper().replace(",", " ")
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(text.split()[0], fmt).date()
        except (ValueError, IndexError):
            pass
    match = re.search(r"(\d{1,2})[\s\-]*([A-Z]{3})[A-Z]*[\s\-]*(\d{2,4})", text)
    if match and match.group(2) in _MONTHS:
        year = int(match.group(3))
        year += 2000 if year < 100 else 0
        try:
            return date(year, _MONTHS[match.group(2)], int(match.group(1)))
        except ValueError:
            return None
    match = re.search(r"([A-Z]{3})[A-Z]*\s+(\d{1,2})\s+(\d{4})", text)
    if match and match.group(1) in _MONTHS:
        try:
            return date(int(match.group(3)), _MONTHS[match.group(1)], int(match.group(2)))
        except ValueError:
            return None
    return None


def containers(value: str) -> set[str]:
    return set(re.findall(r"[A-Z]{4}\d{7}", value.upper().replace(" ", "")))


# ---------- comparators: (a, b, context) -> (severity, message) or None to skip ----------

Comparator = Callable[[str, str, dict], tuple[str, str] | None]


def cmp_ref(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    if not norm_ref(a) or not norm_ref(b):
        return None
    if norm_ref(a) == norm_ref(b):
        return PASS, "The references match."
    return MISMATCH, "The references are different."


def cmp_quantity(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    qa = parse_quantity(a, ctx.get("unit_a"))
    qb = parse_quantity(b, ctx.get("unit_b"))
    if qa is None or qb is None:
        return None
    (va, ua), (vb, ub) = qa, qb
    if ua and ub and ua != ub:
        return (
            NEEDS_REVIEW,
            "The quantities use different units, so they could not be compared automatically.",
        )
    tolerance = max(abs(va), abs(vb)) * 0.005
    if abs(va - vb) <= tolerance:
        return PASS, "The quantities match."
    unit = f" {(ua or ub).lower()}" if (ua or ub) else ""
    return MISMATCH, f"The quantities differ by {fmt(abs(va - vb))}{unit}."


def cmp_count(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    na, nb = parse_number(a), parse_number(b)
    if na is None or nb is None:
        return None
    if na == nb:
        return PASS, "The counts match."
    return MISMATCH, f"The counts differ ({na:,.0f} and {nb:,.0f})."


def cmp_amount_equal(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    na, nb = parse_number(a), parse_number(b)
    if na is None or nb is None:
        return None
    if abs(na - nb) <= 0.01:
        return PASS, "The amounts match."
    return ctx.get("fail", MISMATCH), f"The amounts differ by {fmt(abs(na - nb))}."


def cmp_amount_within(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    """a must not exceed b (for example an invoice against its letter of credit)."""
    na, nb = parse_number(a), parse_number(b)
    if na is None or nb is None:
        return None
    if na <= nb + 0.01:
        return PASS, "The amount is within the limit."
    return MISMATCH, f"The amount is {fmt(na - nb)} over the limit."


def cmp_amount_covers(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    """b should be at least a (for example insured amount against invoice value)."""
    na, nb = parse_number(a), parse_number(b)
    if na is None or nb is None:
        return None
    if nb + 0.01 >= na:
        return PASS, "The cover is at least the invoice value."
    return NEEDS_REVIEW, f"The cover is {fmt(na - nb)} less than the invoice value."


def cmp_name(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    na, nb = norm_name(a), norm_name(b)
    if not na or not nb:
        return None
    if na == nb:
        return PASS, "The names match."
    ta, tb = set(na.split()), set(nb.split())
    if ta <= tb or tb <= ta:
        return PASS, "The names match (one is a shorter form of the other)."
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    if ratio >= 0.85:
        return NEEDS_REVIEW, "The names are similar but not identical. Check the spelling."
    return ctx.get("fail", MISMATCH), "The names are different."


def cmp_port(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    pa, pb = norm_port(a), norm_port(b)
    if not pa or not pb:
        return None
    if pa == pb or set(pa.split()) <= set(pb.split()) or set(pb.split()) <= set(pa.split()):
        return PASS, "The ports match."
    # Port names have many spellings; a difference needs a person's eye rather than a hard failure.
    return NEEDS_REVIEW, "The ports are named differently. Check they are the same port."


def cmp_date_not_after(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    da, db = parse_date(a), parse_date(b)
    if da is None or db is None:
        return None
    if da <= db:
        return PASS, "The date is within the deadline."
    return MISMATCH, f"The date is {(da - db).days} day(s) after the deadline."


def cmp_containers(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    ca, cb = containers(a), containers(b)
    if not ca or not cb:
        return None
    if ca == cb:
        return PASS, "The container numbers match."
    missing = sorted(ca ^ cb)
    return MISMATCH, f"Container numbers differ: {', '.join(missing[:5])}."


def cmp_hs(a: str, b: str, ctx: dict) -> tuple[str, str] | None:
    codes_a = {re.sub(r"\D", "", c) for c in re.split(r"[;,\s]+", a) if re.sub(r"\D", "", c)}
    code_b = re.sub(r"\D", "", b)
    if not codes_a or len(code_b) < 4:
        return None
    if any(c[:4] == code_b[:4] and (len(c) < 6 or len(code_b) < 6 or c[:6] == code_b[:6]) for c in codes_a):
        return PASS, "The HS code matches the shipment."
    return NEEDS_REVIEW, "The HS code on the document is different from the shipment record."


# ---------- the checks ----------


@dataclass
class PairCheck:
    code: str
    type_a: str
    field_a: str
    type_b: str
    field_b: str
    title: str
    comparator: Comparator
    context: dict = field(default_factory=dict)


CI, PL, BL, LC = "COMMERCIAL_INVOICE", "PACKING_LIST", "BILL_OF_LADING", "LETTER_OF_CREDIT"
LCA, PI, INS = "LCA_FORM", "PROFORMA_INVOICE", "INSURANCE_COVER_NOTE"
REVIEW = {"fail": NEEDS_REVIEW}

PAIR_CHECKS: list[PairCheck] = [
    PairCheck(
        "ci_pl_quantity",
        CI,
        "total_quantity",
        PL,
        "total_quantity",
        "Quantity",
        cmp_quantity,
        {"unit_field": "quantity_unit"},
    ),
    PairCheck("ci_pl_seller", CI, "seller", PL, "seller", "Seller", cmp_name),
    PairCheck("ci_pl_buyer", CI, "buyer", PL, "buyer", "Buyer", cmp_name),
    PairCheck("ci_pl_lc", CI, "lc_number", PL, "lc_number", "LC number", cmp_ref),
    PairCheck("ci_bl_consignee", CI, "buyer", BL, "consignee", "Buyer and consignee", cmp_name, REVIEW),
    PairCheck("ci_bl_pol", CI, "port_of_loading", BL, "port_of_loading", "Port of loading", cmp_port),
    PairCheck("ci_bl_pod", CI, "port_of_discharge", BL, "port_of_discharge", "Port of discharge", cmp_port),
    PairCheck("ci_bl_lc", CI, "lc_number", BL, "lc_number", "LC number", cmp_ref),
    PairCheck("pl_bl_gross", PL, "gross_weight", BL, "gross_weight", "Gross weight", cmp_quantity),
    PairCheck("pl_bl_packages", PL, "package_count", BL, "package_count", "Number of packages", cmp_count),
    PairCheck(
        "pl_bl_containers",
        PL,
        "container_numbers",
        BL,
        "container_numbers",
        "Container numbers",
        cmp_containers,
    ),
    PairCheck("ci_lc_number", CI, "lc_number", LC, "lc_number", "LC number", cmp_ref),
    PairCheck("ci_lc_currency", CI, "currency", LC, "currency", "Currency", cmp_ref),
    PairCheck(
        "ci_lc_amount",
        CI,
        "total_amount",
        LC,
        "total_amount",
        "Invoice amount within LC amount",
        cmp_amount_within,
    ),
    PairCheck("ci_lc_beneficiary", CI, "seller", LC, "beneficiary", "Seller and LC beneficiary", cmp_name),
    PairCheck("ci_lc_applicant", CI, "buyer", LC, "applicant", "Buyer and LC applicant", cmp_name),
    PairCheck("ci_lc_incoterms", CI, "incoterms", LC, "incoterms", "Incoterms", cmp_ref),
    PairCheck("ci_lc_pol", CI, "port_of_loading", LC, "port_of_loading", "Port of loading", cmp_port),
    PairCheck("ci_lc_pod", CI, "port_of_discharge", LC, "port_of_discharge", "Port of discharge", cmp_port),
    PairCheck(
        "bl_lc_shipment_date",
        BL,
        "shipment_date",
        LC,
        "latest_shipment_date",
        "Shipped by the LC's latest shipment date",
        cmp_date_not_after,
    ),
    PairCheck("bl_lc_pol", BL, "port_of_loading", LC, "port_of_loading", "Port of loading", cmp_port),
    PairCheck(
        "ci_lca_amount",
        CI,
        "total_amount",
        LCA,
        "total_amount",
        "Invoice amount within LCA amount",
        cmp_amount_within,
    ),
    PairCheck("ci_lca_currency", CI, "currency", LCA, "currency", "Currency", cmp_ref),
    PairCheck(
        "ci_pi_amount",
        CI,
        "total_amount",
        PI,
        "total_amount",
        "Amount against proforma invoice",
        cmp_amount_equal,
        REVIEW,
    ),
    PairCheck("ci_pi_currency", CI, "currency", PI, "currency", "Currency", cmp_ref),
    PairCheck(
        "ci_ins_amount",
        CI,
        "total_amount",
        INS,
        "insured_amount",
        "Insurance covers invoice value",
        cmp_amount_covers,
    ),
]

# Checks against the shipment record the importer entered.
SHIPMENT_CHECKS: list[tuple[str, str, str, str, str, Comparator]] = [
    ("ci_shipment_hs", CI, "hs_codes", "hs_code", "HS code", cmp_hs),
    ("ci_shipment_pod", CI, "port_of_discharge", "port_of_discharge", "Port of discharge", cmp_port),
    ("bl_shipment_pod", BL, "port_of_discharge", "port_of_discharge", "Port of discharge", cmp_port),
]

SEVERITY_TITLES = {PASS: "match", NEEDS_REVIEW: "needs a check", MISMATCH: "mismatch"}


def _evidence(doc: DocInput, key: str) -> Evidence:
    fv = doc.fields[key]
    return Evidence(
        source="document",
        label=doc.type_name,
        value=fv.value,
        page=fv.page,
        quote=fv.quote,
        document_id=doc.document_id,
        version_id=doc.version_id,
        field_key=key,
    )


def run_checks(docs: list[DocInput], shipment: dict[str, str | None]) -> list[Finding]:
    by_type: dict[str, list[DocInput]] = {}
    for doc in docs:
        by_type.setdefault(doc.type_code, []).append(doc)
    findings: list[Finding] = []
    for check in PAIR_CHECKS:
        for a in by_type.get(check.type_a, []):
            for b in by_type.get(check.type_b, []):
                if check.field_a not in a.fields or check.field_b not in b.fields:
                    continue
                ctx = dict(check.context)
                unit_field = ctx.get("unit_field")
                if unit_field:
                    ctx["unit_a"] = a.fields[unit_field].value if unit_field in a.fields else None
                    ctx["unit_b"] = b.fields[unit_field].value if unit_field in b.fields else None
                outcome = check.comparator(a.fields[check.field_a].value, b.fields[check.field_b].value, ctx)
                if outcome is None:
                    continue
                severity, message = outcome
                findings.append(
                    Finding(
                        check_code=check.code,
                        field_label=check.title,
                        severity=severity,
                        title=f"{check.title} {SEVERITY_TITLES[severity]}",
                        message=message,
                        evidence=[_evidence(a, check.field_a), _evidence(b, check.field_b)],
                    )
                )
    for code, type_code, key, ship_field, title, comparator in SHIPMENT_CHECKS:
        expected = shipment.get(ship_field)
        if not expected:
            continue
        for doc in by_type.get(type_code, []):
            if key not in doc.fields:
                continue
            outcome = comparator(doc.fields[key].value, expected, {})
            if outcome is None:
                continue
            severity, message = outcome
            findings.append(
                Finding(
                    check_code=code,
                    field_label=title,
                    severity=severity,
                    title=f"{title} {SEVERITY_TITLES[severity]}",
                    message=message,
                    evidence=[
                        _evidence(doc, key),
                        Evidence(
                            source="shipment", label="Shipment record", value=expected, field_key=ship_field
                        ),
                    ],
                )
            )
    return findings
