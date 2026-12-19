"""HTTP calls to the AI services and validation of their responses.

The request and response contracts are the ones the Document Center and C&F workspace used
when they called the services from the browser, so existing services keep working. Responses
are validated exactly as the frontend did; anything else is an unsupported response and
nothing is stored.
"""

from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.config import Settings, get_settings

ServiceName = Literal["document_verification", "human_review", "bill_of_entry"]

SERVICE_LABELS: dict[ServiceName, str] = {
    "document_verification": "Document verification / OCR",
    "human_review": "Human review",
    "bill_of_entry": "Bill of Entry",
}

# Tests replace this with httpx.MockTransport; None = real network.
transport: httpx.AsyncBaseTransport | None = None


class ServiceError(Exception):
    """A failed call. `message` is safe to store: no URL, key, body or document text."""

    def __init__(self, code: str, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message[:1000]
        self.http_status = http_status


class ServiceTimeout(ServiceError):
    pass


@dataclass(frozen=True)
class Endpoint:
    url: str
    api_key: str | None


def endpoint(name: ServiceName, settings: Settings | None = None) -> Endpoint | None:
    settings = settings or get_settings()
    url, key = {
        "document_verification": (
            settings.DOCUMENT_VERIFICATION_URL,
            settings.DOCUMENT_VERIFICATION_API_KEY,
        ),
        "human_review": (settings.HUMAN_REVIEW_URL, settings.HUMAN_REVIEW_API_KEY),
        "bill_of_entry": (settings.BILL_OF_ENTRY_URL, settings.BILL_OF_ENTRY_API_KEY),
    }[name]
    if not url:
        return None
    return Endpoint(url, key.get_secret_value() if key else None)


def health_url(name: ServiceName, settings: Settings | None = None) -> str | None:
    settings = settings or get_settings()
    return {
        "document_verification": settings.DOCUMENT_VERIFICATION_HEALTH_URL,
        "human_review": settings.HUMAN_REVIEW_HEALTH_URL,
        "bill_of_entry": settings.BILL_OF_ENTRY_HEALTH_URL,
    }[name]


async def call(
    name: ServiceName,
    method: str,
    path: str = "",
    *,
    timeout: float,  # noqa: ASYNC109 - passed to httpx, which enforces it
    json: Any = None,
    data: dict[str, str] | None = None,
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None,
) -> tuple[int, Any]:
    target = endpoint(name)
    if target is None:
        raise ServiceError("AI_SERVICE_NOT_CONFIGURED", "The service is not configured.")
    headers = {"Accept": "application/json"}
    if target.api_key:
        headers[get_settings().AI_API_KEY_HEADER] = target.api_key
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
            response = await client.request(
                method, target.url + path, headers=headers, json=json, data=data, files=files
            )
    except httpx.TimeoutException:
        raise ServiceTimeout(
            "TIMEOUT", f"The service did not answer within {timeout:.0f} seconds."
        ) from None
    except httpx.HTTPError:
        raise ServiceError("UNREACHABLE", "The service could not be reached.") from None
    if response.status_code >= 400:
        raise ServiceError(
            "HTTP_ERROR",
            f"The service returned HTTP {response.status_code}.",
            response.status_code,
        )
    try:
        body = response.json()
    except ValueError:
        raise ServiceError(
            "UNSUPPORTED_RESPONSE",
            "The service returned a response that is not JSON.",
            response.status_code,
        ) from None
    return response.status_code, body


async def check_health(name: ServiceName) -> tuple[bool, int | None]:
    url = health_url(name)
    if not url:
        return False, None
    try:
        async with httpx.AsyncClient(
            timeout=get_settings().AI_HEALTH_TIMEOUT_SECONDS, transport=transport
        ) as client:
            response = await client.get(url)
        return response.status_code < 400, response.status_code
    except httpx.HTTPError:
        return False, None


# ---- response validation (mirrors the frontend parsers) -----------------------------------


def _unsupported(reason: str) -> ServiceError:
    return ServiceError("UNSUPPORTED_RESPONSE", f"Unsupported response: {reason}.")


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


_VERIFICATION_STATUSES = {
    "Verified",
    "Issues Found",
    "Processing",
    "Pending Review",
    "Pending Document",
}


def parse_verification(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _unsupported("not an object")
    status = value.get("status")
    if status not in _VERIFICATION_STATUSES:
        raise _unsupported("no valid verification status")
    raw_issues = value.get("issues")
    if not isinstance(raw_issues, list):
        raise _unsupported("missing issues list")
    issues = []
    for item in raw_issues:
        if not isinstance(item, dict):
            raise _unsupported("invalid issue")
        if not all(isinstance(item.get(k), str) for k in ("id", "field", "explanation")):
            raise _unsupported("incomplete issue")
        page = item.get("page")
        if page is not None and (not isinstance(page, int) or isinstance(page, bool) or page < 1):
            raise _unsupported("invalid page reference")
        issues.append(
            {
                "id": item["id"][:128],
                "field": item["field"],
                "extractedValue": _opt_str(item.get("extractedValue")),
                "expectedValue": _opt_str(item.get("expectedValue")),
                "explanation": item["explanation"],
                "sourceDocument": _opt_str(item.get("sourceDocument")),
                "page": page,
            }
        )
    if status == "Verified" and issues:
        result = "ISSUES_FOUND"
    elif status in ("Pending Document", "Pending Review", "Processing"):
        result = "PENDING_REVIEW"
    elif status == "Issues Found":
        result = "ISSUES_FOUND"
    else:
        result = "VERIFIED"
    identified = value.get("identifiedDocumentType")
    missing = value.get("missingDocuments")
    return {
        "status": result,
        "verificationId": _opt_str(value.get("verificationId")),
        "identifiedDocumentType": identified.strip()[:200]
        if isinstance(identified, str) and identified.strip()
        else None,
        "issues": issues,
        "missingDocuments": [m for m in missing if isinstance(m, str)]
        if isinstance(missing, list)
        else [],
    }


def parse_suggestion(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(value.get(k), str) for k in ("originalValue", "suggestedValue", "explanation")
    ):
        raise _unsupported("no supported correction suggestion")
    return {
        "originalValue": value["originalValue"],
        "suggestedValue": value["suggestedValue"],
        "explanation": value["explanation"],
    }


def parse_confirmation(value: Any) -> None:
    if not isinstance(value, dict) or value.get("applied") is not True:
        raise _unsupported("the correction was not confirmed")


def parse_quote(value: Any) -> str:
    if not isinstance(value, dict) or not isinstance(value.get("quoteId"), str):
        raise _unsupported("no quote id")
    return str(value["quoteId"])


REVIEW_STATUSES = {
    "Awaiting payment": "AWAITING_PAYMENT",
    "Assigned": "ASSIGNED",
    "In review": "IN_REVIEW",
    "Completed": "COMPLETED",
    "Cancelled": "CANCELLED",
}


def parse_review(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("id"), str):
        raise _unsupported("incomplete review")
    status = REVIEW_STATUSES.get(str(value.get("status")))
    if status is None:
        raise _unsupported("incomplete review status")
    return {
        "id": value["id"][:128],
        "status": status,
        "reviewer": _opt_str(value.get("reviewer")),
        "comments": _opt_str(value.get("comments")),
        "correctedResult": _opt_str(value.get("correctedResult")),
    }


def _parse_draft_issue(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    explanation = value.get("explanation")
    if not isinstance(explanation, str) or not explanation.strip():
        return None
    values = None
    if isinstance(value.get("values"), list):
        values = [
            {
                "document": v["document"],
                "value": v["value"],
                "page": v.get("page")
                if isinstance(v.get("page"), int) and v.get("page", 0) >= 1
                else None,
            }
            for v in value["values"]
            if isinstance(v, dict)
            and isinstance(v.get("document"), str)
            and isinstance(v.get("value"), str)
        ]
    return {"field": _opt_str(value.get("field")), "explanation": explanation, "values": values}


def parse_bill_of_entry(value: Any, definitions: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("fields"), list):
        raise _unsupported("no fields list")
    returned = {
        item["key"]: item
        for item in value["fields"]
        if isinstance(item, dict) and isinstance(item.get("key"), str)
    }
    fields = []
    for definition in definitions:
        item = returned.get(definition["key"], {})
        raw = item.get("value")
        found = raw.strip() if isinstance(raw, str) and raw.strip() else None
        confidence = item.get("confidence")
        page = item.get("page")
        fields.append(
            {
                **definition,
                "aiValue": found,
                "value": found or "",
                "sourceDocument": item.get("sourceDocument")
                if found and isinstance(item.get("sourceDocument"), str)
                else None,
                "page": page if found and isinstance(page, int) and page >= 1 else None,
                "confidence": confidence
                if found
                and isinstance(confidence, int | float)
                and not isinstance(confidence, bool)
                and 0 <= confidence <= 1
                else None,
            }
        )

    def issues(key: str) -> list[dict[str, Any]]:
        raw = value.get(key)
        if not isinstance(raw, list):
            return []
        return [parsed for parsed in (_parse_draft_issue(i) for i in raw) if parsed]

    return {
        "fields": fields,
        "missingInformation": issues("missingInformation"),
        "inconsistencies": issues("inconsistencies"),
        "draftId": _opt_str(value.get("draftId")),
    }
