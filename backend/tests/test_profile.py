import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, Role, User
from tests.conftest import PASSWORD, Mailbox, auth_headers, make_user


async def test_get_profile(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db, company_name="Dhaka Trade Imports Ltd.")
    response = await client.get("/api/users/me", headers=await auth_headers(client))
    assert response.status_code == 200
    body = response.json()
    assert body["company"] == "Dhaka Trade Imports Ltd."
    assert body["role"] == "Importer"
    assert body["verification_status"] == "VERIFIED"
    assert body["photo_url"] is None


async def test_update_profile(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    headers = await auth_headers(client)
    response = await client.patch(
        "/api/users/me",
        json={"name": "  Ayesha   Rahman Khan ", "phone": "01712-345678", "company": "Bengal Co"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["first_name"] == "Ayesha"
    assert body["last_name"] == "Rahman Khan"
    assert body["name"] == "Ayesha Rahman Khan"
    assert body["phone"] == "+8801712345678"
    assert body["company"] == "Bengal Co"
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "user.profile_updated"))

    response = await client.patch(
        "/api/users/me", json={"phone": "", "company": ""}, headers=headers
    )
    assert response.json()["phone"] is None and response.json()["company"] is None


async def test_invalid_phone(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    response = await client.patch(
        "/api/users/me", json={"phone": "12345"}, headers=await auth_headers(client)
    )
    assert response.status_code == 422
    assert "phone" in response.json()["error"]["fields"]


async def test_profile_update_cannot_change_role(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    user = await make_user(db)
    headers = await auth_headers(client)
    for role in ("Administrator", "Developer", "Exporter"):
        response = await client.patch(
            "/api/users/me", json={"name": "New Name", "role": role}, headers=headers
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "ROLE_CHANGE_FORBIDDEN"
    await db.refresh(user)
    assert user.role is Role.IMPORTER
    assert user.first_name == "Rahim"  # nothing in the rejected request was applied


async def test_profile_email_change_requires_otp(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    user = await make_user(db)
    headers = await auth_headers(client)
    response = await client.patch(
        "/api/users/me", json={"email": "new@example.com"}, headers=headers
    )
    assert response.status_code == 400

    response = await client.post(
        "/api/users/me/email",
        json={"new_email": "new@example.com", "password": PASSWORD},
        headers=headers,
    )
    assert response.status_code == 200
    code = mailbox.last_code("new@example.com")
    response = await client.post(
        "/api/users/me/email/confirm",
        json={"new_email": "new@example.com", "code": code},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["email"] == "new@example.com"
    await db.refresh(user)
    assert user.email == "new@example.com"


async def test_email_change_to_taken_address(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    await make_user(db, "taken@example.com")
    response = await client.post(
        "/api/users/me/email",
        json={"new_email": "taken@example.com", "password": PASSWORD},
        headers=await auth_headers(client),
    )
    assert response.status_code == 409


async def test_delete_account(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    headers = await auth_headers(client)
    bad = await client.request(
        "DELETE", "/api/users/me", json={"password": "nope"}, headers=headers
    )
    assert bad.status_code == 400
    response = await client.request(
        "DELETE", "/api/users/me", json={"password": PASSWORD}, headers=headers
    )
    assert response.status_code == 204
    user = await db.scalar(select(User).where(User.email == "user@example.com"))
    assert user is not None
    await db.refresh(user)
    assert user.is_active is False
    assert (await client.get("/api/users/me", headers=headers)).status_code == 401
    assert (await client.post("/api/auth/refresh")).status_code == 401
