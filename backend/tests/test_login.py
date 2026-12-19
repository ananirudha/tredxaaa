import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountStatus, AuditLog, Role, User, VerificationStatus
from tests.conftest import PASSWORD, Mailbox, make_user


async def post_login(
    client: httpx.AsyncClient,
    email: str = "user@example.com",
    password: str = PASSWORD,
    remember_me: bool = False,
) -> httpx.Response:
    return await client.post(
        "/api/auth/login", json={"email": email, "password": password, "remember_me": remember_me}
    )


async def test_login_success(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db, status=VerificationStatus.VERIFIED, phone="+8801712345678")
    response = await post_login(client, email="USER@example.com")
    assert response.status_code == 200
    body = response.json()
    assert body["access_token"] and body["expires_in"] == 900
    assert body["user"]["email"] == "user@example.com"
    assert body["user"]["phone"] == "+8801712345678"
    cookie = response.headers["set-cookie"]
    assert "Path=/api/auth" in cookie
    assert "samesite=lax" in cookie.lower()
    assert "Max-Age" not in cookie  # session cookie without "Keep me signed in"
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "auth.login")) is not None


async def test_login_pending_verification_gets_tokens(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db, status=VerificationStatus.PENDING_VERIFICATION)
    response = await post_login(client)
    assert response.status_code == 200
    assert response.json()["user"]["verification_status"] == "PENDING_VERIFICATION"


async def test_remember_me_sets_persistent_cookie(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db)
    response = await post_login(client, remember_me=True)
    assert "Max-Age=" in response.headers["set-cookie"]


async def test_wrong_password_and_unknown_email_look_the_same(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db)
    wrong_password = await post_login(client, password="nope-nope")
    unknown = await post_login(client, email="ghost@example.com")
    assert wrong_password.status_code == unknown.status_code == 401
    assert wrong_password.json() == unknown.json()
    assert wrong_password.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_lockout_after_five_failures(client: httpx.AsyncClient, db: AsyncSession) -> None:
    user = await make_user(db)
    for _ in range(5):
        assert (await post_login(client, password="wrong-pass")).status_code == 401
    client.cookies.clear()
    from app.core.rate_limit import reset_rate_limits

    reset_rate_limits()  # isolate the lockout from the per-minute rate limit
    response = await post_login(client)  # correct password, still locked
    assert response.status_code == 423
    assert response.json()["error"]["code"] == "ACCOUNT_LOCKED"
    await db.refresh(user)
    assert user.locked_until is not None
    assert await db.scalar(select(AuditLog).where(AuditLog.action == "auth.account_locked"))


async def test_login_rate_limit(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db)
    statuses = [(await post_login(client, password="wrong-pass")).status_code for _ in range(6)]
    assert statuses[-1] == 429


async def test_rejected_account(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db, status=VerificationStatus.REJECTED)
    response = await post_login(client)
    assert response.status_code == 403
    error = response.json()["error"]
    assert error["code"] == "ACCOUNT_REJECTED"
    assert error["message"] == "Your application was rejected. Please contact Tradexa support."
    assert "set-cookie" not in response.headers


async def test_approved_requires_otp_then_becomes_verified(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    user = await make_user(db, status=VerificationStatus.APPROVED)
    response = await post_login(client, remember_me=True)
    assert response.status_code == 200
    assert response.json() == {"otp_required": True, "email": "user@example.com"}
    assert "set-cookie" not in response.headers

    code = mailbox.last_code("user@example.com")
    bad = await client.post(
        "/api/auth/login/verify-otp",
        json={"email": "user@example.com", "code": f"{(int(code) + 1) % 10**6:06d}"},
    )
    assert bad.status_code == 400

    response = await client.post(
        "/api/auth/login/verify-otp",
        json={"email": "user@example.com", "code": code, "remember_me": True},
    )
    assert response.status_code == 200, response.text
    assert response.json()["user"]["verification_status"] == "VERIFIED"
    assert "Max-Age=" in response.headers["set-cookie"]
    await db.refresh(user)
    assert user.verification_status is VerificationStatus.VERIFIED

    # Next login goes straight through.
    assert "access_token" in (await post_login(client)).json()


async def test_login_otp_only_for_approved_accounts(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db, status=VerificationStatus.VERIFIED)
    response = await client.post(
        "/api/auth/login/verify-otp", json={"email": "user@example.com", "code": "123456"}
    )
    assert response.status_code == 400


async def test_email_unverified_gets_403_and_new_code(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    await make_user(db, status=VerificationStatus.EMAIL_UNVERIFIED)
    response = await post_login(client)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
    assert mailbox.last("user@example.com").template == "otp.html"


async def test_staff_skip_status_checks(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(
        db, "dev@tradexa.local", role=Role.DEVELOPER, status=VerificationStatus.REJECTED
    )
    response = await post_login(client, email="dev@tradexa.local")
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "Developer"


async def test_inactive_user_cannot_log_in(client: httpx.AsyncClient, db: AsyncSession) -> None:
    # The right password on a deactivated or suspended account gets a clear message;
    # a wrong password still gets the generic 401 (no account-status leak).
    await make_user(db, account_status=AccountStatus.DEACTIVATED)
    response = await post_login(client)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ACCOUNT_DEACTIVATED"
    wrong = await client.post(
        "/api/auth/login", json={"email": "user@example.com", "password": "Wr0ng!Pass"}
    )
    assert wrong.status_code == 401


async def test_suspended_user_cannot_log_in(client: httpx.AsyncClient, db: AsyncSession) -> None:
    await make_user(db, account_status=AccountStatus.SUSPENDED)
    response = await post_login(client)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ACCOUNT_SUSPENDED"


async def test_google_only_user_cannot_password_login(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    await make_user(db, password=None, google_sub="g-1")
    assert (await post_login(client)).status_code == 401
    user = await db.scalar(select(User).where(User.email == "user@example.com"))
    assert user is not None and user.failed_login_count == 1
