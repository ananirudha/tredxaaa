"""Importer Document Center with Tradexa's built-in verification: several files per type,
the required-documents check, Start AI Verification (one run, no duplicates), cross-document
issues, AI corrections that need confirmation, history and access rules."""

from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AiJob,
    DocumentCorrection,
    DocumentVerification,
    TradeDocument,
    VerificationResult,
)
from app.services.verification import engine
from app.services.verification import fields as F
from tests.conftest import auth_headers, make_user
from tests.trade_helpers import (
    INVOICE_LINES,
    PACKING_LINES,
    PDF,
    create_request,
    make_pdf,
    setup_parties,
    upload,
)

INVOICE = make_pdf(INVOICE_LINES)
PACKING = make_pdf(PACKING_LINES)


async def _request(client: httpx.AsyncClient, db: AsyncSession) -> tuple[Any, str]:
    p = await setup_parties(client, db)
    return p, (await create_request(client, p.importer_h))["id"]


async def _upload(
    client: httpx.AsyncClient, headers: dict[str, str], rid: str, kind: str, content: bytes
) -> None:
    response = await upload(client, headers, rid, kind, content, filename=f"{kind}.pdf")
    assert response.status_code == 200, response.text


async def _documents(client: httpx.AsyncClient, headers: dict[str, str], rid: str) -> list[Any]:
    response = await client.get(f"/api/import-requests/{rid}/documents", headers=headers)
    assert response.status_code == 200
    documents: list[Any] = response.json()["documents"]
    return documents


async def _job(client: httpx.AsyncClient, headers: dict[str, str], response: httpx.Response) -> Any:
    """The job as it is after the request: jobs run once the request has committed."""
    assert response.status_code == 202, response.text
    return (await client.get(f"/api/ai-jobs/{response.json()['id']}", headers=headers)).json()


def _by_type(documents: list[Any], kind: str) -> Any:
    return next(d for d in documents if d["document_type"] == kind)


async def test_validation_lists_missing_types_until_complete(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p, rid = await _request(client, db)
    url = f"/api/import-requests/{rid}/documents/validation"
    first = (await client.get(url, headers=p.importer_h)).json()
    assert first["complete"] is False
    assert first["missing_types"] == ["Commercial Invoice", "Packing List"]
    assert first["message"].startswith("Please upload all required documents")

    # "Other" never counts towards the required types.
    await _upload(client, p.importer_h, rid, "Other", PDF)
    await _upload(client, p.importer_h, rid, "Commercial Invoice", INVOICE)
    middle = (await client.get(url, headers=p.importer_h)).json()
    assert middle["missing_types"] == ["Packing List"]

    early = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    assert early.status_code == 409 and early.json()["error"]["code"] == "DOCUMENTS_MISSING"

    await _upload(client, p.importer_h, rid, "Packing List", PACKING)
    done = (await client.get(url, headers=p.importer_h)).json()
    assert done == {
        "complete": True,
        "required_types": ["Commercial Invoice", "Packing List"],
        "uploaded_types": ["Commercial Invoice", "Packing List", "Other"],
        "missing_types": [],
        "message": None,
    }
    # Another importer gets 404, never the list.
    await make_user(db, "other@example.com", company_name="Other Ltd")
    other = await auth_headers(client, "other@example.com")
    assert (await client.get(url, headers=other)).status_code == 404


async def test_consistent_documents_are_verified(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p, rid = await _request(client, db)
    await _upload(client, p.importer_h, rid, "Commercial Invoice", INVOICE)
    await _upload(client, p.importer_h, rid, "Packing List", PACKING)
    # Nothing runs until the importer starts it.
    assert all(d["verification"] is None for d in await _documents(client, p.importer_h, rid))

    started = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    assert started.status_code == 200, started.text
    job_id = started.json()["jobs"][0]["id"]
    job = (await client.get(f"/api/ai-jobs/{job_id}", headers=p.importer_h)).json()
    assert job["status"] == "SUCCEEDED"

    documents = await _documents(client, p.importer_h, rid)
    invoice = _by_type(documents, "Commercial Invoice")["verification"]
    assert invoice["status"] == "VERIFIED"
    assert invoice["engine"] == engine.ENGINE_NAME
    assert invoice["identified_document_type"] == "Commercial Invoice"
    assert invoice["issues"] == []
    assert invoice["extracted_fields"]["amount"]["value"] == "USD 12,000.00"
    assert invoice["extracted_fields"]["quantity"] == {
        "label": "Quantity",
        "value": "20 MT",
        "page": 1,
    }
    assert any("cross-document comparison" in note for note in invoice["notes"])
    assert _by_type(documents, "Packing List")["verification"]["status"] == "VERIFIED"


async def test_mismatch_suggest_and_confirm_keeps_the_original_file(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p, rid = await _request(client, db)
    await _upload(client, p.importer_h, rid, "Commercial Invoice", INVOICE)
    wrong = make_pdf([line.replace("20 MT", "18 MT") for line in PACKING_LINES])
    await _upload(client, p.importer_h, rid, "Packing List", wrong)
    assert (
        await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    ).status_code == 200

    documents = await _documents(client, p.importer_h, rid)
    packing = _by_type(documents, "Packing List")
    verification = packing["verification"]
    assert verification["status"] == "ISSUES_FOUND"
    (issue,) = verification["issues"]
    assert issue["kind"] == "mismatch" and issue["field"] == "Quantity"
    assert (issue["extracted_value"], issue["expected_value"]) == ("18 MT", "20 MT")
    assert issue["source_document"].startswith("Commercial Invoice (")
    assert issue["page"] == 1 and issue["can_suggest"] is True
    # The reference document itself passes.
    assert _by_type(documents, "Commercial Invoice")["verification"]["status"] == "VERIFIED"

    base = f"/api/verifications/{verification['id']}/issues/{issue['id']}/corrections"
    suggest = await client.post(f"{base}/suggest", headers=p.importer_h)
    job = await _job(client, p.importer_h, suggest)
    assert job["status"] == "SUCCEEDED"
    assert job["result"]["originalValue"] == "18 MT"
    assert job["result"]["suggestedValue"] == "20 MT"
    assert "not changed" in job["result"]["explanation"]
    # Suggesting changes nothing.
    assert await db.scalar(select(DocumentCorrection.id)) is None

    confirm = await client.post(
        f"{base}/confirm", json={"suggestion_job_id": job["id"]}, headers=p.importer_h
    )
    assert (await _job(client, p.importer_h, confirm))["status"] == "SUCCEEDED"
    after = _by_type(await _documents(client, p.importer_h, rid), "Packing List")
    resolved = after["verification"]["issues"][0]
    assert resolved["resolved"] is True
    assert resolved["corrections"][0]["suggested_value"] == "20 MT"
    # The uploaded file is byte-for-byte the original.
    version = after["versions"][-1]
    download = await client.get(
        f"/api/documents/{after['id']}/versions/{version['id']}/file", headers=p.importer_h
    )
    assert download.content == wrong


async def test_wrong_type_unreadable_and_missing_fields(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p, rid = await _request(client, db)
    # A packing list uploaded as the invoice, and an empty-text PDF as the packing list.
    await _upload(client, p.importer_h, rid, "Commercial Invoice", PACKING)
    await _upload(client, p.importer_h, rid, "Packing List", PDF)
    incomplete = make_pdf(["COMMERCIAL INVOICE", "Invoice No: CI-77", "Buyer: Dhaka Imports Ltd"])
    await _upload(client, p.importer_h, rid, "Commercial Invoice", incomplete)
    await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)

    documents = await _documents(client, p.importer_h, rid)
    by_file = {d["versions"][0]["filename"]: d for d in documents}
    invoices = [d for d in documents if d["document_type"] == "Commercial Invoice"]
    wrong_type = next(
        d for d in invoices if d["verification"]["identified_document_type"] == "Packing List"
    )
    issue = wrong_type["verification"]["issues"][0]
    assert wrong_type["verification"]["status"] == "ISSUES_FOUND"
    assert issue["kind"] == "type" and issue["can_suggest"] is False

    unreadable = by_file["Packing List.pdf"]["verification"]
    assert unreadable["status"] == "PENDING_REVIEW"
    assert any("couldn't be reliably extracted" in note for note in unreadable["notes"])

    partial = next(d for d in invoices if d is not wrong_type)["verification"]
    assert partial["status"] == "PENDING_REVIEW"
    missing = {i["field"] for i in partial["issues"]}
    assert {"Total value", "Quantity", "Document date", "Exporter"} <= missing
    assert all(i["kind"] == "missing" for i in partial["issues"])

    # No other document shows the missing value, so no suggestion is invented.
    base = f"/api/verifications/{partial['id']}/issues/{partial['issues'][0]['id']}"
    job = await _job(
        client, p.importer_h, await client.post(f"{base}/corrections/suggest", headers=p.importer_h)
    )
    assert job["status"] == "FAILED" and job["error_code"] == "NO_SUGGESTION"
    assert job["result"] is None


async def test_no_duplicate_runs_and_history_is_kept(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p, rid = await _request(client, db)
    await _upload(client, p.importer_h, rid, "Commercial Invoice", INVOICE)
    await _upload(client, p.importer_h, rid, "Packing List", PACKING)
    await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)

    # Verify one document again: a new record; the first stays in its history.
    invoice = _by_type(await _documents(client, p.importer_h, rid), "Commercial Invoice")
    again = await client.post(f"/api/documents/{invoice['id']}/verify", headers=p.importer_h)
    assert again.status_code == 202, again.text
    invoice = _by_type(await _documents(client, p.importer_h, rid), "Commercial Invoice")
    assert [h["status"] for h in invoice["history"]] == ["VERIFIED", "VERIFIED"]

    # While a run is in progress, neither a new run nor a single re-check starts.
    document = await db.get(TradeDocument, invoice["id"])
    assert document is not None
    db.add(
        DocumentVerification(
            version_id=document.current_version_id, status=VerificationResult.PROCESSING
        )
    )
    await db.commit()
    running = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    assert running.status_code == 409
    assert running.json()["error"]["code"] == "VERIFICATION_RUNNING"
    single = await client.post(f"/api/documents/{invoice['id']}/verify", headers=p.importer_h)
    assert single.status_code == 409


async def test_failed_run_can_be_retried(
    client: httpx.AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    p, rid = await _request(client, db)
    await _upload(client, p.importer_h, rid, "Commercial Invoice", INVOICE)
    await _upload(client, p.importer_h, rid, "Packing List", PACKING)

    original = engine.verify

    def broken(*_: Any) -> Any:
        raise RuntimeError("OCR crashed")

    monkeypatch.setattr(engine, "verify", broken)
    started = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    job_id = started.json()["jobs"][0]["id"]
    failed = (await client.get(f"/api/ai-jobs/{job_id}", headers=p.importer_h)).json()
    assert failed["status"] == "FAILED" and failed["error_code"] == "INTERNAL_ERROR"
    assert "OCR crashed" not in (failed["error_message"] or "")
    documents = await _documents(client, p.importer_h, rid)
    assert {d["verification"]["status"] for d in documents} == {"FAILED"}

    monkeypatch.setattr(engine, "verify", original)
    retry = await client.post(f"/api/ai-jobs/{job_id}/retry", headers=p.importer_h)
    retried = await _job(client, p.importer_h, retry)
    assert retried["status"] == "SUCCEEDED" and retried["attempt"] == 2
    documents = await _documents(client, p.importer_h, rid)
    assert {d["verification"]["status"] for d in documents} == {"VERIFIED"}
    assert await db.scalar(select(AiJob.retry_of).where(AiJob.id == retried["id"])) is not None


# ---- the engine on its own ---------------------------------------------------------------------


def test_money_quantity_and_dates_are_read_carefully() -> None:
    assert F.parse_money("Total: 20 MT USD 12,000.00", None) == (
        "USD 12,000.00",
        ("USD", F.Decimal("12000.00")),
    )
    assert F.parse_money("400 cartons", "USD") is None  # a count is not money
    assert F.parse_quantity("20,400 KGS")[1] == ("KG", F.Decimal("20400"))  # type: ignore[index]
    assert F.parse_quantity("20 MT")[1] == ("KG", F.Decimal("20000"))  # type: ignore[index]
    assert F.parse_date("12/02/2026")[1] == date(2026, 2, 12)  # type: ignore[index]
    assert F.parse_date("03/25/2026")[1] == date(2026, 3, 25)  # type: ignore[index]
    assert F.parse_date("15 Jan 2027")[1] == date(2027, 1, 15)  # type: ignore[index]
    assert F.parse_name("TO THE ORDER OF SONALI BANK") is None
    assert F.parse_name("Dhaka Imports Ltd, 12 Motijheel")[0] == "Dhaka Imports Ltd"  # type: ignore[index]


def test_rules_and_identification() -> None:
    lc = make_pdf(
        [
            "IRREVOCABLE DOCUMENTARY CREDIT",
            "Documentary Credit No: LC-889201",
            "Applicant: Dhaka Imports Limited",
            "Beneficiary: Shenzhen Exports Co Ltd",
            "Credit Amount: USD 11,500.00",
            "Expiry Date: 30/06/2026",
        ]
    )
    items = [
        engine.DocInput("ci", F.T.COMMERCIAL_INVOICE, "ci.pdf", INVOICE, "application/pdf"),
        engine.DocInput("lc", F.T.LETTER_OF_CREDIT, "lc.pdf", lc, "application/pdf"),
        engine.DocInput("png", F.T.CERTIFICATE_OF_ORIGIN, "coo.png", b"\x89PNG", "image/png"),
    ]
    results = engine.verify(items, {"ci", "lc", "png"}, date(2026, 12, 20))
    assert {i["id"] for i in results["ci"].issues} == {"rule-lc_limit"}
    assert {i["id"] for i in results["lc"].issues} == {"rule-expired"}
    assert results["lc"].identified_type == "Letter of Credit (LC)"
    # Nothing is guessed from a file that can't be read.
    assert results["png"].status is VerificationResult.PENDING_REVIEW
    assert results["png"].extracted == {} and results["png"].issues == []
