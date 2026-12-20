"""Tradexa's built-in Bill of Entry drafter, used when no external AI service is configured.

Each Bill of Entry field is read from the documents most likely to carry it: the importer's
documents and the exporter documents shared with the C&F agent, run through the same
rule-based extractor as document verification. When no document shows a value, the order,
shipment or business profile on record is used and named as the source. Nothing is invented:
a field found nowhere is left empty and listed as missing information, and documents that
disagree are listed as inconsistencies for the agent to resolve.

The result has the same shape as the external service's response, so it goes through
client.parse_bill_of_entry like any other draft.
"""

import re
from dataclasses import dataclass
from typing import Any

from app.models import TradeDocumentType as T
from app.services.trade_constants import BOE_FIELDS
from app.services.verification.engine import DocResult

CI, PI, PO, LC = T.COMMERCIAL_INVOICE, T.PROFORMA_INVOICE, T.PURCHASE_ORDER, T.LETTER_OF_CREDIT
PL, BL, CO = T.PACKING_LIST, T.BILL_OF_LADING, T.CERTIFICATE_OF_ORIGIN
INS, BIN, IP = T.INSURANCE_CERTIFICATE, T.BIN_CERTIFICATE, T.IMPORT_PERMIT

# Bill of Entry key -> (document kind, extracted field), most authoritative first.
SOURCES: dict[str, list[tuple[T, str]]] = {
    "importerName": [
        (CI, "importer"),
        (PI, "importer"),
        (LC, "importer"),
        (BL, "importer"),
        (PL, "importer"),
        (PO, "importer"),
    ],
    "importerBin": [(BIN, "bin"), (CI, "bin"), (PI, "bin")],
    "exporterName": [
        (CI, "exporter"),
        (PI, "exporter"),
        (LC, "exporter"),
        (BL, "exporter"),
        (PL, "exporter"),
        (CO, "exporter"),
        (PO, "exporter"),
    ],
    "portOfLoading": [(BL, "port_of_loading"), (LC, "port_of_loading"), (CI, "port_of_loading")],
    "countryOfOrigin": [(CO, "origin_country"), (CI, "origin_country"), (PI, "origin_country")],
    "billOfLadingNumber": [(BL, "doc_number")],
    "billOfLadingDate": [(BL, "shipment_date"), (BL, "doc_date")],
    "lcNumber": [(LC, "doc_number"), (CI, "lc_number"), (BL, "lc_number"), (INS, "lc_number")],
    "lcDate": [(LC, "doc_date")],
    "invoiceNumber": [(CI, "doc_number")],
    "invoiceDate": [(CI, "doc_date")],
    "invoiceValue": [(CI, "amount")],
    "insurance": [(INS, "insured_amount")],
    "importPermitNumber": [(IP, "doc_number")],
    "hsCode": [(CI, "hs_code"), (PI, "hs_code"), (PL, "hs_code"), (PO, "hs_code")],
    "quantity": [(CI, "quantity"), (PL, "quantity"), (PI, "quantity"), (PO, "quantity")],
    "packages": [(PL, "packages"), (BL, "packages"), (CI, "packages")],
    "grossWeight": [(PL, "gross_weight"), (BL, "gross_weight"), (CI, "gross_weight")],
    "netWeight": [(PL, "net_weight"), (CI, "net_weight")],
}
# Fields whose values must agree across documents; names and places vary in spelling too
# much to compare as text, and the verification checks already compare them by tokens.
COMPARED = {
    "invoiceValue",
    "hsCode",
    "quantity",
    "grossWeight",
    "netWeight",
    "packages",
    "lcNumber",
    "billOfLadingNumber",
    "countryOfOrigin",
}
_CURRENCY = re.compile(r"\b([A-Z]{3})\b")


@dataclass(frozen=True)
class SourceDoc:
    version_id: str
    kind: T  # the document kind the extractor read it as
    label: str  # e.g. "Commercial Invoice (exporter)"


@dataclass(frozen=True)
class Fallback:
    value: str
    source: str  # e.g. "Order record"


def _norm(value: str) -> str:
    return re.sub(r"[^0-9a-z.]", "", value.lower()).rstrip(".")


def build(
    docs: list[SourceDoc], results: dict[str, DocResult], fallbacks: dict[str, Fallback]
) -> dict[str, Any]:
    labels = {f["key"]: f["label"] for f in BOE_FIELDS}
    fields: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    inconsistencies: list[dict[str, Any]] = []
    for definition in BOE_FIELDS:
        key = definition["key"]
        found: list[dict[str, Any]] = []
        for kind, extracted_key in SOURCES.get(key, []):
            for doc in docs:
                result = results.get(doc.version_id)
                item = result.extracted.get(extracted_key) if result and doc.kind is kind else None
                if item and isinstance(item.get("value"), str) and item["value"].strip():
                    found.append(
                        {
                            "document": doc.label,
                            "value": item["value"].strip(),
                            "page": item.get("page"),
                        }
                    )
        if found:
            first = found[0]
            fields.append(
                {
                    "key": key,
                    "value": first["value"],
                    "sourceDocument": first["document"],
                    "page": first["page"],
                }
            )
            distinct = {_norm(v["value"]) for v in found}
            if key in COMPARED and len(distinct) > 1:
                inconsistencies.append(
                    {
                        "field": labels[key],
                        "explanation": f"The documents show different values for {labels[key]}. "
                        f"The draft uses the {first['document']}; confirm the correct value.",
                        "values": found,
                    }
                )
        elif key in fallbacks:
            fields.append(
                {"key": key, "value": fallbacks[key].value, "sourceDocument": fallbacks[key].source}
            )
    by_key = {f["key"]: f for f in fields}
    # The invoice currency is part of the invoice value as printed (e.g. "USD 12,500.00").
    if "currency" not in by_key and "invoiceValue" in by_key:
        match = _CURRENCY.search(by_key["invoiceValue"]["value"])
        if match:
            by_key["currency"] = {
                "key": "currency",
                "value": match.group(1),
                "sourceDocument": by_key["invoiceValue"]["sourceDocument"],
                "page": by_key["invoiceValue"].get("page"),
            }
            fields.append(by_key["currency"])
    for definition in BOE_FIELDS:
        if definition["key"] not in by_key:
            missing.append(
                {
                    "field": definition["label"],
                    "explanation": f"{definition['label']} wasn't found in the documents or on the "
                    "order record. Enter it before submission.",
                }
            )
    return {
        "fields": fields,
        "missingInformation": missing,
        "inconsistencies": inconsistencies,
        "draftId": None,
    }
