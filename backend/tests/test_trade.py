"""Importer ↔ C&F agent trade workflow: requests, documents, assignments, Bill of Entry,
clearance stages, reviews and the access rules between parties."""

from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccountStatus,
    AuditLog,
    Notification,
    Role,
    TradeDocumentVersion,
    VerificationStatus,
)
from app.services.trade_constants import BOE_FIELDS
from tests.conftest import auth_headers, make_user
from tests.trade_helpers import (
    PDF,
    Parties,
    create_request,
    setup_parties,
    upload,
    upload_required,
)


async def test_trade_routes_need_a_verified_business(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    assert (await client.get("/api/import-requests")).status_code == 401
    await make_user(db, "pending@example.com", status=VerificationStatus.PENDING_VERIFICATION)
    headers = await auth_headers(client, "pending@example.com")
    response = await client.get("/api/import-requests", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "BUSINESS_NOT_VERIFIED"

    await make_user(db, "dev@tradexa.local", role=Role.DEVELOPER)
    dev = await auth_headers(client, "dev@tradexa.local")
    assert (await client.get("/api/import-requests", headers=dev)).status_code == 403


async def test_requirements_are_public(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/import-requests/requirements")
    assert response.status_code == 200
    body = response.json()
    assert "Commercial Invoice" in body["required_types"]
    assert "Other" not in body["required_types"]
    # No AI service is configured in tests, so Tradexa's built-in checks are used.
    assert body["verification_available"] is True
    assert body["verification_engine"] == "local"
    assert body["max_file_bytes"] == 20 * 1024 * 1024


async def test_create_list_update_and_cancel_request(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    created = await create_request(client, p.importer_h)
    assert created["reference"].startswith("IR-")
    assert created["port_of_entry"] == "Chattogram"
    assert created["importer_company"] == "Dhaka Imports Ltd"

    second = await create_request(client, p.importer_h, title="Steel coils")
    assert int(second["reference"][-6:]) == int(created["reference"][-6:]) + 1

    listed = await client.get("/api/import-requests", headers=p.importer_h)
    assert {r["id"] for r in listed.json()} == {created["id"], second["id"]}

    bad = await client.post(
        "/api/import-requests",
        json={"title": "x", "origin_country": "China", "port_of_entry": "Atlantis"},
        headers=p.importer_h,
    )
    assert bad.status_code == 422

    patched = await client.patch(
        f"/api/import-requests/{created['id']}",
        json={"title": "Cotton yarn, 25 tonnes", "port_of_entry": "MONGLA"},
        headers=p.importer_h,
    )
    assert patched.status_code == 200
    assert patched.json()["port_of_entry"] == "Mongla"

    # Another importer can't see it: 404, not 403.
    await make_user(db, "other@example.com", company_name="Other Ltd")
    other = await auth_headers(client, "other@example.com")
    assert (
        await client.get(f"/api/import-requests/{created['id']}", headers=other)
    ).status_code == 404

    cancelled = await client.post(
        f"/api/import-requests/{created['id']}/cancel",
        json={"reason": "Supplier withdrew"},
        headers=p.importer_h,
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"
    again = await client.patch(
        f"/api/import-requests/{created['id']}", json={"title": "New"}, headers=p.importer_h
    )
    assert again.status_code == 409


async def test_documents_versions_and_downloads(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    request = await create_request(client, p.importer_h)
    rid = request["id"]

    first = await upload(client, p.importer_h, rid, "Commercial Invoice")
    assert first.status_code == 200, first.text
    listing = first.json()
    assert listing["missing_types"] == ["Packing List"]
    doc = listing["documents"][0]
    assert doc["document_type"] == "Commercial Invoice"
    assert len(doc["versions"]) == 1

    # Uploading the same type again adds a second file of that type.
    same = await upload(client, p.importer_h, rid, "Commercial Invoice")
    assert same.status_code == 200
    invoices = [d for d in same.json()["documents"] if d["document_type"] == "Commercial Invoice"]
    assert len(invoices) == 2
    second = next(d for d in invoices if d["id"] != doc["id"])

    # Replacing a file adds a version to that document; the old versions stay.
    for content in (PDF + b"v2", PDF + b"v3"):
        replaced = await upload(
            client, p.importer_h, rid, "Commercial Invoice", content, replace=doc["id"]
        )
        assert replaced.status_code == 200, replaced.text
    versions = next(d for d in replaced.json()["documents"] if d["id"] == doc["id"])["versions"]
    assert [v["version"] for v in versions] == [1, 2, 3]
    assert (
        await client.delete(f"/api/documents/{second['id']}", headers=p.importer_h)
    ).status_code == 204
    wrong_type = await upload(client, p.importer_h, rid, "Packing List", replace=doc["id"])
    assert wrong_type.status_code == 422

    # Fake PDFs (wrong magic bytes) and unknown types are rejected.
    fake = await upload(client, p.importer_h, rid, "Packing List", b"MZ\x90\x00 not a pdf")
    assert fake.status_code == 415  # same rule as registration uploads
    unknown = await upload(client, p.importer_h, rid, "Recipe")
    assert unknown.status_code == 422

    # "Other" may be uploaded more than once.
    for _ in range(2):
        assert (await upload(client, p.importer_h, rid, "Other")).status_code == 200

    latest = versions[-1]
    download = await client.get(
        f"/api/documents/{doc['id']}/versions/{latest['id']}/file", headers=p.importer_h
    )
    assert download.status_code == 200 and download.content == PDF + b"v3"
    assert "attachment" in download.headers["content-disposition"]
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "trade.document_downloaded"))
    assert audit is not None and audit.details["reader_role"] == "IMPORTER"

    # The exporter and an unassigned agent can't read it.
    for headers in (p.exporter_h, p.agent_h):
        denied = await client.get(
            f"/api/documents/{doc['id']}/versions/{latest['id']}/file", headers=headers
        )
        assert denied.status_code == 404

    removed = await client.delete(f"/api/documents/{doc['id']}", headers=p.importer_h)
    assert removed.status_code == 204
    after = await client.get(f"/api/import-requests/{rid}/documents", headers=p.importer_h)
    assert "Commercial Invoice" in after.json()["missing_types"]
    # Versions are kept for the record.
    assert (
        await db.scalar(select(func.count()).where(TradeDocumentVersion.document_id == doc["id"]))
        == 3
    )


async def test_submit_needs_required_documents(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    early = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "DOCUMENTS_MISSING"
    await upload_required(client, p.importer_h, rid)
    ok = await client.post(f"/api/import-requests/{rid}/submit", headers=p.importer_h)
    assert ok.status_code == 200, ok.text
    # Without an AI service, one built-in verification run covers every document.
    assert [j["kind"] for j in ok.json()["jobs"]] == ["DOCUMENT_VERIFICATION"]
    assert ok.json()["import_request"]["submitted_at"] is not None


async def test_exporter_link_confirm_and_decline(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    found = await client.get("/api/exporters", params={"q": "shenzhen"}, headers=p.importer_h)
    assert [e["id"] for e in found.json()] == [str(p.exporter.id)]

    linked = await client.post(
        f"/api/import-requests/{rid}/exporter",
        json={"exporter_id": str(p.exporter.id)},
        headers=p.importer_h,
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["exporter_link"]["status"] == "PENDING_CONFIRMATION"
    note = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.exporter.id,
            Notification.kind == "exporter_link_requested",
        )
    )
    assert note is not None

    seen = await client.get("/api/exporter/import-requests", headers=p.exporter_h)
    assert [r["id"] for r in seen.json()] == [rid]
    # The exporter sees the summary, never the documents.
    assert "documents" not in seen.json()[0]

    confirmed = await client.post(
        f"/api/exporter/import-requests/{rid}/confirm", headers=p.exporter_h
    )
    assert confirmed.status_code == 204
    view = await client.get(f"/api/import-requests/{rid}", headers=p.importer_h)
    assert view.json()["exporter_link"]["status"] == "CONFIRMED"

    # Linking a non-exporter is refused.
    wrong = await client.post(
        f"/api/import-requests/{rid}/exporter",
        json={"exporter_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    assert wrong.status_code in (404, 422)


async def _assign(client: httpx.AsyncClient, p: Parties, rid: str) -> dict[str, Any]:
    response = await client.post(
        f"/api/import-requests/{rid}/assignment",
        json={"agent_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_agent_directory_and_assignment_lifecycle(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    agents = await client.get("/api/cnf-agents", headers=p.importer_h)
    assert agents.status_code == 200
    items = agents.json()["items"]
    assert [a["company"] for a in items] == ["Eastern C&F"]
    assert items[0]["customs_station"] == "Chattogram Custom House"
    assert "price" not in items[0]

    rid = (await create_request(client, p.importer_h))["id"]
    await upload_required(client, p.importer_h, rid)
    assignment = await _assign(client, p, rid)
    assert assignment["status"] == "AWAITING_ACCEPTANCE" and assignment["existing"] is False
    aid = assignment["id"]

    # Authorizing again returns the same assignment instead of a second one.
    again = await _assign(client, p, rid)
    assert again["id"] == aid and again["existing"] is True

    # Before acceptance the agent sees the document list, but no files.
    pre = await client.get(f"/api/assignments/{aid}/documents", headers=p.agent_h)
    assert pre.status_code == 200
    assert pre.json()["files_available"] is False
    doc = pre.json()["documents"][0]
    assert doc["versions"] == [] or all("id" in v for v in doc["versions"])
    listing = await client.get(f"/api/import-requests/{rid}/documents", headers=p.importer_h)
    importer_doc = listing.json()["documents"][0]
    blocked = await client.get(
        f"/api/documents/{importer_doc['id']}/versions/{importer_doc['current_version_id']}/file",
        headers=p.agent_h,
    )
    assert blocked.status_code == 404

    # A Bill of Entry can't be drafted before acceptance.
    early = await client.post(
        f"/api/assignments/{aid}/bill-of-entry", json={"fields": []}, headers=p.agent_h
    )
    assert early.status_code == 409
    assert early.json()["error"]["code"] == "ASSIGNMENT_NOT_ACCEPTED"

    # Only the agent can accept.
    assert (
        await client.post(f"/api/assignments/{aid}/accept", headers=p.importer_h)
    ).status_code == 404
    accepted = await client.post(f"/api/assignments/{aid}/accept", headers=p.agent_h)
    assert accepted.status_code == 200 and accepted.json()["status"] == "ACCEPTED"
    request = await client.get(f"/api/import-requests/{rid}", headers=p.importer_h)
    assert request.json()["status"] == "IN_CLEARANCE"
    answered = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.importer.id,
            Notification.kind == "assignment_answered",
        )
    )
    assert answered is not None

    # Now the agent can download the importer's documents.
    allowed = await client.get(
        f"/api/documents/{importer_doc['id']}/versions/{importer_doc['current_version_id']}/file",
        headers=p.agent_h,
    )
    assert allowed.status_code == 200

    # The importer can't cancel an accepted assignment.
    cancel = await client.post(
        f"/api/assignments/{aid}/cancel", json={"reason": "Changed mind"}, headers=p.importer_h
    )
    assert cancel.status_code == 409

    # A new version uploaded after acceptance shows as new to the agent until seen.
    await upload(
        client, p.importer_h, rid, "Commercial Invoice", PDF + b"v2", replace=importer_doc["id"]
    )
    docs = (await client.get(f"/api/assignments/{aid}/documents", headers=p.agent_h)).json()
    changed = next(d for d in docs["documents"] if d["id"] == importer_doc["id"])
    assert changed["new_since_seen"] is True
    seen = await client.post(
        f"/api/assignments/{aid}/documents/{importer_doc['id']}/seen", headers=p.agent_h
    )
    assert seen.status_code == 204
    docs = (await client.get(f"/api/assignments/{aid}/documents", headers=p.agent_h)).json()
    changed = next(d for d in docs["documents"] if d["id"] == importer_doc["id"])
    assert changed["new_since_seen"] is False


async def test_decline_and_cancel_pending_assignment(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    aid = (await _assign(client, p, rid))["id"]
    short = await client.post(
        f"/api/assignments/{aid}/decline", json={"reason": ""}, headers=p.agent_h
    )
    assert short.status_code == 422
    declined = await client.post(
        f"/api/assignments/{aid}/decline", json={"reason": "Fully booked"}, headers=p.agent_h
    )
    assert declined.status_code == 200 and declined.json()["status"] == "DECLINED"

    # After a decline the importer may authorize again (a new assignment).
    second = await _assign(client, p, rid)
    assert second["id"] != aid and second["existing"] is False
    cancelled = await client.post(
        f"/api/assignments/{second['id']}/cancel",
        json={"reason": "Found another agent"},
        headers=p.importer_h,
    )
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"


async def _accepted(client: httpx.AsyncClient, p: Parties) -> tuple[str, str]:
    rid = (await create_request(client, p.importer_h))["id"]
    await upload_required(client, p.importer_h, rid)
    aid = (await _assign(client, p, rid))["id"]
    assert (
        await client.post(f"/api/assignments/{aid}/accept", headers=p.agent_h)
    ).status_code == 200
    return rid, aid


def _all_fields(**overrides: str) -> list[dict[str, str]]:
    values = {f["key"]: "Filled" for f in BOE_FIELDS}
    values["currency"] = "USD"
    values.update(overrides)
    return [{"key": k, "value": v} for k, v in values.items()]


async def test_bill_of_entry_drafts_and_finalize(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid, aid = await _accepted(client, p)

    partial = await client.post(
        f"/api/assignments/{aid}/bill-of-entry",
        json={"kind": "MANUAL_DRAFT", "fields": [{"key": "hsCode", "value": "5205.11"}]},
        headers=p.agent_h,
    )
    assert partial.status_code == 200, partial.text
    assert [d["version"] for d in partial.json()] == [1]

    incomplete = await client.post(
        f"/api/assignments/{aid}/bill-of-entry/1/finalize", headers=p.agent_h
    )
    assert incomplete.status_code == 409
    assert incomplete.json()["error"]["code"] == "DRAFT_INCOMPLETE"

    bad_currency = await client.post(
        f"/api/assignments/{aid}/bill-of-entry",
        json={"fields": _all_fields(currency="DOLLARS")},
        headers=p.agent_h,
    )
    assert bad_currency.status_code == 422
    unknown = await client.post(
        f"/api/assignments/{aid}/bill-of-entry",
        json={"fields": [{"key": "favouriteColour", "value": "blue"}]},
        headers=p.agent_h,
    )
    assert unknown.status_code == 422

    full = await client.post(
        f"/api/assignments/{aid}/bill-of-entry",
        json={"fields": _all_fields()},
        headers=p.agent_h,
    )
    assert [d["version"] for d in full.json()] == [1, 2]

    stale = await client.post(f"/api/assignments/{aid}/bill-of-entry/1/finalize", headers=p.agent_h)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "DRAFT_NOT_LATEST"
    final = await client.post(f"/api/assignments/{aid}/bill-of-entry/2/finalize", headers=p.agent_h)
    assert final.status_code == 200, final.text
    assert final.json()[-1]["kind"] == "FINALIZED"

    # Once finalized, no more drafts.
    late = await client.post(
        f"/api/assignments/{aid}/bill-of-entry", json={"fields": _all_fields()}, headers=p.agent_h
    )
    assert late.status_code == 409

    # The importer can read the drafts, but not write them.
    read = await client.get(f"/api/assignments/{aid}/bill-of-entry", headers=p.importer_h)
    assert read.status_code == 200 and len(read.json()) == 3
    write = await client.post(
        f"/api/assignments/{aid}/bill-of-entry", json={"fields": []}, headers=p.importer_h
    )
    assert write.status_code == 404
    finalized = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.importer.id, Notification.kind == "boe_finalized"
        )
    )
    assert finalized is not None
    del rid


async def _clearance_doc(client: httpx.AsyncClient, p: Parties, aid: str, label: str) -> str:
    response = await client.post(
        f"/api/assignments/{aid}/clearance-documents",
        data={"document_type": label},
        files={"file": ("doc.pdf", PDF, "application/pdf")},
        headers=p.agent_h,
    )
    assert response.status_code == 200, response.text
    docs = response.json()["clearance_documents"]
    return str(next(d["id"] for d in docs if d["document_type"] == label))


async def test_clearance_stages_complete_the_assignment_and_allow_a_review(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid, aid = await _accepted(client, p)

    missing = await client.post(
        f"/api/assignments/{aid}/status-updates",
        json={"stage": "Bill of Entry submitted to Customs"},
        headers=p.agent_h,
    )
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "STAGE_DOCUMENT_REQUIRED"

    boe = await _clearance_doc(client, p, aid, "Final Bill of Entry")
    ok = await client.post(
        f"/api/assignments/{aid}/status-updates",
        json={"stage": "Bill of Entry submitted to Customs", "document_ids": [boe]},
        headers=p.agent_h,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["latest_stage"] == "Bill of Entry submitted to Customs"

    # Physical inspection doesn't need a document.
    inspection = await client.post(
        f"/api/assignments/{aid}/status-updates",
        json={"stage": "Physical inspection", "note": "Container opened"},
        headers=p.agent_h,
    )
    assert inspection.status_code == 200

    # The importer can download clearance documents; the importer can't record stages.
    file = await client.get(
        f"/api/assignments/{aid}/clearance-documents/{boe}/file", headers=p.importer_h
    )
    assert file.status_code == 200 and file.content == PDF
    forbidden = await client.post(
        f"/api/assignments/{aid}/status-updates",
        json={"stage": "Physical inspection"},
        headers=p.importer_h,
    )
    assert forbidden.status_code == 404

    early_review = await client.post(
        f"/api/assignments/{aid}/review", json={"rating": 5}, headers=p.importer_h
    )
    assert early_review.status_code == 409

    gate = await _clearance_doc(client, p, aid, "Port Gate Pass")
    done = await client.post(
        f"/api/assignments/{aid}/status-updates",
        json={"stage": "Port gate pass issued", "document_ids": [gate]},
        headers=p.agent_h,
    )
    assert done.status_code == 200
    assert done.json()["status"] == "COMPLETED"
    request = await client.get(f"/api/import-requests/{rid}", headers=p.importer_h)
    assert request.json()["status"] == "COMPLETED"

    timeline = await client.get(f"/api/assignments/{aid}/timeline", headers=p.importer_h)
    assert timeline.status_code == 200
    assert len(timeline.json()) >= 4

    review = await client.post(
        f"/api/assignments/{aid}/review",
        json={"rating": 4, "comment": "Quick and clear."},
        headers=p.importer_h,
    )
    assert review.status_code == 201, review.text
    twice = await client.post(
        f"/api/assignments/{aid}/review", json={"rating": 5}, headers=p.importer_h
    )
    assert twice.status_code == 409
    bad = await client.post(
        f"/api/assignments/{aid}/review", json={"rating": 6}, headers=p.importer_h
    )
    assert bad.status_code == 422

    agents = await client.get("/api/cnf-agents", headers=p.importer_h)
    agent = agents.json()["items"][0]
    assert agent["average_rating"] == 4 and agent["review_count"] == 1
    assert agent["completed_assignments"] == 1


async def test_complaint_against_assignment(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    _, aid = await _accepted(client, p)
    complaint = await client.post(
        "/api/complaints",
        json={
            "category": "SERVICE_ISSUE",
            "description": "The agent stopped answering my calls.",
            "assignment_id": aid,
            "is_dispute": True,
        },
        headers=p.importer_h,
    )
    assert complaint.status_code == 201, complaint.text
    mine = await client.get("/api/complaints", headers=p.importer_h)
    assert [c["id"] for c in mine.json()] == [complaint.json()["id"]]
    # Someone outside the assignment can't file against it.
    await make_user(db, "other@example.com", company_name="Other Ltd")
    other = await auth_headers(client, "other@example.com")
    outsider = await client.post(
        "/api/complaints",
        json={"category": "OTHER", "description": "Something is wrong here.", "assignment_id": aid},
        headers=other,
    )
    assert outsider.status_code == 404
    admin_note = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.admin.id, Notification.kind == "complaint_opened"
        )
    )
    assert admin_note is not None


async def test_suspended_agent_is_hidden_and_blocked(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    p.agent.account_status = AccountStatus.SUSPENDED
    await db.commit()
    agents = await client.get("/api/cnf-agents", headers=p.importer_h)
    assert agents.json()["items"] == []
    assert (await client.get("/api/assignments", headers=p.agent_h)).status_code == 401
