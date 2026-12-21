"""Gemini as the document reader: its values go through Tradexa's own parsers and
comparisons, and any failure falls back to the rule-based reader. Gemini is mocked; no test
calls the network."""

import json
from datetime import date
from typing import Any

import pytest
from google.genai import errors
from pydantic import SecretStr

from app.config import get_settings
from app.models import VerificationResult
from app.services.verification import engine, gemini
from app.services.verification import fields as F
from tests.trade_helpers import INVOICE_LINES, make_pdf

INVOICE = make_pdf(INVOICE_LINES)
SCAN = b"\x89PNG not really an image"  # unreadable without Gemini


def _answer(document_type: str, fields: dict[str, str]) -> str:
    return json.dumps(
        {
            "document_type": document_type,
            "fields": [{"key": k, "value": v, "page": 1} for k, v in fields.items()],
        }
    )


@pytest.fixture
def fake_gemini(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Answers per content type (or per "model:content type"); an Exception value is raised
    instead. Calls are recorded under "calls"."""
    answers: dict[str, Any] = {"calls": []}

    def call(
        client: Any, model: str, data: bytes, content_type: str, prompt: str, schema: Any
    ) -> str:
        answers["calls"].append(model)
        answer = answers.get(f"{model}:{content_type}", answers.get(content_type))
        if isinstance(answer, Exception):
            raise answer
        return str(answer)

    monkeypatch.setattr(get_settings(), "GEMINI_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(gemini, "_client", lambda *args: object())
    monkeypatch.setattr(gemini, "_call", call)
    monkeypatch.setattr(gemini.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(gemini, "_exhausted", {})
    return answers


def test_a_scan_read_by_gemini_is_compared_like_any_document(fake_gemini: dict[str, Any]) -> None:
    fake_gemini["image/png"] = _answer(
        "Packing List",
        {
            "doc_number": "PL-2026-0457",
            "quantity": "20 MT",
            "packages": "400 cartons",
            "gross_weight": "20,400 KG",
            "exporter": "Shenzhen Exports Co., Ltd",
            "importer": "Dhaka Imports Ltd",
        },
    )
    fake_gemini["application/pdf"] = _answer(
        "Commercial Invoice",
        {
            "doc_number": "CI-2026-0457",
            "doc_date": "12/02/2026",
            "amount": "USD 12,000.00",
            "quantity": "25 MT",  # disagrees with the packing list
            "exporter": "Shenzhen Exports Co., Ltd",
            "importer": "Dhaka Imports Ltd",
        },
    )
    items = [
        engine.DocInput("ci", F.T.COMMERCIAL_INVOICE, "ci.pdf", INVOICE, "application/pdf"),
        engine.DocInput("pl", F.T.PACKING_LIST, "pl.png", SCAN, "image/png"),
    ]
    results = engine.verify(items, {"ci", "pl"}, date(2026, 12, 20))
    pl, ci = results["pl"], results["ci"]
    assert pl.extracted["gross_weight"]["value"] == "20,400 KG"
    assert any(n.startswith("Fields read by Gemini AI") for n in pl.notes)
    # The mismatch is found by Tradexa's comparison, not by the model.
    issues = [i for r in (ci, pl) for i in r.issues if i["kind"] == "mismatch"]
    assert issues and all(i["field"] == "Quantity" for i in issues)
    assert VerificationResult.ISSUES_FOUND in {ci.status, pl.status}


def test_wrong_type_and_unreadable_values(fake_gemini: dict[str, Any]) -> None:
    fake_gemini["application/pdf"] = _answer("Bill of Lading (B/L)", {"doc_number": "B/L 1"})
    item = engine.DocInput("x", F.T.COMMERCIAL_INVOICE, "x.pdf", INVOICE, "application/pdf")
    result = engine.verify([item], {"x"}, date(2026, 12, 20))["x"]
    assert [i["id"] for i in result.issues] == ["type-document_type"]

    fake_gemini["application/pdf"] = _answer(
        "Commercial Invoice", {"amount": "twelve thousand", "doc_number": "CI-1"}
    )
    result = engine.verify([item], {"x"}, date(2026, 12, 20))["x"]
    assert "amount" not in result.extracted  # a value our parser can't read is dropped
    assert "missing-amount" in {i["id"] for i in result.issues}


def test_failure_falls_back_to_the_built_in_reader(fake_gemini: dict[str, Any]) -> None:
    fake_gemini["application/pdf"] = RuntimeError("network down")
    item = engine.DocInput("ci", F.T.COMMERCIAL_INVOICE, "ci.pdf", INVOICE, "application/pdf")
    result = engine.verify([item], {"ci"}, date(2026, 12, 20))["ci"]
    assert result.extracted["amount"]["value"] == "USD 12,000.00"  # read from the PDF text
    assert any("couldn't be reached" in n for n in result.notes)


def test_off_without_a_key() -> None:  # runs without the fixture
    assert gemini.enabled() is False  # conftest clears GEMINI_API_KEY


def _quota() -> errors.APIError:
    return errors.ClientError(429, {"error": {"code": 429, "message": "quota"}})


def test_switches_to_the_backup_model_when_the_quota_runs_out(
    fake_gemini: dict[str, Any],
) -> None:
    main, backup = gemini.models()
    fake_gemini[f"{main}:application/pdf"] = _quota()
    fake_gemini["application/pdf"] = _answer(
        "Commercial Invoice", {"doc_number": "CI-1", "amount": "USD 10.00"}
    )
    item = engine.DocInput("ci", F.T.COMMERCIAL_INVOICE, "ci.pdf", INVOICE, "application/pdf")
    result = engine.verify([item, item], {"ci"}, date(2026, 12, 20))["ci"]
    assert f"Fields read by Gemini AI ({backup})." in result.notes
    # The second file skips the exhausted main model and goes straight to the backup.
    assert fake_gemini["calls"] == [main, backup, backup]


def test_both_models_out_of_quota_falls_back(fake_gemini: dict[str, Any]) -> None:
    fake_gemini["application/pdf"] = _quota()
    item = engine.DocInput("ci", F.T.COMMERCIAL_INVOICE, "ci.pdf", INVOICE, "application/pdf")
    result = engine.verify([item], {"ci"}, date(2026, 12, 20))["ci"]
    assert any("quota is used up" in n for n in result.notes)
    assert result.extracted["amount"]["value"] == "USD 12,000.00"  # built-in reader


def test_an_overloaded_main_model_also_switches_to_the_backup(
    fake_gemini: dict[str, Any],
) -> None:
    main, backup = gemini.models()
    fake_gemini[f"{main}:application/pdf"] = errors.ServerError(
        503, {"error": {"code": 503, "message": "overloaded"}}
    )
    fake_gemini["application/pdf"] = _answer("Commercial Invoice", {"doc_number": "CI-1"})
    item = engine.DocInput("ci", F.T.COMMERCIAL_INVOICE, "ci.pdf", INVOICE, "application/pdf")
    result = engine.verify([item], {"ci"}, date(2026, 12, 20))["ci"]
    assert f"Fields read by Gemini AI ({backup})." in result.notes
    assert fake_gemini["calls"] == [main, backup]
