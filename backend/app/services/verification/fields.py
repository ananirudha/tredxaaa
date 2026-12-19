"""Document identification and field extraction from document text.

Rule-based: labelled values ("Invoice No:", "Total Amount:", "Consignee:") are read from the
text, normalised for comparison and kept with the page they came from. A value that isn't
found is simply absent; nothing is inferred or invented.
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.models import TradeDocumentType as T

# ---- results ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Found:
    value: str  # as shown to the importer
    norm: Any  # comparable form
    page: int  # 1-based


@dataclass(frozen=True)
class Line:
    text: str
    page: int


def to_lines(pages: list[str]) -> list[Line]:
    lines = []
    for number, page in enumerate(pages, start=1):
        for raw in page.splitlines():
            text = " ".join(raw.split())
            if text:
                lines.append(Line(text, number))
    return lines


# ---- identification ---------------------------------------------------------------------

_TYPE_PATTERNS: dict[T, list[tuple[str, int]]] = {
    T.PROFORMA_INVOICE: [(r"PRO[\s\-]?FORMA\s+INVOICE", 10)],
    T.PURCHASE_ORDER: [(r"PURCHASE\s+ORDER", 10)],
    T.LETTER_OF_CREDIT: [
        (r"LETTER\s+OF\s+CREDIT", 10),
        (r"DOCUMENTARY\s+CREDIT", 10),
        (r"\bMT\s?700\b", 8),
        (r":40A:", 8),
        (r"\bIRREVOCABLE\b", 3),
    ],
    T.COMMERCIAL_INVOICE: [(r"COMMERCIAL\s+INVOICE", 10), (r"(?<!FORMA )\bINVOICE\b", 2)],
    T.PACKING_LIST: [(r"PACKING\s+LIST", 10), (r"PACKING\s+SLIP", 8)],
    T.BILL_OF_LADING: [
        (r"BILL\s+OF\s+LADING", 10),
        (r"SHIPPED\s+ON\s+BOARD", 4),
        (r"\bB/L\b", 3),
    ],
    T.CERTIFICATE_OF_ORIGIN: [(r"CERTIFICATE\s+OF\s+ORIGIN", 10)],
    T.INSURANCE_CERTIFICATE: [
        (r"INSURANCE\s+CERTIFICATE", 10),
        (r"CERTIFICATE\s+OF\s+INSURANCE", 10),
        (r"INSURANCE\s+POLICY", 10),
        (r"MARINE\s+(?:CARGO\s+)?INSURANCE", 8),
        (r"COVER\s+NOTE", 8),
    ],
    T.BIN_CERTIFICATE: [
        (r"BUSINESS\s+IDENTIFICATION\s+NUMBER", 10),
        (r"\bBIN\s+CERTIFICATE\b", 10),
        (r"VAT\s+REGISTRATION\s+CERTIFICATE", 10),
        (r"\bMUSHAK\b", 6),
    ],
    T.IMPORT_PERMIT: [
        (r"IMPORT\s+PERMIT", 10),
        (r"NO[\s\-]+OBJECTION\s+CERTIFICATE", 10),
        (r"IMPORT\s+REGISTRATION\s+CERTIFICATE", 10),
        (r"\bNOC\b", 4),
        (r"\bIRC\b", 3),
    ],
}
IDENTIFY_MIN_SCORE = 10
IDENTIFY_MARGIN = 4
TITLE_LINES = 8


def identify(lines: list[Line]) -> T | None:
    """The type whose title phrases the text contains, if one clearly leads."""
    body = "\n".join(line.text for line in lines).upper()
    head = "\n".join(line.text for line in lines[:TITLE_LINES]).upper()
    scores: Counter[T] = Counter()
    for kind, patterns in _TYPE_PATTERNS.items():
        for pattern, weight in patterns:
            if re.search(pattern, body):
                scores[kind] += weight
                if re.search(pattern, head):
                    scores[kind] += weight
    ranked = scores.most_common(2)
    if not ranked or ranked[0][1] < IDENTIFY_MIN_SCORE:
        return None
    if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < IDENTIFY_MARGIN:
        return None
    return ranked[0][0]


# ---- value parsers ------------------------------------------------------------------------

_SEP = re.compile(r"^[\s:#\-\u2013=.)(]*")
_CURRENCIES = ("USD", "EUR", "GBP", "CNY", "RMB", "INR", "JPY", "BDT", "AED", "SGD", "HKD")
_SYMBOLS = {"US$": "USD", "$": "USD", "€": "EUR", "£": "GBP", "¥": "CNY", "৳": "BDT", "TK": "BDT"}
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,3})?|\d+(?:\.\d{1,3})?"
_MONEY = re.compile(
    rf"(?:\b({'|'.join(_CURRENCIES)})\b|(US\$|\$|€|£|¥|৳|\bTK\b))?\.?\s*({_NUMBER})"
    rf"(?:\s*\b({'|'.join(_CURRENCIES)})\b)?",
    re.IGNORECASE,
)
_MONTHS = {
    m: i
    for i, m in enumerate(
        ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"),
        start=1,
    )
}
_REF = re.compile(r"\b([A-Z0-9][A-Z0-9\-/.]{2,39})", re.IGNORECASE)
_WEIGHT_UNITS = {
    "KG": Decimal(1),
    "KGS": Decimal(1),
    "KILOGRAM": Decimal(1),
    "KILOGRAMS": Decimal(1),
    "MT": Decimal(1000),
    "TON": Decimal(1000),
    "TONS": Decimal(1000),
    "TONNE": Decimal(1000),
    "TONNES": Decimal(1000),
    "LB": Decimal("0.45359237"),
    "LBS": Decimal("0.45359237"),
}
_COUNT_UNITS = {
    "PCS": "PCS",
    "PC": "PCS",
    "PIECES": "PCS",
    "NOS": "PCS",
    "UNITS": "UNITS",
    "UNIT": "UNITS",
    "SETS": "SETS",
    "SET": "SETS",
    "CARTONS": "CARTONS",
    "CTNS": "CARTONS",
    "BALES": "BALES",
    "BAGS": "BAGS",
    "ROLLS": "ROLLS",
    "DOZ": "DOZEN",
    "DOZEN": "DOZEN",
    "PALLETS": "PALLETS",
    "DRUMS": "DRUMS",
    "BOXES": "BOXES",
    "METERS": "M",
    "METRES": "M",
    "YARDS": "YDS",
    "YDS": "YDS",
    "LITRES": "L",
    "LITERS": "L",
}
_UNIT_RE = "|".join(sorted([*_WEIGHT_UNITS, *_COUNT_UNITS], key=len, reverse=True))
_QUANTITY = re.compile(rf"({_NUMBER})\s*({_UNIT_RE})\b", re.IGNORECASE)
_NAME_STOP = re.compile(
    r"\s(?:ADDRESS|ADD:|TEL\b|TEL:|PHONE|FAX|E-?MAIL|DATE\b|INVOICE\b|BIN\b|VAT\b|"
    r"L/C\b|TIN\b|CONTACT|ATTN)",
    re.IGNORECASE,
)
_COMPANY_WORDS = {
    "LTD",
    "LIMITED",
    "CO",
    "COMPANY",
    "INC",
    "LLC",
    "PVT",
    "PRIVATE",
    "CORP",
    "CORPORATION",
    "THE",
    "M/S",
    "MS",
    "AND",
    "&",
    "PLC",
    "GMBH",
    "SA",
    "BD",
}
_COUNTRIES = {
    "PRC": "CHINA",
    "P.R. CHINA": "CHINA",
    "P.R.CHINA": "CHINA",
    "PEOPLE'S REPUBLIC OF CHINA": "CHINA",
    "PEOPLES REPUBLIC OF CHINA": "CHINA",
    "USA": "UNITED STATES",
    "U.S.A.": "UNITED STATES",
    "UNITED STATES OF AMERICA": "UNITED STATES",
    "UK": "UNITED KINGDOM",
    "U.K.": "UNITED KINGDOM",
    "GREAT BRITAIN": "UNITED KINGDOM",
    "UAE": "UNITED ARAB EMIRATES",
    "TURKEY": "TURKIYE",
    "TÜRKIYE": "TURKIYE",
    "VIET NAM": "VIETNAM",
    "REPUBLIC OF KOREA": "SOUTH KOREA",
    "KOREA": "SOUTH KOREA",
}


def _decimal(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def _fmt(number: Decimal) -> str:
    return f"{number:,.2f}" if number != number.to_integral() else f"{number:,.0f}"


def parse_money(text: str, default_currency: str | None) -> tuple[str, Any] | None:
    """An amount with its currency. Amounts that name a currency win over bare numbers, and
    a number followed by a unit ("20 MT") is a quantity, never money."""
    explicit: list[tuple[str, Decimal]] = []
    bare: list[Decimal] = []
    for match in _MONEY.finditer(text):
        code, symbol, number, trailing = match.groups()
        amount = _decimal(number)
        if amount is None or amount <= 0:
            continue
        if re.match(rf"\s*(?:{_UNIT_RE})\b", text[match.end() :], re.IGNORECASE):
            continue
        currency = (code or trailing or "").upper() or _SYMBOLS.get((symbol or "").upper())
        if currency:
            explicit.append(("CNY" if currency == "RMB" else currency, amount))
        elif "," in number or "." in number:
            bare.append(amount)  # a bare integer is more likely a count or a reference
    if explicit:
        currency, amount = explicit[0]
    elif bare and default_currency:
        currency, amount = default_currency, bare[0]
    else:
        return None
    amount = amount.quantize(Decimal("0.01"))
    return f"{currency} {amount:,.2f}", (currency, amount)


def parse_date(text: str) -> tuple[str, Any] | None:
    upper = text.upper()
    patterns: list[tuple[str, Callable[[re.Match[str]], tuple[int, int, int]]]] = [
        (r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", lambda m: (int(m[1]), int(m[2]), int(m[3]))),
        (
            r"\b(\d{1,2})[\s\-./]*(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\.?"
            r"[\s\-./,]*(\d{4}|\d{2})\b",
            lambda m: (_year(m[3]), _MONTHS[m[2]], int(m[1])),
        ),
        (
            r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b",
            lambda m: (int(m[3]), _MONTHS[m[1]], int(m[2])),
        ),
        (r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})\b", _day_first),
    ]
    for pattern, build in patterns:
        match = re.search(pattern, upper)
        if not match:
            continue
        try:
            y, m, d = build(match)
            parsed = date(y, m, d)
        except (ValueError, KeyError):
            continue
        return parsed.strftime("%d %b %Y"), parsed
    return None


def _year(text: str) -> int:
    year = int(text)
    return year + 2000 if year < 100 else year


def _day_first(match: re.Match[str]) -> tuple[int, int, int]:
    first, second, year = int(match[1]), int(match[2]), _year(match[3])
    if second > 12 >= first:  # 03/25/2026 can only be month-first
        return year, first, second
    return year, second, first


def parse_reference(text: str) -> tuple[str, Any] | None:
    for match in _REF.finditer(text):
        value = match[1].rstrip(".-/")
        if any(ch.isdigit() for ch in value) and len(value) >= 3:
            return value, re.sub(r"[^A-Z0-9]", "", value.upper())
    return None


def parse_quantity(text: str) -> tuple[str, Any] | None:
    match = _QUANTITY.search(text)
    if not match:
        return None
    number = _decimal(match[1])
    unit = match[2].upper()
    if number is None or number <= 0:
        return None
    if unit in _WEIGHT_UNITS:
        return f"{_fmt(number)} {unit}", ("KG", number * _WEIGHT_UNITS[unit])
    canonical = _COUNT_UNITS[unit]
    return f"{_fmt(number)} {unit}", (canonical, number)


def parse_weight(text: str) -> tuple[str, Any] | None:
    found = parse_quantity(text)
    if found and found[1][0] == "KG":
        return found
    match = re.search(rf"({_NUMBER})", text)
    number = _decimal(match[1]) if match else None
    if number is None or number <= 0:
        return None
    return f"{_fmt(number)} KG", ("KG", number)  # weights without a unit are read as kg


def parse_count(text: str) -> tuple[str, Any] | None:
    match = re.search(r"\b(\d{1,3}(?:,\d{3})*|\d+)\b", text)
    if not match:
        return None
    number = int(match[1].replace(",", ""))
    return (str(number), number) if number > 0 else None


def parse_hs(text: str) -> tuple[str, Any] | None:
    match = re.search(r"\b(\d{4}(?:[.\s]?\d{2}){0,3})\b", text)
    if not match:
        return None
    digits = re.sub(r"\D", "", match[1])
    return (match[1], digits) if 4 <= len(digits) <= 10 else None


def parse_bin(text: str) -> tuple[str, Any] | None:
    for match in re.finditer(r"\b(\d[\d\s\-]{7,18}\d)\b", text):
        digits = re.sub(r"\D", "", match[1])
        if len(digits) in (9, 13):
            return digits, digits
    return None


def name_tokens(value: str) -> frozenset[str]:
    words = re.sub(r"[^A-Z0-9&/ ]", " ", value.upper()).split()
    return frozenset(w for w in words if w not in _COMPANY_WORDS and len(w) > 1)


def parse_name(text: str) -> tuple[str, Any] | None:
    value = _NAME_STOP.split(" " + text, maxsplit=1)[0].strip(" ,;:-")
    value = re.split(r"\s{2,}|,\s*(?=\d)", value)[0].strip(" ,;:-")
    if len(re.sub(r"[^A-Za-z]", "", value)) < 3 or re.search(r"\bORDER\b", value, re.I):
        return None  # "TO THE ORDER OF ..." names a bank's order, not a party
    value = value[:120]
    tokens = name_tokens(value)
    return (value, tokens) if tokens else None


def parse_country(text: str) -> tuple[str, Any] | None:
    found = parse_name(text)
    if found is None:
        return None
    upper = re.sub(r"\s+", " ", found[0].upper()).strip(" .")
    return found[0], _COUNTRIES.get(upper, upper)


def parse_place(text: str) -> tuple[str, Any] | None:
    found = parse_name(text)
    return (found[0], found[1]) if found else None


# ---- labels -------------------------------------------------------------------------------

NUM = r"(?:NO\b\.?|NUMBER|NUM\b\.?|#|REF\b\.?)"
_DATE_GENERIC = (
    r"(?<!EXPIRY )(?<!EXPIRATION )(?<!SHIPMENT )(?<!BOARD )(?<!BIRTH )"
    r"\bDATED?\b(?!\s+OF\s+(?:EXPIRY|EXPIRATION|SHIPMENT))"
)

DOC_NUMBER_LABELS: dict[T, list[str]] = {
    T.PROFORMA_INVOICE: [
        rf"PRO[\s\-]?FORMA\s+INVOICE\s*{NUM}",
        rf"\bP\.?\s?I\.?\s*{NUM}",
        rf"INVOICE\s*{NUM}",
    ],
    T.PURCHASE_ORDER: [rf"PURCHASE\s+ORDER\s*{NUM}", rf"\bP\.?\s?O\.?\s*{NUM}", rf"ORDER\s*{NUM}"],
    T.LETTER_OF_CREDIT: [
        rf"(?:DOCUMENTARY\s+)?CREDIT\s*{NUM}",
        rf"\bL/?C\s*{NUM}",
        rf"LETTER\s+OF\s+CREDIT\s*{NUM}",
        r":20:",
    ],
    T.COMMERCIAL_INVOICE: [rf"COMMERCIAL\s+INVOICE\s*{NUM}", rf"INVOICE\s*{NUM}"],
    T.PACKING_LIST: [rf"PACKING\s+LIST\s*{NUM}", rf"INVOICE\s*{NUM}"],
    T.BILL_OF_LADING: [rf"\bB/?L\s*{NUM}", rf"BILL\s+OF\s+LADING\s*{NUM}"],
    T.CERTIFICATE_OF_ORIGIN: [
        rf"CERTIFICATE\s*{NUM}",
        rf"REFERENCE\s*{NUM}",
        rf"\bC\.?O\.?\s*{NUM}",
    ],
    T.INSURANCE_CERTIFICATE: [
        rf"POLICY\s*{NUM}",
        rf"CERTIFICATE\s*{NUM}",
        rf"COVER\s+NOTE\s*{NUM}",
    ],
    T.IMPORT_PERMIT: [
        rf"(?:IMPORT\s+)?PERMIT\s*{NUM}",
        rf"\bNOC\s*{NUM}",
        rf"\bIRC\s*{NUM}",
        rf"CERTIFICATE\s*{NUM}",
    ],
}
IMPORTER_LABELS = [
    r"\bIMPORTER\b",
    r"\bBUYER\b",
    r"\bAPPLICANT\b",
    r"\bCONSIGNEE\b",
    r"\bPURCHASER\b",
    r"\bSOLD\s+TO\b",
    r"\bBILL\s+TO\b",
    r"\bNOTIFY\s+PARTY\b",
    r"NAME\s+OF\s+(?:THE\s+)?(?:BUSINESS|ENTITY|ORGANI[SZ]ATION|TAXPAYER|COMPANY|IMPORTER)",
    r"\bBUSINESS\s+NAME\b",
    r"\bTAXPAYER'?S?\s+NAME\b",
]
EXPORTER_LABELS = [
    r"\bEXPORTER\b",
    r"\bSELLER\b",
    r"\bBENEFICIARY\b",
    r"\bSHIPPER\b",
    r"\bSUPPLIER\b",
    r"\bVENDOR\b",
    r"\bCONSIGNOR\b",
]

LABELS: dict[str, list[str]] = {
    "doc_date": [
        r"INVOICE\s+DATE",
        r"DATE\s+OF\s+ISSUE",
        r"ISSUE\s+DATE",
        r"ORDER\s+DATE",
        _DATE_GENERIC,
    ],
    "lc_number": [
        rf"\bL/?C\s*{NUM}",
        rf"LETTER\s+OF\s+CREDIT\s*{NUM}",
        rf"(?:DOCUMENTARY\s+)?CREDIT\s*{NUM}",
    ],
    "amount": [
        r"TOTAL\s+INVOICE\s+(?:VALUE|AMOUNT)",
        r"TOTAL\s+(?:CFR|CIF|FOB|CNF|C&F)?\s*(?:VALUE|AMOUNT)",
        r"GRAND\s+TOTAL",
        r"INVOICE\s+(?:VALUE|AMOUNT)",
        r"CREDIT\s+AMOUNT",
        r"AMOUNT\s+OF\s+CREDIT",
        r":32B:",
        r"\bTOTAL\b",
        r"\bAMOUNT\b(?!\s+IN\s+WORDS)",
    ],
    "insured_amount": [
        r"SUM\s+INSURED",
        r"INSURED\s+(?:AMOUNT|VALUE)",
        r"AMOUNT\s+INSURED",
        r"INSURANCE\s+(?:AMOUNT|VALUE)",
    ],
    "quantity": [r"TOTAL\s+QUANTITY", r"TOTAL\s+QTY", r"\bQUANTITY\b", r"\bQTY\b"],
    "gross_weight": [r"(?:TOTAL\s+)?GROSS\s+WEIGHT", r"\bG\.?\s?W\.?\b"],
    "net_weight": [r"(?:TOTAL\s+)?NET\s+WEIGHT", r"\bN\.?\s?W\.?\b"],
    "packages": [
        r"(?:TOTAL\s+)?(?:NO\.?|NUMBER)\s+OF\s+(?:PACKAGES|CARTONS|PKGS)",
        r"TOTAL\s+(?:PACKAGES|CARTONS|PKGS)",
        r"\bPACKAGES\b",
    ],
    "hs_code": [r"\bH\.?\s?S\.?\s*(?:CODE|NO\.?|NUMBER)", r"\bHS\b"],
    "origin_country": [r"COUNTRY\s+OF\s+ORIGIN", r"ORIGIN\s+OF\s+GOODS", r"\bORIGIN\b"],
    "bin": [
        r"BUSINESS\s+IDENTIFICATION\s+(?:NUMBER|NO\.?)",
        rf"\bBIN\s*{NUM}?",
        rf"VAT\s+REG(?:ISTRATION)?\.?\s*{NUM}?",
    ],
    "port_of_loading": [r"PORT\s+OF\s+LOADING", r"LOADING\s+PORT", r":44E:"],
    "port_of_discharge": [
        r"PORT\s+OF\s+DISCHARGE",
        r"DISCHARGE\s+PORT",
        r"PORT\s+OF\s+DESTINATION",
        r":44F:",
    ],
    "expiry_date": [
        r"(?:DATE\s+OF\s+)?EXPIRY(?:\s+DATE)?",
        r"EXPIRATION\s+DATE",
        r"VALID\s+(?:UNTIL|UPTO|UP\s+TO|TILL)",
        r"EXPIRES?\s+ON",
    ],
    "shipment_date": [
        r"SHIPPED\s+ON\s+BOARD(?:\s+DATE)?",
        r"ON\s+BOARD\s+DATE",
        r"DATE\s+OF\s+SHIPMENT",
        r"SHIPMENT\s+DATE",
        r"\bB/?L\s+DATE",
    ],
    "latest_shipment": [r"LATEST\s+(?:DATE\s+OF\s+)?SHIPMENT", r":44C:"],
}

FIELD_LABELS = {
    "doc_number": "Document number",
    "doc_date": "Document date",
    "lc_number": "L/C number",
    "amount": "Total value",
    "insured_amount": "Insured amount",
    "quantity": "Quantity",
    "gross_weight": "Gross weight",
    "net_weight": "Net weight",
    "packages": "Number of packages",
    "hs_code": "HS code",
    "importer": "Importer",
    "exporter": "Exporter",
    "origin_country": "Country of origin",
    "bin": "BIN",
    "port_of_loading": "Port of loading",
    "port_of_discharge": "Port of discharge",
    "expiry_date": "Expiry date",
    "shipment_date": "Shipment (on board) date",
    "latest_shipment": "Latest shipment date",
}

# Per type: the fields read, and the ones a complete document must show.
FIELDS: dict[T, tuple[list[str], set[str]]] = {
    T.PROFORMA_INVOICE: (
        [
            "doc_number",
            "doc_date",
            "amount",
            "quantity",
            "hs_code",
            "importer",
            "exporter",
            "origin_country",
            "bin",
        ],
        {"doc_number", "doc_date", "amount", "importer", "exporter"},
    ),
    T.PURCHASE_ORDER: (
        ["doc_number", "doc_date", "amount", "quantity", "hs_code", "importer", "exporter"],
        {"doc_number", "doc_date", "amount"},
    ),
    T.LETTER_OF_CREDIT: (
        [
            "doc_number",
            "doc_date",
            "amount",
            "expiry_date",
            "latest_shipment",
            "importer",
            "exporter",
            "port_of_loading",
            "port_of_discharge",
            "hs_code",
            "bin",
        ],
        {"doc_number", "amount", "expiry_date", "importer", "exporter"},
    ),
    T.COMMERCIAL_INVOICE: (
        [
            "doc_number",
            "doc_date",
            "amount",
            "quantity",
            "importer",
            "exporter",
            "lc_number",
            "hs_code",
            "origin_country",
            "bin",
            "port_of_loading",
            "port_of_discharge",
            "gross_weight",
            "net_weight",
            "packages",
        ],
        {"doc_number", "doc_date", "amount", "quantity", "importer", "exporter"},
    ),
    T.PACKING_LIST: (
        [
            "doc_number",
            "doc_date",
            "quantity",
            "gross_weight",
            "net_weight",
            "packages",
            "importer",
            "exporter",
        ],
        {"gross_weight", "packages"},
    ),
    T.BILL_OF_LADING: (
        [
            "doc_number",
            "shipment_date",
            "exporter",
            "importer",
            "port_of_loading",
            "port_of_discharge",
            "gross_weight",
            "packages",
            "lc_number",
        ],
        {"doc_number", "exporter", "port_of_loading", "port_of_discharge"},
    ),
    T.CERTIFICATE_OF_ORIGIN: (
        ["doc_number", "doc_date", "origin_country", "exporter", "importer", "hs_code"],
        {"origin_country", "exporter"},
    ),
    T.INSURANCE_CERTIFICATE: (
        ["doc_number", "doc_date", "insured_amount", "lc_number"],
        {"doc_number", "insured_amount"},
    ),
    T.BIN_CERTIFICATE: (["bin", "importer"], {"bin", "importer"}),
    T.IMPORT_PERMIT: (
        ["doc_number", "doc_date", "importer", "expiry_date", "hs_code", "bin"],
        {"doc_number", "importer"},
    ),
    T.OTHER: ([], set()),
}

# Preferred labels for the parties, per type.
_PARTY_LABELS: dict[tuple[T, str], list[str]] = {
    (T.LETTER_OF_CREDIT, "importer"): [r"\bAPPLICANT\b", r":50:"],
    (T.LETTER_OF_CREDIT, "exporter"): [r"\bBENEFICIARY\b", r":59:"],
    (T.BILL_OF_LADING, "importer"): [r"\bCONSIGNEE\b", r"\bNOTIFY\s+PARTY\b"],
    (T.BILL_OF_LADING, "exporter"): [r"\bSHIPPER\b", r"\bCONSIGNOR\b"],
    (T.PURCHASE_ORDER, "importer"): [r"\bBUYER\b", r"\bPURCHASER\b", r"\bBILL\s+TO\b"],
    (T.PURCHASE_ORDER, "exporter"): [r"\bSUPPLIER\b", r"\bVENDOR\b", r"\bSELLER\b"],
}

PARSERS: dict[str, Callable[[str], tuple[str, Any] | None]] = {
    "doc_number": parse_reference,
    "lc_number": parse_reference,
    "doc_date": parse_date,
    "expiry_date": parse_date,
    "shipment_date": parse_date,
    "latest_shipment": parse_date,
    "quantity": parse_quantity,
    "gross_weight": parse_weight,
    "net_weight": parse_weight,
    "packages": parse_count,
    "hs_code": parse_hs,
    "importer": parse_name,
    "exporter": parse_name,
    "origin_country": parse_country,
    "bin": parse_bin,
    "port_of_loading": parse_place,
    "port_of_discharge": parse_place,
}


def _labelled(
    lines: list[Line], labels: list[str], parse: Callable[[str], tuple[str, Any] | None]
) -> Found | None:
    """The first label (in preference order) followed by a parseable value on its line, or
    on the next non-empty line when the label stands alone."""
    for label in labels:
        pattern = re.compile(label, re.IGNORECASE)
        for index, line in enumerate(lines):
            match = pattern.search(line.text)
            if not match:
                continue
            rest = _SEP.sub("", line.text[match.end() :])
            parsed = parse(rest) if rest else None
            if parsed is None and len(rest) < 3 and index + 1 < len(lines):
                following = lines[index + 1]
                parsed = parse(following.text)
                if parsed:
                    return Found(parsed[0], parsed[1], following.page)
            if parsed:
                return Found(parsed[0], parsed[1], line.page)
    return None


def dominant_currency(lines: list[Line]) -> str | None:
    counts = Counter(
        m.upper()
        for line in lines
        for m in re.findall(rf"\b({'|'.join(_CURRENCIES)})\b", line.text, re.IGNORECASE)
    )
    if not counts:
        return None
    code = counts.most_common(1)[0][0]
    return "CNY" if code == "RMB" else code


def extract(kind: T, lines: list[Line]) -> dict[str, Found]:
    keys, _ = FIELDS[kind]
    currency = dominant_currency(lines)
    found: dict[str, Found] = {}
    for key in keys:
        if key in ("amount", "insured_amount"):
            labels = LABELS[key]
            value = _labelled(lines, labels, lambda text: parse_money(text, currency))
        elif key == "doc_number":
            value = _labelled(lines, DOC_NUMBER_LABELS.get(kind, []), parse_reference)
        elif key in ("importer", "exporter"):
            preferred = _PARTY_LABELS.get((kind, key), [])
            generic = IMPORTER_LABELS if key == "importer" else EXPORTER_LABELS
            value = _labelled(lines, preferred + generic, parse_name)
        else:
            value = _labelled(lines, LABELS[key], PARSERS[key])
        if value is not None:
            found[key] = value
    if kind is T.LETTER_OF_CREDIT and "doc_number" in found:
        found["lc_number"] = found["doc_number"]
    return found
