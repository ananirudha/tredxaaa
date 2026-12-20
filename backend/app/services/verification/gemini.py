"""Google Gemini as the document reader for the built-in verification.

Gemini only *reads*: it says what kind of document a file is and copies the values of the
fields Tradexa asks for, with the page each one is on. Every value then goes through the same
parsers as the rule-based reader (``fields.PARSERS``), so the comparisons and trade rules in
``engine.py`` work exactly as before and never depend on what the model "thinks".

Synchronous on purpose: ``engine.verify`` runs in a worker thread.
"""

import json
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import structlog

from app.config import get_settings
from app.models import TradeDocumentType as T
from app.schemas.common import TRADE_DOCUMENT_LABELS
from app.services.verification import fields as F

log = structlog.get_logger(__name__)

# File types Gemini accepts inline.
SUPPORTED_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/webp"}
# Answers worth retrying: rate limited (free tier) or temporarily overloaded.
RETRY_STATUS = {429, 500, 503}
UNKNOWN = "Unknown"

# What each field means, so the model knows which value to copy.
FIELD_HINTS = {
    "doc_number": "the number of this document itself (invoice no., B/L no., L/C no., ...)",
    "doc_date": "the date this document was issued",
    "lc_number": "the letter of credit (L/C) number this document refers to",
    "amount": "the total value, with its 3-letter currency code, e.g. 'USD 12,000.00'",
    "insured_amount": "the sum insured, with its 3-letter currency code",
    "quantity": "the total quantity of goods with its unit, e.g. '20 MT' or '5,000 PCS'",
    "gross_weight": "the total gross weight with its unit, e.g. '20,400 KG'",
    "net_weight": "the total net weight with its unit",
    "packages": "the total number of packages/cartons with the word, e.g. '400 cartons'",
    "hs_code": "the HS code of the goods",
    "importer": "the company name of the importer / buyer / applicant / consignee",
    "exporter": "the company name of the exporter / seller / beneficiary / shipper",
    "origin_country": "the country of origin of the goods",
    "bin": "the importer's Business Identification Number (BIN)",
    "port_of_loading": "the port of loading",
    "port_of_discharge": "the port of discharge / destination",
    "expiry_date": "the expiry date",
    "shipment_date": "the shipped-on-board / shipment date",
    "latest_shipment": "the latest date of shipment allowed",
}

_TYPE_BY_LABEL = {label: kind for kind, label in TRADE_DOCUMENT_LABELS.items()}


class GeminiError(Exception):
    """Gemini couldn't read the file; the caller falls back to the rule-based reader."""


@dataclass
class GeminiRead:
    identified: T | None
    fields: dict[str, F.Found]
    model: str


def enabled() -> bool:
    key = get_settings().GEMINI_API_KEY
    return key is not None and bool(key.get_secret_value().strip())


@lru_cache
def _client(api_key: str, timeout_seconds: float) -> Any:
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
    )


def _schema(keys: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "document_type": {
                "type": "string",
                "enum": [*TRADE_DOCUMENT_LABELS.values(), UNKNOWN],
            },
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "enum": keys},
                        "value": {"type": "string"},
                        "page": {"type": "integer"},
                    },
                    "required": ["key", "value", "page"],
                },
            },
        },
        "required": ["document_type", "fields"],
    }


def _prompt(kind: T, keys: list[str]) -> str:
    wanted = "\n".join(f"- {key}: {FIELD_HINTS[key]}" for key in keys)
    return (
        "You read international trade documents for an import clearance check.\n"
        f"The user uploaded this file as a {TRADE_DOCUMENT_LABELS[kind]}.\n\n"
        "1. document_type: what the file actually is, judged from its own title and "
        f"content (not from what the user said). Use '{UNKNOWN}' if you can't tell.\n"
        "2. fields: for each of these keys, copy the value exactly as printed in the "
        "document, and the 1-based page number it is on:\n"
        f"{wanted}\n\n"
        "Rules: copy, never calculate, convert or guess. Leave a key out if the document "
        "doesn't clearly show it. Keep units and currency codes with the numbers. For "
        "company names give only the name, not the address."
    )


def _parse(key: str, value: str, currency: str | None) -> tuple[str, Any] | None:
    if key in ("amount", "insured_amount"):
        return F.parse_money(value, currency)
    return F.PARSERS[key](value)


def _to_found(kind: T, raw: list[dict[str, Any]]) -> dict[str, F.Found]:
    keys, _ = F.FIELDS[kind]
    # A money value printed without its code takes the code of another money value.
    currency = next(
        (
            parsed[1][0]
            for item in raw
            if item.get("key") in ("amount", "insured_amount")
            and (parsed := F.parse_money(str(item.get("value", "")), None))
        ),
        None,
    )
    found: dict[str, F.Found] = {}
    for item in raw:
        key, value = item.get("key"), str(item.get("value") or "").strip()
        if key not in keys or key in found or not value:
            continue
        parsed = _parse(key, value, currency)
        if parsed is None:
            continue  # unreadable values are dropped, exactly as in the rule-based reader
        page = item.get("page")
        found[key] = F.Found(
            parsed[0], parsed[1], page if isinstance(page, int) and page > 0 else 1
        )
    if kind is T.LETTER_OF_CREDIT and "doc_number" in found:
        found["lc_number"] = found["doc_number"]
    return found


# Models that ran out of quota or were overloaded, and until when (monotonic) to skip them.
_exhausted: dict[str, float] = {}
EXHAUSTED_SECONDS = 60


def models() -> list[str]:
    """The main model first, then the backup used when the main one's quota runs out."""
    settings = get_settings()
    names = [settings.GEMINI_MODEL, (settings.GEMINI_FALLBACK_MODEL or "").strip()]
    return list(dict.fromkeys(n for n in names if n))


def _call(
    client: Any, model: str, data: bytes, content_type: str, prompt: str, schema: dict[str, Any]
) -> str:
    from google.genai import types

    response = client.models.generate_content(
        model=model,
        contents=[types.Part.from_bytes(data=data, mime_type=content_type), prompt],
        config=types.GenerateContentConfig(
            temperature=0,
            response_mime_type="application/json",
            response_json_schema=schema,
        ),
    )
    return str(response.text or "")


def _generate(
    data: bytes, content_type: str, prompt: str, schema: dict[str, Any]
) -> tuple[str, str]:
    """Returns (answer, model used). When a model is out of quota or overloaded the next one
    is tried at once; only the last one waits and retries."""
    from google.genai import errors

    settings = get_settings()
    assert settings.GEMINI_API_KEY is not None  # noqa: S101 - checked by enabled()
    client = _client(settings.GEMINI_API_KEY.get_secret_value(), settings.GEMINI_TIMEOUT_SECONDS)
    names = models()
    now = time.monotonic()
    # Skip models that just ran out, unless every model did.
    available = [n for n in names if _exhausted.get(n, 0) <= now] or names[-1:]
    last_error: GeminiError | None = None
    for index, model in enumerate(available):
        is_last = index == len(available) - 1
        attempts = 1 + max(0, settings.GEMINI_MAX_RETRIES)
        for attempt in range(attempts):
            try:
                text = _call(client, model, data, content_type, prompt, schema)
                _exhausted.pop(model, None)
                return text, model
            except errors.APIError as exc:
                if exc.code in RETRY_STATUS and not is_last:
                    # Out of quota or overloaded: don't wait, use the backup model at once.
                    _exhausted[model] = time.monotonic() + EXHAUSTED_SECONDS
                    log.warning(
                        "gemini_switch_model", model=model, status=exc.code, to=available[index + 1]
                    )
                    break
                if exc.code in RETRY_STATUS and attempt + 1 < attempts:
                    wait = 5 * 2**attempt  # 5 s, 10 s, 20 s: free-tier limits are per minute
                    log.warning("gemini_retry", model=model, status=exc.code, wait_seconds=wait)
                    time.sleep(wait)
                    continue
                if exc.code == 429:
                    _exhausted[model] = time.monotonic() + EXHAUSTED_SECONDS
                    last_error = GeminiError("the free Gemini quota is used up for now")
                else:
                    last_error = GeminiError(f"Gemini answered with error {exc.code}")
                break
            except Exception as exc:  # network errors, timeouts
                raise GeminiError("Gemini couldn't be reached") from exc
    raise last_error or GeminiError("Gemini didn't answer")


def read_document(data: bytes, content_type: str, kind: T) -> GeminiRead:
    """Asks Gemini for the type and fields of one file. Raises GeminiError on any failure."""
    if content_type not in SUPPORTED_TYPES:
        raise GeminiError(f"Gemini can't read {content_type} files")
    keys, _ = F.FIELDS[kind]
    text, model = _generate(data, content_type, _prompt(kind, keys), _schema(keys))
    try:
        body = json.loads(text)
        label = body["document_type"]
        raw = body.get("fields") or []
        if not isinstance(raw, list):
            raise TypeError("fields is not a list")
    except (ValueError, KeyError, TypeError) as exc:
        raise GeminiError("Gemini's answer couldn't be understood") from exc
    return GeminiRead(
        identified=_TYPE_BY_LABEL.get(label),
        fields=_to_found(kind, [i for i in raw if isinstance(i, dict)]),
        model=model,
    )
