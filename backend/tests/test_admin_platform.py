"""Administrator platform: verification queue, request changes and resubmission, account
actions, overview, audit, reports, settings, trades, complaints, reviews, notifications."""

import csv
import io
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import now_utc
from app.models import (
    AccountStatus,
    ApplicationReview,
    AuditLog,
    CnfAssignment,
    Notification,
    Role,
    User,
    VerificationStatus,
)
from tests.conftest import Mailbox, auth_headers, make_application, make_user
from tests.test_applications import BASE, applicant, fill_steps, upload
from tests.trade_helpers import create_request, setup_parties, upload_required

PDF = b"%PDF-1.7\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"


async def _admin(client: httpx.AsyncClient, db: AsyncSession) -> dict[str, str]:
    await make_user(db, "admin@tradexa.local", role=Role.ADMINISTRATOR)
    return await auth_headers(client, "admin@tradexa.local")


async def _submitted_applicant(
    client: httpx.AsyncClient, db: AsyncSession
) -> tuple[dict[str, str], dict[str, Any]]:
    headers = await applicant(client, db)
    await fill_steps(client, headers)
    await client.post(f"{BASE}/payments", json={"method": "bKash"}, headers=headers)
    submitted = await client.post(f"{BASE}/submit", headers=headers)
    assert submitted.status_code == 200, submitted.text
    body: dict[str, Any] = submitted.json()
    return headers, body


# ---- verification queue -----------------------------------------------------------------------


async def test_queue_tabs_counts_and_detail(client: httpx.AsyncClient, db: AsyncSession) -> None:
    admin_h = await _admin(client, db)
    _, application = await _submitted_applicant(client, db)
    draft_user = await make_user(
        db, "draft@example.com", status=VerificationStatus.PENDING_VERIFICATION
    )
    from app.models import ApplicationStatus

    await make_application(db, draft_user, status=ApplicationStatus.DRAFT)

    queue = await client.get("/api/admin/applications", headers=admin_h)
    assert queue.status_code == 200
    body = queue.json()
    assert body["counts"]["SUBMITTED"] == 1 and body["counts"]["DRAFT"] == 1
    row = body["items"][0]
    assert row["reference"] == application["reference"]
    assert row["payment_status"] == "TEST_PAID"
    assert row["document_count"] == 3

    drafts = await client.get("/api/admin/applications", params={"tab": "DRAFT"}, headers=admin_h)
    assert drafts.json()["items"][0]["applicant_email"] == "draft@example.com"
    search = await client.get("/api/admin/applications", params={"q": "IRC-2026"}, headers=admin_h)
    assert search.json()["total"] == 1

    detail = await client.get(f"/api/admin/applications/{application['id']}", headers=admin_h)
    assert detail.status_code == 200
    assert detail.json()["applicant"]["email"] == "rahim@example.com"
    assert detail.json()["extraction"]["available"] is False
    doc = await client.get(
        f"/api/admin/applications/{application['id']}/documents/LICENCE", headers=admin_h
    )
    assert doc.status_code == 200 and doc.content == PDF


async def test_request_changes_and_resubmit(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    admin_h = await _admin(client, db)
    headers, application = await _submitted_applicant(client, db)
    url = f"/api/admin/applications/{application['id']}/request-changes"

    bad = await client.post(url, json={"message": "Fix", "steps": [9]}, headers=admin_h)
    assert bad.status_code == 422
    response = await client.post(
        url,
        json={"message": "The licence scan is blurry.", "documents": ["LICENCE"], "steps": [4]},
        headers=admin_h,
    )
    assert response.status_code == 200, response.text
    assert response.json()["application"]["status"] == "CHANGES_REQUESTED"
    assert response.json()["history"][0]["decision"] == "CHANGES_REQUESTED"
    assert mailbox.last("rahim@example.com").template == "changes_requested.html"
    twice = await client.post(url, json={"message": "Again please"}, headers=admin_h)
    assert twice.status_code == 409

    mine = (await client.get(BASE, headers=headers)).json()
    assert mine["status"] == "CHANGES_REQUESTED"
    assert mine["changes_requested"]["documents"] == ["LICENCE"]
    assert sorted(mine["changes_requested"]["steps"]) == [4, 5]
    note = await db.scalar(
        select(Notification).where(Notification.kind == "application_changes_requested")
    )
    assert note is not None

    # Resubmitting without re-uploading the requested document is refused.
    early = await client.post(f"{BASE}/submit", headers=headers)
    assert early.status_code == 409
    await upload(client, headers, "LICENCE", PDF + b"new")
    resubmitted = await client.post(f"{BASE}/submit", headers=headers)
    assert resubmitted.status_code == 200, resubmitted.text
    assert resubmitted.json()["status"] == "SUBMITTED"
    assert resubmitted.json()["reference"] == application["reference"]  # same reference
    assert resubmitted.json()["resubmitted_at"] is not None
    payments = (await client.get(BASE, headers=headers)).json()
    assert payments["can_pay"] is False  # no second charge

    decisions = list(await db.scalars(select(ApplicationReview.decision)))
    assert [d.value for d in decisions].count("RESUBMITTED") == 1
    admin_alert = await db.scalar(
        select(Notification).where(Notification.kind == "application_resubmitted")
    )
    assert admin_alert is not None


async def test_rejected_application_can_be_reopened(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    admin_h = await _admin(client, db)
    _, application = await _submitted_applicant(client, db)
    user = await db.scalar(select(User).where(User.email == "rahim@example.com"))
    assert user is not None
    rejected = await client.post(
        f"/api/admin/users/{user.id}/reject", json={"reason": "Expired licence"}, headers=admin_h
    )
    assert rejected.status_code == 200
    again = await client.post(
        f"/api/admin/users/{user.id}/reject", json={"reason": "Twice"}, headers=admin_h
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "APPLICATION_ALREADY_DECIDED"

    reopened = await client.post(
        f"/api/admin/applications/{application['id']}/request-changes",
        json={"message": "Upload the renewed licence.", "documents": ["LICENCE"]},
        headers=admin_h,
    )
    assert reopened.status_code == 200
    await db.refresh(user)
    assert user.verification_status is VerificationStatus.PENDING_VERIFICATION
    # The applicant can log in again to fix it.
    assert (await auth_headers(client, "rahim@example.com"))["Authorization"]


async def test_second_decision_is_refused(client: httpx.AsyncClient, db: AsyncSession) -> None:
    """Two administrators with the same application open: the second decision gets 409.
    (Simultaneous requests are serialised by the row lock taken in each decision.)"""
    admin_h = await _admin(client, db)
    await _submitted_applicant(client, db)
    user = await db.scalar(select(User).where(User.email == "rahim@example.com"))
    assert user is not None
    approve = await client.post(f"/api/admin/users/{user.id}/approve", headers=admin_h)
    assert approve.status_code == 200
    late = await client.post(f"/api/admin/users/{user.id}/approve", headers=admin_h)
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "APPLICATION_ALREADY_DECIDED"


# ---- account actions --------------------------------------------------------------------------


async def test_suspend_reactivate_deactivate(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await client.post(
        f"/api/import-requests/{rid}/assignment",
        json={"agent_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    url = f"/api/admin/users/{p.agent.id}"
    no_reason = await client.post(f"{url}/suspend", json={"reason": ""}, headers=p.admin_h)
    assert no_reason.status_code == 422
    suspended = await client.post(
        f"{url}/suspend", json={"reason": "Fraud investigation"}, headers=p.admin_h
    )
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["account_status"] == "SUSPENDED"
    # The agent's session stops working at once, and login says why.
    assert (await client.get("/api/users/me", headers=p.agent_h)).status_code == 401
    login = await client.post(
        "/api/auth/login", json={"email": "agent@example.com", "password": "Str0ng!Pass"}
    )
    assert login.json()["error"]["code"] == "ACCOUNT_SUSPENDED"
    # Importers with active assignments are told.
    told = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.importer.id, Notification.kind == "agent_suspended"
        )
    )
    assert told is not None

    reactivated = await client.post(
        f"{url}/reactivate", json={"reason": "Cleared"}, headers=p.admin_h
    )
    assert reactivated.json()["account_status"] == "ACTIVE"
    deactivated = await client.post(
        f"{url}/deactivate", json={"reason": "Closed business"}, headers=p.admin_h
    )
    assert deactivated.json()["account_status"] == "DEACTIVATED"
    actions = set(
        await db.scalars(select(AuditLog.action).where(AuditLog.target_user_id == p.agent.id))
    )
    assert {"admin.user_suspended", "admin.user_reactivated", "admin.user_deactivated"} <= actions


async def test_admin_cannot_act_on_self_or_staff(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    admin_h = await _admin(client, db)
    admin = await db.scalar(select(User).where(User.email == "admin@tradexa.local"))
    other = await make_user(db, "admin2@tradexa.local", role=Role.ADMINISTRATOR)
    dev = await make_user(db, "dev@tradexa.local", role=Role.DEVELOPER)
    assert admin is not None
    for target in (admin.id, other.id, dev.id):
        response = await client.post(
            f"/api/admin/users/{target}/suspend", json={"reason": "Testing"}, headers=admin_h
        )
        assert response.status_code == 403


async def test_last_admin_cannot_deactivate_themselves(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    admin_h = await _admin(client, db)
    response = await client.request(
        "DELETE", "/api/users/me", json={"password": "Str0ng!Pass"}, headers=admin_h
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "LAST_ADMINISTRATOR"


async def test_user_list_filters_and_detail(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    listed = await client.get(
        "/api/admin/users", params={"role": "C&F Agent", "sort": "-created_at"}, headers=p.admin_h
    )
    assert listed.status_code == 200
    item = listed.json()["items"][0]
    assert item["email"] == "agent@example.com"
    assert item["account_status"] == "ACTIVE"
    assert item["application_status"] == "APPROVED"
    assert "last_login_at" in item
    none = await client.get(
        "/api/admin/users", params={"application_status": "NONE"}, headers=p.admin_h
    )
    assert "agent@example.com" not in [u["email"] for u in none.json()["items"]]

    detail = await client.get(f"/api/admin/users/{p.agent.id}", headers=p.admin_h)
    assert detail.status_code == 200
    assert detail.json()["application"]["reference"] == "TRX-2026-910001"
    assert detail.json()["active_sessions"] >= 1


# ---- overview, audit, reports ------------------------------------------------------------------


async def test_overview(client: httpx.AsyncClient, db: AsyncSession) -> None:
    admin_h = await _admin(client, db)
    await _submitted_applicant(client, db)
    response = await client.get("/api/admin/overview", headers=admin_h)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applications"]["SUBMITTED"] == 1
    assert body["oldest_waiting"][0]["reference"].startswith("TRX-")
    assert body["payments"]["test"]["REGISTRATION"]["count"] == 1
    assert body["payments"]["real"] == {}
    bad = await client.get(
        "/api/admin/overview", params={"from": "2026-05-01", "to": "2026-01-01"}, headers=admin_h
    )
    assert bad.status_code == 422


async def test_audit_viewer_and_csv_export(client: httpx.AsyncClient, db: AsyncSession) -> None:
    admin_h = await _admin(client, db)
    await make_user(db, "evil@example.com", first_name="=HYPERLINK(1)")
    await client.post(
        "/api/auth/login", json={"email": "evil@example.com", "password": "Wrong!Pass1"}
    )
    evil = await auth_headers(client, "evil@example.com")
    assert evil
    listing = await client.get("/api/admin/audit", params={"action": "auth.*"}, headers=admin_h)
    assert listing.status_code == 200
    actions = {e["action"] for e in listing.json()["items"]}
    assert "auth.login_failed" in actions
    failed = await client.get("/api/admin/audit", params={"outcome": "FAILURE"}, headers=admin_h)
    assert all(e["outcome"] == "FAILURE" for e in failed.json()["items"])

    export = await client.get("/api/admin/audit/export", headers=admin_h)
    assert export.status_code == 200
    rows = list(csv.reader(io.StringIO(export.content.decode("utf-8-sig"))))
    assert rows[0][0] == "Time (UTC)"
    flat = [cell for row in rows[1:] for cell in row]
    assert not any(cell.startswith("=") for cell in flat)
    exported = await db.scalar(select(AuditLog).where(AuditLog.action == "admin.audit_exported"))
    assert exported is not None


async def test_audit_log_is_append_only(db: AsyncSession) -> None:
    await make_user(db, "x@example.com")
    row = AuditLog(action="test.event", details={})
    db.add(row)
    await db.commit()
    with pytest.raises(DBAPIError):
        async with db.begin_nested():
            await db.execute(text("UPDATE audit_logs SET action = 'changed'"))
    with pytest.raises(DBAPIError):
        async with db.begin_nested():
            await db.execute(text("DELETE FROM audit_logs"))


@pytest.mark.parametrize("name", ["platform", "trade", "revenue", "reviews", "complaints"])
async def test_reports_and_exports(client: httpx.AsyncClient, db: AsyncSession, name: str) -> None:
    admin_h = await _admin(client, db)
    await _submitted_applicant(client, db)
    report = await client.get(f"/api/admin/reports/{name}", headers=admin_h)
    assert report.status_code == 200, report.text
    assert report.json()["tables"]
    csv_export = await client.get(
        f"/api/admin/reports/{name}/export", params={"format": "csv"}, headers=admin_h
    )
    assert csv_export.status_code == 200
    assert csv_export.headers["content-type"].startswith("text/csv")
    xlsx = await client.get(
        f"/api/admin/reports/{name}/export", params={"format": "xlsx"}, headers=admin_h
    )
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    if name == "revenue":
        summary = report.json()["summary"]
        assert summary["revenue"] == 0 and summary["test_payments_total"] > 0
        assert report.json()["unavailable"][0]["item"] == "Refunds"
    assert (await client.get("/api/admin/reports/nope", headers=admin_h)).status_code == 404


# ---- settings ---------------------------------------------------------------------------------


async def test_settings_update_with_optimistic_lock(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    admin_h = await _admin(client, db)
    settings = (await client.get("/api/admin/settings", headers=admin_h)).json()
    fee = next(s for s in settings if s["key"] == "registration_fee_minor")
    assert fee["updated_at"] is None

    bad = await client.put(
        "/api/admin/settings/registration_fee_minor", json={"value": -5}, headers=admin_h
    )
    assert bad.status_code == 422
    changed = await client.put(
        "/api/admin/settings/registration_fee_minor",
        json={"value": 150000, "expected_updated_at": None},
        headers=admin_h,
    )
    assert changed.status_code == 200, changed.text
    stale = await client.put(
        "/api/admin/settings/registration_fee_minor",
        json={"value": 120000, "expected_updated_at": None},
        headers=admin_h,
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "SETTING_CHANGED"
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "admin.setting_changed"))
    assert audit is not None and audit.details["new"] == 150000

    # The new fee is what applicants see.
    requirements = await client.get("/api/applications/requirements")
    assert requirements.json()["fee_amount"] == 150000

    system = await client.get("/api/admin/system", headers=admin_h)
    assert system.json()["payment_provider_is_mock"] is True


# ---- trades, complaints, reviews ----------------------------------------------------------------


async def test_trade_monitoring_flags_notes_and_documents(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    listing = await upload_required(client, p.importer_h, rid)
    aid = (
        await client.post(
            f"/api/import-requests/{rid}/assignment",
            json={"agent_id": str(p.agent.id)},
            headers=p.importer_h,
        )
    ).json()["id"]
    # Make the assignment look 5 days old: past the 3-day acceptance flag.
    assignment = await db.get(CnfAssignment, aid)
    assert assignment is not None
    assignment.authorized_at = now_utc() - timedelta(days=5)
    await db.commit()

    trades = await client.get("/api/admin/trades", headers=p.admin_h)
    assert trades.status_code == 200, trades.text
    row = trades.json()["items"][0]
    assert row["flags"] == ["acceptance_overdue"]
    assert row["assignment_status"] == "AWAITING_ACCEPTANCE"
    assert row["documents_missing"] == 0
    flagged = await client.get("/api/admin/trades", params={"flagged": True}, headers=p.admin_h)
    assert flagged.json()["total"] == 1

    note = await client.post(
        f"/api/admin/trades/{rid}/notes", json={"note": "Called the agent."}, headers=p.admin_h
    )
    assert note.status_code == 204
    detail = await client.get(f"/api/admin/trades/{rid}", headers=p.admin_h)
    assert detail.json()["notes"][0]["note"] == "Called the agent."

    doc = listing["documents"][0]
    file_url = f"/api/admin/documents/{doc['id']}/versions/{doc['current_version_id']}/file"
    assert (await client.get(file_url, headers=p.admin_h)).status_code == 422  # reason needed
    opened = await client.get(file_url, params={"reason": "Complaint review"}, headers=p.admin_h)
    assert opened.status_code == 200
    audit = await db.scalar(
        select(AuditLog).where(AuditLog.action == "admin.trade_document_viewed")
    )
    assert audit is not None and audit.details["reason"] == "Complaint review"

    from app.services import periodic

    first = await periodic.run_once()
    second = await periodic.run_once()
    assert first is not None and first["trade_flags"] == 1
    assert second is not None and second["trade_flags"] == 0  # deduplicated

    await client.post(f"/api/assignments/{aid}/accept", headers=p.agent_h)
    cancelled = await client.post(
        f"/api/admin/assignments/{aid}/cancel",
        json={"reason": "Complaint upheld"},
        headers=p.admin_h,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "CANCELLED"


async def test_complaint_handling_and_review_moderation(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    untargeted = await client.post(
        "/api/complaints",
        json={"category": "OTHER", "description": "Something is wrong somewhere."},
        headers=p.importer_h,
    )
    assert untargeted.status_code == 422
    complaint = await client.post(
        "/api/complaints",
        json={
            "category": "OTHER",
            "description": "The exporter details look suspicious.",
            "import_request_id": rid,
        },
        headers=p.importer_h,
    )
    assert complaint.status_code == 201, complaint.text
    cid = complaint.json()["id"]
    listing = await client.get("/api/admin/complaints", headers=p.admin_h)
    assert listing.json()["items"][0]["id"] == cid
    assigned = await client.post(f"/api/admin/complaints/{cid}/assign", headers=p.admin_h)
    assert assigned.json()["status"] == "IN_REVIEW"
    await client.post(
        f"/api/admin/complaints/{cid}/notes", json={"note": "Checked logs."}, headers=p.admin_h
    )
    no_note = await client.post(
        f"/api/admin/complaints/{cid}/status", json={"status": "RESOLVED"}, headers=p.admin_h
    )
    assert no_note.status_code == 422
    resolved = await client.post(
        f"/api/admin/complaints/{cid}/status",
        json={"status": "RESOLVED", "note": "No issue found."},
        headers=p.admin_h,
    )
    assert resolved.json()["status"] == "RESOLVED"
    detail = await client.get(f"/api/admin/complaints/{cid}", headers=p.admin_h)
    assert [e["kind"] for e in detail.json()["events"]][:2] == ["CREATED", "STATUS"]
    told = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.importer.id, Notification.kind == "complaint_update"
        )
    )
    assert told is not None

    reviews = await client.get("/api/admin/reviews", headers=p.admin_h)
    assert reviews.json()["total"] == 0


# ---- notifications and sessions ---------------------------------------------------------------


async def test_notifications_api(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await client.post(
        f"/api/import-requests/{rid}/assignment",
        json={"agent_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    count = await client.get("/api/notifications/unread-count", headers=p.agent_h)
    assert count.json()["unread"] == 1
    listing = await client.get("/api/notifications", headers=p.agent_h)
    item = listing.json()["items"][0]
    assert item["kind"] == "assignment_authorized"
    # Someone else can't mark it read.
    assert (
        await client.post(f"/api/notifications/{item['id']}/read", headers=p.importer_h)
    ).status_code == 404
    read = await client.post(f"/api/notifications/{item['id']}/read", headers=p.agent_h)
    assert read.json()["read_at"] is not None
    await client.post("/api/notifications/read-all", headers=p.agent_h)
    assert (await client.get("/api/notifications/unread-count", headers=p.agent_h)).json()[
        "unread"
    ] == 0

    prefs = await client.get("/api/users/me/notification-preferences", headers=p.agent_h)
    assert prefs.status_code == 200
    kinds = {x["kind"] for x in prefs.json()}
    assert "assignment_authorized" in kinds and "application_decision" not in kinds
    off = await client.put(
        "/api/users/me/notification-preferences",
        json={"email": {"assignment_authorized": False}},
        headers=p.agent_h,
    )
    assert next(x for x in off.json() if x["kind"] == "assignment_authorized")["email"] is False


async def test_sessions_list_and_revoke(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    first = await client.post(
        "/api/auth/login", json={"email": "user@example.com", "password": "Str0ng!Pass"}
    )
    headers = {"Authorization": f"Bearer {first.json()['access_token']}"}
    client.cookies.clear()
    await client.post(
        "/api/auth/login", json={"email": "user@example.com", "password": "Str0ng!Pass"}
    )
    sessions = await client.get("/api/auth/sessions", headers=headers)
    assert sessions.status_code == 200
    assert len(sessions.json()) == 2
    target = sessions.json()[0]["family_id"]
    revoked = await client.delete(f"/api/auth/sessions/{target}", headers=headers)
    assert revoked.status_code == 204
    after = await client.get("/api/auth/sessions", headers=headers)
    assert len(after.json()) == 1
    other = await make_user(db, "other@example.com")
    other_h = await auth_headers(client, "other@example.com")
    stolen = await client.delete(
        f"/api/auth/sessions/{after.json()[0]['family_id']}", headers=other_h
    )
    assert stolen.status_code == 404
    assert other.account_status is AccountStatus.ACTIVE
