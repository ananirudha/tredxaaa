"""Compliance AI: trade-requirement answers and checklists from Google Gemini.

Text only, no files. Answers are guidance, never a customs decision; the frontend says so.
Synchronous (the Gemini SDK is); the router runs it in a worker thread.
"""

import json
from typing import Any

import structlog

from app.config import get_settings
from app.services.verification import gemini

log = structlog.get_logger(__name__)


class AssistantUnavailable(Exception):
    """Gemini isn't configured, or didn't answer."""


_SYSTEM = (
    "You are Tradexa's trade compliance assistant for Bangladesh import and export. "
    "Answer clearly for a small business owner. Name the Bangladesh authorities and documents "
    "that usually apply (for example Bangladesh Customs / NBR, Plant Quarantine Wing, BSTI, "
    "Department of Environment, Office of the Chief Controller of Imports and Exports, "
    "the importer's IRC and BIN, L/C through a bank). Do not invent exact duty rates, "
    "circular numbers or dates; when a figure depends on the current tariff schedule, say "
    "so and tell the user where to confirm it. Keep it practical and concise."
)

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "documents": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "issued_by": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["name", "issued_by", "note"],
            },
        },
        "notes": {"type": "array", "items": {"type": "string"}},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "documents", "notes", "sources"],
}


def _call(prompt: str) -> tuple[dict[str, Any], str]:
    if not gemini.enabled():
        raise AssistantUnavailable("Compliance AI needs a Gemini API key on the server.")
    from google.genai import types

    settings = get_settings()
    assert settings.GEMINI_API_KEY is not None  # noqa: S101 - checked by enabled()
    client = gemini._client(
        settings.GEMINI_API_KEY.get_secret_value(), settings.GEMINI_TIMEOUT_SECONDS
    )
    for model in gemini.models():
        try:
            response = client.models.generate_content(
                model=model,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    system_instruction=_SYSTEM,
                    temperature=0.2,
                    response_mime_type="application/json",
                    response_json_schema=_SCHEMA,
                ),
            )
            data = json.loads(str(response.text or ""))
            if isinstance(data, dict):
                return data, model
        except Exception as exc:  # quota, overload, network, bad JSON: try the next model
            log.warning("compliance_ai_failed", model=model, error_type=type(exc).__name__)
    raise AssistantUnavailable("Compliance AI couldn't answer right now. Please try again.")


def _clean(data: dict[str, Any], model: str) -> dict[str, Any]:
    docs = [
        {
            "name": str(d.get("name", "")).strip(),
            "issued_by": str(d.get("issued_by", "")).strip(),
            "note": str(d.get("note", "")).strip(),
        }
        for d in data.get("documents") or []
        if isinstance(d, dict) and str(d.get("name", "")).strip()
    ]
    return {
        "summary": str(data.get("summary", "")).strip(),
        "documents": docs[:15],
        "notes": [str(n).strip() for n in data.get("notes") or [] if str(n).strip()][:8],
        "sources": [str(s).strip() for s in data.get("sources") or [] if str(s).strip()][:6],
        "model": model,
    }


def checklist(direction: str, product: str, hs_code: str, country: str) -> dict[str, Any]:
    trade = "importing into Bangladesh" if direction == "import" else "exporting from Bangladesh"
    where = "from" if direction == "import" else "to"
    prompt = (
        f"Build a requirement checklist for {trade}.\n"
        f"Product: {product or 'not given'}\nHS code: {hs_code or 'not given'}\n"
        f"Country {where}: {country or 'not given'}\n"
        "List every document usually needed (with who issues it and a one-line note), "
        "then key notes (licences, permits, restrictions, duty/tax points to confirm), "
        "then the official sources to check. Start with a one or two sentence summary."
    )
    data, model = _call(prompt)
    return _clean(data, model)


def ask(question: str) -> dict[str, Any]:
    prompt = (
        f"Question from a Tradexa user: {question}\n"
        "Answer in 'summary' (a few short sentences). Put any documents that apply in "
        "'documents', extra points in 'notes', and official sources in 'sources'; leave a "
        "list empty when it doesn't apply."
    )
    data, model = _call(prompt)
    return _clean(data, model)
