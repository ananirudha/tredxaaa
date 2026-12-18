from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Role, User, VerificationStatus
from tests.conftest import Mailbox, make_user


def payload(**overrides: Any) -> dict[str, Any]:
    body = {
        "first_name": "Ayesha",
        "last_name": "Khan",
        "email": "ayesha@example.com",
        "password": "longenough",
        "account_type": "Importer",
        "accept_terms": True,
    }
    body.update(overrides)
    return body


async def verification_token(client: httpx.AsyncClient, mailbox: Mailbox, email: str) -> str:
    assert (await client.post("/api/auth/email/send-otp", json={"email": email})).status_code == 200
    response = await client.post(
        "/api/auth/email/verify-otp", json={"email": email, "code": mailbox.last_code(email)}
    )
    assert response.status_code == 200, response.text
    return str(response.json()["email_verification_token"])


async def test_register_with_verified_email(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    token = await verification_token(client, mailbox, "ayesha@example.com")
    response = await client.post("/api/auth/register", json=payload(email_verification_token=token))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["access_token"]
    user = body["user"]
    assert user["name"] == "Ayesha Khan"
    assert user["role"] == "Importer"
    assert user["verification_status"] == "PENDING_VERIFICATION"
    assert user["must_change_password"] is False
    assert "tradexa_refresh=" in response.headers["set-cookie"]
    assert "httponly" in response.headers["set-cookie"].lower()

    stored = await db.scalar(select(User).where(User.email == "ayesha@example.com"))
    assert stored is not None
    assert stored.email_verified_at is not None
    assert stored.password_hash is not None and stored.password_hash.startswith("$argon2id$")
    audit = await db.scalar(select(AuditLog).where(AuditLog.action == "user.registered"))
    assert audit is not None and audit.target_user_id == stored.id


async def test_register_without_token_is_email_unverified_and_sends_code(
    client: httpx.AsyncClient, mailbox: Mailbox
) -> None:
    response = await client.post("/api/auth/register", json=payload())
    assert response.status_code == 201
    assert response.json()["user"]["verification_status"] == "EMAIL_UNVERIFIED"
    assert mailbox.last("ayesha@example.com").template == "otp.html"


async def test_register_token_for_other_email_is_ignored(
    client: httpx.AsyncClient, mailbox: Mailbox
) -> None:
    token = await verification_token(client, mailbox, "someone-else@example.com")
    response = await client.post("/api/auth/register", json=payload(email_verification_token=token))
    assert response.status_code == 201
    assert response.json()["user"]["verification_status"] == "EMAIL_UNVERIFIED"


async def test_register_duplicate_email(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db, "ayesha@example.com")
    response = await client.post("/api/auth/register", json=payload(email="Ayesha@Example.com"))
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "EMAIL_TAKEN"
    assert "email" in error["fields"]


async def test_register_cannot_choose_administrator(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    for role in ("Administrator", "Developer", "ADMINISTRATOR"):
        response = await client.post("/api/auth/register", json=payload(account_type=role))
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
        assert "account_type" in response.json()["error"]["fields"]
    assert await db.scalar(select(User).where(User.email == "ayesha@example.com")) is None


async def test_register_rejects_extra_role_field(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/auth/register", json=payload(role="Administrator"))
    assert response.status_code == 422


async def test_register_weak_password(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/auth/register", json=payload(password="short"))
    assert response.status_code == 422
    assert "password" in response.json()["error"]["fields"]
    response = await client.post("/api/auth/register", json=payload(password="x" * 129))
    assert response.status_code == 422


async def test_register_terms_not_accepted(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/auth/register", json=payload(accept_terms=False))
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["fields"]["accept_terms"] == (
        "You must accept the Terms of Service and Privacy Policy."
    )
    assert error["message"] == error["fields"]["accept_terms"]


async def test_register_cnf_agent_role_mapping(client: httpx.AsyncClient, db: AsyncSession) -> None:
    response = await client.post("/api/auth/register", json=payload(account_type="C&F Agent"))
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "C&F Agent"
    stored = await db.scalar(select(User).where(User.email == "ayesha@example.com"))
    assert stored is not None and stored.role is Role.CNF_AGENT
    assert stored.verification_status is VerificationStatus.EMAIL_UNVERIFIED
