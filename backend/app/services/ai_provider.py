"""Reads a trade document with Claude and returns the fields it found.

The provider sees one file and the list of fields to look for. Nothing it returns is treated as
verified: values are stored as written in the document, with the page they came from.
"""

import base64
import json
from dataclasses import dataclass, field
from typing import Protocol

from app.core.config import get_settings
from app.services.extraction_fields import FIELD_LABELS

PROVIDER_NAME = "anthropic"
# Server-side fallback when the primary model declines a request (see the Claude API docs).
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ProviderError(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


@dataclass
class ExtractedField:
    key: str
    value: str
    page: int | None
    quote: str | None


@dataclass
class ExtractionResult:
    model: str
    detected_type: str | None
    readability: str
    fields: list[ExtractedField] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    request_id: str | None = None


class Extractor(Protocol):
    def extract(
        self, *, data: bytes, mime_type: str, declared_type: str, type_codes: list[str], field_keys: list[str]
    ) -> ExtractionResult: ...


SYSTEM_PROMPT = """You read trade documents for importers in Bangladesh and copy out key details.

Rules:
- Copy each value exactly as it is written in the document, including units and currency codes.
- Only report a field when its value is visible in the document. Never guess, calculate or fill in a
  value from general knowledge. Leave a field out when it is missing or illegible.
- For each field give the page number (1 for single images) and a short quote (under 200 characters)
  of the text the value came from.
- If several values exist for one field (for example several HS codes or containers), join them with "; ".
- detected_type is the document type the file actually is, from the given list, or OTHER.
- readability: READABLE, PARTLY_READABLE (some parts cut off, blurred or missing) or UNREADABLE.
- notes: short factual observations a customs reviewer would want, such as missing pages, handwritten
  corrections, stamps or signatures absent, or totals that do not add up. Do not give legal advice.
"""


def _schema(type_codes: list[str], field_keys: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "detected_type": {"type": "string", "enum": [*type_codes, "OTHER"]},
            "readability": {"type": "string", "enum": ["READABLE", "PARTLY_READABLE", "UNREADABLE"]},
            "fields": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "key": {"type": "string", "enum": field_keys},
                        "value": {"type": "string"},
                        "page": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                        "quote": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    },
                    "required": ["key", "value", "page", "quote"],
                    "additionalProperties": False,
                },
            },
            "notes": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["detected_type", "readability", "fields", "notes"],
        "additionalProperties": False,
    }


def _file_block(data: bytes, mime_type: str) -> dict:
    encoded = base64.standard_b64encode(data).decode("ascii")
    if mime_type == "application/pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": mime_type, "data": encoded}}
    return {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": encoded}}


class AnthropicExtractor:
    def __init__(self) -> None:
        import anthropic

        settings = get_settings()
        self._anthropic = anthropic
        self.model = settings.ai_model
        self.client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key, timeout=settings.ai_request_timeout_seconds
        )

    def extract(
        self, *, data: bytes, mime_type: str, declared_type: str, type_codes: list[str], field_keys: list[str]
    ) -> ExtractionResult:
        anthropic = self._anthropic
        field_list = "\n".join(f"- {key}: {FIELD_LABELS[key]}" for key in field_keys)
        instruction = (
            f"The importer uploaded this file as: {declared_type}.\n"
            f"Look for these fields:\n{field_list}\n\nReturn the result in the required JSON format."
        )
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": [_file_block(data, mime_type), {"type": "text", "text": instruction}],
                    }
                ],
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": _schema(type_codes, field_keys)},
                },
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.RateLimitError as exc:
            raise ProviderError("ai_rate_limited", retryable=True) from exc
        except anthropic.AuthenticationError as exc:
            raise ProviderError("ai_auth_failed", retryable=False) from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError("ai_permission_denied", retryable=False) from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError("ai_bad_request", retryable=False) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError("ai_server_error", retryable=exc.status_code >= 500) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("ai_unreachable", retryable=True) from exc

        if response.stop_reason == "refusal":
            raise ProviderError("ai_declined", retryable=False)
        if response.stop_reason == "max_tokens":
            raise ProviderError("ai_output_truncated", retryable=False)
        text = next((block.text for block in response.content if block.type == "text"), None)
        if text is None:
            raise ProviderError("ai_empty_response", retryable=True)
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError("ai_invalid_output", retryable=True) from exc
        return parse_payload(payload, model=response.model, request_id=getattr(response, "_request_id", None))


def parse_payload(payload: dict, *, model: str, request_id: str | None) -> ExtractionResult:
    """Validate the model's JSON defensively: unknown keys and oversized values are dropped."""
    fields: list[ExtractedField] = []
    seen: set[str] = set()
    for item in payload.get("fields") or []:
        key = item.get("key")
        value = str(item.get("value") or "").strip()
        if key not in FIELD_LABELS or not value or key in seen:
            continue
        seen.add(key)
        page = item.get("page")
        quote = item.get("quote")
        fields.append(
            ExtractedField(
                key=key,
                value=value[:500],
                page=page if isinstance(page, int) and page > 0 else None,
                quote=str(quote)[:300] if quote else None,
            )
        )
    readability = payload.get("readability")
    if readability not in ("READABLE", "PARTLY_READABLE", "UNREADABLE"):
        readability = "PARTLY_READABLE"
    detected = payload.get("detected_type")
    return ExtractionResult(
        model=model,
        detected_type=detected if isinstance(detected, str) and detected != "OTHER" else None,
        readability=readability,
        fields=fields,
        notes=[str(n)[:300] for n in (payload.get("notes") or [])][:10],
        request_id=request_id,
    )


# Tests replace this with a fake. Production builds the Anthropic extractor on first use.
_extractor: Extractor | None = None


def get_extractor() -> Extractor:
    global _extractor
    if _extractor is None:
        _extractor = AnthropicExtractor()
    return _extractor


def set_extractor(extractor: Extractor | None) -> None:
    global _extractor
    _extractor = extractor
