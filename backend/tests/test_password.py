import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountStatus, AuditLog, RefreshToken
from tests.conftest import PASSWORD, Mailbox, bearer, login, make_user


async def test_forgot_password_sends_code_to_registered_email(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    await make_user(db)
    response = await client.post("/api/auth/password/forgot", json={"email": "user@example.com"})
    assert response.status_code == 200, response.text
    assert "sent a 6-digit reset code" in response.json()["message"]
    assert mailbox.count("user@example.com") == 1


async def test_forgot_password_rejects_unregistered_email(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    response = await client.post("/api/auth/password/forgot", json={"email": "ghost@example.com"})
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "ACCOUNT_NOT_FOUND"
    assert body["error"]["message"] == "No account is registered with this email address."
    assert mailbox.count("ghost@example.com") == 0


async def test_forgot_password_rejects_deactivated_account(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    await make_user(db, account_status=AccountStatus.DEACTIVATED)
    response = await client.post("/api/auth/password/forgot", json={"email": "user@example.com"})
    assert response.status_code == 404
    assert mailbox.count("user@example.com") == 0


async def test_reset_password_flow(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    user = await make_user(db, must_change_password=True)
    await login(client)
    await client.post("/api/auth/password/forgot", json={"email": "user@example.com"})
    code = mailbox.last_code("user@example.com")

    response = await client.post(
        "/api/auth/password/reset",
        json={"email": "user@example.com", "code": code, "new_password": "brand-new-pass"},
    )
    assert response.status_code == 200, response.text

    tokens = (await db.scalars(select(RefreshToken))).all()
    assert tokens and all(t.revoked_at is not None for t in tokens)
    await db.refresh(user)
    assert user.must_change_password is False
    assert mailbox.last("user@example.com").template == "password_reset.html"
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "auth.password_reset"))

    assert (
        await client.post(
            "/api/auth/login", json={"email": "user@example.com", "password": PASSWORD}
        )
    ).status_code == 401
    await login(client, password="brand-new-pass")


async def test_reset_password_wrong_code(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    await make_user(db)
    await client.post("/api/auth/password/forgot", json={"email": "user@example.com"})
    wrong = f"{(int(mailbox.last_code('user@example.com')) + 1) % 10**6:06d}"
    response = await client.post(
        "/api/auth/password/reset",
        json={"email": "user@example.com", "code": wrong, "new_password": "brand-new-pass"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "OTP_INVALID"
    await login(client)  # old password still works


async def change(client: httpx.AsyncClient, token: str, current: str, new: str) -> httpx.Response:
    return await client.post(
        "/api/auth/password/change",
        json={"current_password": current, "new_password": new},
        headers=bearer(token),
    )


async def test_change_password_policy(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    token = (await login(client))["access_token"]
    cases = {
        "Sh0rt!": "at least 8 characters",
        "alllower1!": "an uppercase letter",
        "ALLUPPER1!": "a lowercase letter",
        "NoDigits!!": "a number",
        "NoSpecial11": "a special character",
    }
    for password, missing in cases.items():
        response = await change(client, token, PASSWORD, password)
        assert response.status_code == 422, password
        assert missing in response.json()["error"]["fields"]["new_password"]


async def test_change_password_wrong_current_or_same(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db)
    token = (await login(client))["access_token"]
    response = await change(client, token, "Wrong!Pass1", "New!Pass123")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"
    response = await change(client, token, PASSWORD, PASSWORD)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "PASSWORD_REUSED"


async def test_change_password_success_revokes_other_sessions(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    user = await make_user(db, must_change_password=True)
    other_session = await login(client)
    other_cookie = client.cookies.get("tradexa_refresh", path="/api/auth")
    assert other_session
    token = (await login(client))["access_token"]
    current_cookie = client.cookies.get("tradexa_refresh", path="/api/auth")

    response = await change(client, token, PASSWORD, "New!Pass123")
    assert response.status_code == 200
    assert response.json()["must_change_password"] is False
    await db.refresh(user)
    assert user.must_change_password is False
    assert mailbox.last("user@example.com").template == "password_reset.html"

    client.cookies.clear()
    client.cookies.set("tradexa_refresh", str(other_cookie), path="/api/auth")
    assert (await client.post("/api/auth/refresh")).status_code == 401
    client.cookies.clear()
    client.cookies.set("tradexa_refresh", str(current_cookie), path="/api/auth")
    assert (await client.post("/api/auth/refresh")).status_code == 200
