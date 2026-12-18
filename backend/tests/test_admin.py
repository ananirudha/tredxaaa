import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Role, VerificationStatus
from tests.conftest import Mailbox, auth_headers, make_user


async def setup_queue(db: AsyncSession) -> tuple[str, str]:
    await make_user(
        db, "admin@tradexa.local", role=Role.ADMINISTRATOR, status=VerificationStatus.VERIFIED
    )
    applicant = await make_user(
        db,
        "applicant@example.com",
        role=Role.CNF_AGENT,
        status=VerificationStatus.PENDING_VERIFICATION,
        company_name="Eastern C&F Services",
    )
    return "admin@tradexa.local", str(applicant.id)


async def test_admin_endpoints_require_administrator(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    _, applicant_id = await setup_queue(db)
    await make_user(db, "importer@example.com")
    await make_user(db, "dev@tradexa.local", role=Role.DEVELOPER)

    assert (await client.get("/api/admin/users")).status_code == 401
    for email in ("importer@example.com", "dev@tradexa.local"):
        headers = await auth_headers(client, email)
        assert (await client.get("/api/admin/users", headers=headers)).status_code == 403
        approve = await client.post(f"/api/admin/users/{applicant_id}/approve", headers=headers)
        assert approve.status_code == 403
        reject = await client.post(
            f"/api/admin/users/{applicant_id}/reject", json={"reason": "No"}, headers=headers
        )
        assert reject.status_code == 403


async def test_list_queue(client: httpx.AsyncClient, db: AsyncSession) -> None:
    admin, _ = await setup_queue(db)
    headers = await auth_headers(client, admin)
    response = await client.get(
        "/api/admin/users",
        params={"status": "PENDING_VERIFICATION", "role": "C&F Agent", "q": "eastern"},
        headers=headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1 and body["page"] == 1
    assert body["items"][0]["email"] == "applicant@example.com"
    assert body["items"][0]["role"] == "C&F Agent"

    empty = await client.get("/api/admin/users", params={"q": "nobody"}, headers=headers)
    assert empty.json()["total"] == 0
    bad = await client.get("/api/admin/users", params={"size": 500}, headers=headers)
    assert bad.status_code == 422


async def test_approve(client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox) -> None:
    admin, applicant_id = await setup_queue(db)
    headers = await auth_headers(client, admin)
    response = await client.post(f"/api/admin/users/{applicant_id}/approve", headers=headers)
    assert response.status_code == 200
    assert response.json()["verification_status"] == "APPROVED"
    assert mailbox.last("applicant@example.com").template == "approved.html"
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "admin.user_approved"))
    assert audit is not None and str(audit.target_user_id) == applicant_id

    again = await client.post(f"/api/admin/users/{applicant_id}/approve", headers=headers)
    assert again.status_code == 409


async def test_reject(client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox) -> None:
    admin, applicant_id = await setup_queue(db)
    headers = await auth_headers(client, admin)
    response = await client.post(
        f"/api/admin/users/{applicant_id}/reject",
        json={"reason": "Trade licence <b>expired</b>"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["verification_status"] == "REJECTED"
    mail = mailbox.last("applicant@example.com")
    assert mail.template == "rejected.html"
    from app.services.email_service import render

    html = render(mail.template, {"subject": mail.subject, **mail.context})
    assert "&lt;b&gt;expired&lt;/b&gt;" in html  # the reason is escaped

    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "admin.user_rejected"))
    assert audit is not None and audit.details["reason"] == "Trade licence <b>expired</b>"

    login = await client.post(
        "/api/auth/login",
        json={"email": "applicant@example.com", "password": "Str0ng!Pass"},
    )
    assert login.json()["error"]["code"] == "ACCOUNT_REJECTED"


async def test_reject_requires_reason(client: httpx.AsyncClient, db: AsyncSession) -> None:
    admin, applicant_id = await setup_queue(db)
    response = await client.post(
        f"/api/admin/users/{applicant_id}/reject",
        json={"reason": ""},
        headers=await auth_headers(client, admin),
    )
    assert response.status_code == 422
