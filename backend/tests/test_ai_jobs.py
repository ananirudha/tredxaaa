"""AI jobs through the backend: verification, corrections, human review, Bill of Entry
drafts, failures, retries and monitoring. External services are faked with MockTransport."""

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import now_utc
from app.models import AiJob, AiJobStatus, AuditLog, Notification, Payment, PaymentPurpose
from app.services.ai import jobs
from app.services.trade_constants import BOE_FIELDS
from tests.conftest import BOE_URL, REVIEW_URL, VERIFY_URL, FakeServices
from tests.trade_helpers import (
    ISSUE,
    create_request,
    setup_parties,
    upload_required,
    verified,
)


async def _submitted(client: httpx.AsyncClient, db: AsyncSession) -> tuple[Any, str]:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await upload_required(client, p.importer_h, rid)
    return p, rid


async def _documents(client: httpx.AsyncClient, headers: dict[str, str], rid: str) -> list[Any]:
    response = await client.get(f"/api/import-requests/{rid}/documents", headers=headers)
    assert response.status_code == 200
    documents: list[Any] = response.json()["documents"]
    return documents


async def test_not_configured_is_503(
    client: httpx.AsyncClient, db: AsyncSession, settings: Any, monkeypatch: Any
) -> None:
    monkeypatch.setattr(settings, "LOCAL_VERIFICATION_ENABLED", False)
    p, rid = await _submitted(client, db)
    doc = (await _documents(client, p.importer_h, rid))[0]
    response = await client.post(f"/api/documents/{doc['id']}/verify", headers=p.importer_h)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "AI_SERVICE_NOT_CONFIGURED"


async def test_submit_verifies_every_document(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    ai.on("POST", VERIFY_URL, body=verified())
    p, rid = await _submitted(client, db)
    response = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    assert response.status_code == 200, response.text
    assert len(response.json()["jobs"]) == 2
    # The file and document type went to the service with the API key header if set.
    sent = ai.calls[0]
    assert b"Commercial Invoice" in sent.content or b"Packing List" in sent.content

    docs = await _documents(client, p.importer_h, rid)
    assert {d["verification"]["status"] for d in docs} == {"VERIFIED"}
    job_id = response.json()["jobs"][0]["id"]
    job = await client.get(f"/api/ai-jobs/{job_id}", headers=p.importer_h)
    assert job.json()["status"] == "SUCCEEDED"
    # Jobs are private to the requester.
    assert (await client.get(f"/api/ai-jobs/{job_id}", headers=p.agent_h)).status_code == 404


async def test_issue_suggest_and_confirm_correction(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    ai.on("POST", VERIFY_URL, body=verified([ISSUE], status="Issues Found"))
    ai.on(
        "POST",
        VERIFY_URL + "/corrections/suggest",
        body={
            "originalValue": "USD 10,000",
            "suggestedValue": "USD 12,000",
            "explanation": "Matches the LC amount.",
        },
    )
    ai.on("POST", VERIFY_URL + "/corrections/confirm", body={"applied": True})
    p, rid = await _submitted(client, db)
    doc = (await _documents(client, p.importer_h, rid))[0]
    queued = await client.post(f"/api/documents/{doc['id']}/verify", headers=p.importer_h)
    assert queued.status_code == 202

    doc = next(d for d in await _documents(client, p.importer_h, rid) if d["id"] == doc["id"])
    verification = doc["verification"]
    assert verification["status"] == "ISSUES_FOUND"
    issue = verification["issues"][0]
    assert issue["id"] == "iss-1" and issue["resolved"] is False

    base = f"/api/verifications/{verification['id']}/issues/iss-1/corrections"
    suggestion = await client.post(f"{base}/suggest", headers=p.importer_h)
    assert suggestion.status_code == 202
    job = (await client.get(f"/api/ai-jobs/{suggestion.json()['id']}", headers=p.importer_h)).json()
    assert job["result"]["suggestedValue"] == "USD 12,000"

    confirmed = await client.post(
        f"{base}/confirm", json={"suggestion_job_id": job["id"]}, headers=p.importer_h
    )
    assert confirmed.status_code == 202, confirmed.text
    doc = next(d for d in await _documents(client, p.importer_h, rid) if d["id"] == doc["id"])
    issue = doc["verification"]["issues"][0]
    assert issue["resolved"] is True
    assert issue["corrections"][0]["suggested_value"] == "USD 12,000"

    unknown = await client.post(
        f"/api/verifications/{verification['id']}/issues/nope/corrections/suggest",
        headers=p.importer_h,
    )
    assert unknown.status_code == 404


async def test_failures_are_sanitised_and_retryable(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    ai.on("POST", VERIFY_URL, status=500, body={"secret": "stack trace with key sk-123"})
    p, rid = await _submitted(client, db)
    doc = (await _documents(client, p.importer_h, rid))[0]
    queued = await client.post(f"/api/documents/{doc['id']}/verify", headers=p.importer_h)
    job = (await client.get(f"/api/ai-jobs/{queued.json()['id']}", headers=p.importer_h)).json()
    assert job["status"] == "FAILED"
    assert job["error_code"] == "HTTP_ERROR"
    assert "sk-123" not in (job["error_message"] or "")
    assert "ai.test" not in (job["error_message"] or "")
    doc = next(d for d in await _documents(client, p.importer_h, rid) if d["id"] == doc["id"])
    assert doc["verification"]["status"] == "FAILED"

    ai.on("POST", VERIFY_URL, body={"status": "Something odd"})
    retry = await client.post(f"/api/ai-jobs/{job['id']}/retry", headers=p.importer_h)
    assert retry.status_code == 202
    again = (await client.get(f"/api/ai-jobs/{retry.json()['id']}", headers=p.importer_h)).json()
    assert again["attempt"] == 2
    assert again["status"] == "FAILED" and again["error_code"] == "UNSUPPORTED_RESPONSE"

    ai.on("POST", VERIFY_URL, body=verified())
    third = await client.post(f"/api/ai-jobs/{again['id']}/retry", headers=p.importer_h)
    final = (await client.get(f"/api/ai-jobs/{third.json()['id']}", headers=p.importer_h)).json()
    assert final["status"] == "SUCCEEDED"
    succeeded = await client.post(f"/api/ai-jobs/{final['id']}/retry", headers=p.importer_h)
    assert succeeded.status_code == 409


async def test_repeated_failures_alert_administrators(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    ai.on("POST", VERIFY_URL, status=502)
    p, rid = await _submitted(client, db)
    docs = await _documents(client, p.importer_h, rid)
    for _ in range(3):
        for doc in docs:
            await client.post(f"/api/documents/{doc['id']}/verify", headers=p.importer_h)
    alerts = list(
        await db.scalars(
            select(Notification).where(
                Notification.recipient_id == p.admin.id,
                Notification.kind == "ai_service_failing",
            )
        )
    )
    assert len(alerts) == 1  # deduplicated per service per hour


async def test_human_review_payment_and_status(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    ai.on("POST", VERIFY_URL, body=verified([ISSUE], status="Issues Found"))
    ai.on("POST", REVIEW_URL + "/quote", body={"quoteId": "q-1", "fee": 999, "paymentUrl": "x"})
    ai.on("POST", REVIEW_URL + "/requests", body={"id": "rev-1", "status": "Assigned"})
    ai.on(
        "GET",
        REVIEW_URL + "/requests/rev-1",
        body={"id": "rev-1", "status": "Completed", "reviewer": "A. Karim", "comments": "Fixed."},
    )
    p, rid = await _submitted(client, db)
    doc = (await _documents(client, p.importer_h, rid))[0]
    await client.post(f"/api/documents/{doc['id']}/verify", headers=p.importer_h)
    doc = next(d for d in await _documents(client, p.importer_h, rid) if d["id"] == doc["id"])
    verification_id = doc["verification"]["id"]

    quote = await client.post(
        "/api/human-reviews/quote",
        json={"document_id": doc["id"], "issue_id": "iss-1"},
        headers=p.importer_h,
    )
    assert quote.json() == {"fee": 20000, "currency": "BDT"}  # Tradexa's fee, not the service's

    body = {
        "document_id": doc["id"],
        "verification_id": verification_id,
        "issue_id": "iss-1",
        "method": "bKash",
    }
    failed = await client.post(
        "/api/human-reviews", json={**body, "simulate_failure": True}, headers=p.importer_h
    )
    assert failed.status_code == 402

    headers = {**p.importer_h, "Idempotency-Key": "review-key-1"}
    paid = await client.post("/api/human-reviews", json=body, headers=headers)
    assert paid.status_code == 201, paid.text
    review = paid.json()
    assert review["fee"] == 20000

    repeat = await client.post("/api/human-reviews", json=body, headers=headers)
    assert repeat.json()["id"] == review["id"]  # same key, same review, no second charge
    payments = list(
        await db.scalars(select(Payment).where(Payment.purpose == PaymentPurpose.HUMAN_REVIEW))
    )
    assert len([x for x in payments if x.status.value == "SUCCEEDED"]) == 1
    assert all(x.is_test for x in payments)

    current = await client.get(f"/api/human-reviews/{review['id']}", headers=p.importer_h)
    assert current.json()["status"] == "ASSIGNED"
    refreshed = await client.post(
        f"/api/human-reviews/{review['id']}/refresh", headers=p.importer_h
    )
    assert refreshed.status_code == 202
    current = await client.get(f"/api/human-reviews/{review['id']}", headers=p.importer_h)
    assert current.json()["status"] == "COMPLETED"
    assert current.json()["reviewer"] == "A. Karim"
    doc = next(d for d in await _documents(client, p.importer_h, rid) if d["id"] == doc["id"])
    assert doc["verification"]["issues"][0]["resolved"] is True
    assert (
        await client.get(f"/api/human-reviews/{review['id']}", headers=p.agent_h)
    ).status_code == 404


async def test_bill_of_entry_ai_draft(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    fields = [
        {
            "key": "hsCode",
            "value": "5205.11",
            "confidence": 0.9,
            "sourceDocument": "Commercial Invoice",
        },
        {"key": "currency", "value": "USD", "confidence": 2},
    ]
    ai.on(
        "POST",
        BOE_URL,
        body={
            "fields": fields,
            "missingInformation": [{"field": "lcNumber", "explanation": "No LC uploaded."}],
            "inconsistencies": [],
            "draftId": "d-1",
        },
    )
    p, rid = await _submitted(client, db)
    aid = (
        await client.post(
            f"/api/import-requests/{rid}/assignment",
            json={"agent_id": str(p.agent.id)},
            headers=p.importer_h,
        )
    ).json()["id"]
    early = await client.post(f"/api/assignments/{aid}/bill-of-entry/ai-draft", headers=p.agent_h)
    assert early.status_code == 409
    await client.post(f"/api/assignments/{aid}/accept", headers=p.agent_h)

    queued = await client.post(f"/api/assignments/{aid}/bill-of-entry/ai-draft", headers=p.agent_h)
    assert queued.status_code == 202, queued.text
    drafts = (await client.get(f"/api/assignments/{aid}/bill-of-entry", headers=p.agent_h)).json()
    assert len(drafts) == 1 and drafts[0]["kind"] == "AI_DRAFT"
    by_key = {f["key"]: f for f in drafts[0]["fields"]}
    assert len(by_key) == len(BOE_FIELDS)
    assert by_key["hsCode"]["aiValue"] == "5205.11"
    assert by_key["currency"]["confidence"] is None  # out of range is dropped
    assert drafts[0]["missing_information"][0]["field"] == "lcNumber"

    # The agent's revision keeps the AI value next to the edited one.
    revised = await client.post(
        f"/api/assignments/{aid}/bill-of-entry",
        json={"fields": [{"key": "hsCode", "value": "5205.12"}]},
        headers=p.agent_h,
    )
    latest = {f["key"]: f for f in revised.json()[-1]["fields"]}
    assert latest["hsCode"]["value"] == "5205.12" and latest["hsCode"]["aiValue"] == "5205.11"


async def test_stale_jobs_time_out(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, rid = await _submitted(client, db)
    job = AiJob(
        kind="DOCUMENT_VERIFICATION",
        status=AiJobStatus.RUNNING,
        service="document_verification",
        requested_by=p.importer.id,
        payload={},
        queued_at=now_utc() - timedelta(hours=1),
        started_at=now_utc() - timedelta(hours=1),
    )
    db.add(job)
    await db.commit()
    assert await jobs.timeout_stale_jobs() >= 1
    await db.refresh(job)
    assert job.status is AiJobStatus.TIMED_OUT
    del rid


async def test_admin_ai_monitoring(
    client: httpx.AsyncClient, db: AsyncSession, ai: FakeServices
) -> None:
    ai.on("POST", VERIFY_URL, body=verified())
    p, rid = await _submitted(client, db)
    await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    status = await client.get("/api/admin/ai/status", headers=p.admin_h)
    assert status.status_code == 200
    verification = next(s for s in status.json() if s["service"] == "document_verification")
    assert verification["configured"] is True
    assert verification["jobs_24h"].get("SUCCEEDED") == 2
    listed = await client.get(
        "/api/admin/ai/jobs", params={"status": "SUCCEEDED"}, headers=p.admin_h
    )
    assert listed.json()["total"] == 2
    assert "payload" not in listed.json()["items"][0]
    # Non-admins can't see it.
    assert (await client.get("/api/admin/ai/jobs", headers=p.importer_h)).status_code == 403
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "ai.job_queued"))
    assert audit is not None
