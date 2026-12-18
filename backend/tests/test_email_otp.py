from datetime import timedelta

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import now_utc
from app.models import EmailOtp
from tests.conftest import Mailbox

EMAIL = "otp@example.com"


async def send(client: httpx.AsyncClient, email: str = EMAIL) -> httpx.Response:
    return await client.post("/api/auth/email/send-otp", json={"email": email})


async def verify(client: httpx.AsyncClient, code: str, email: str = EMAIL) -> httpx.Response:
    return await client.post("/api/auth/email/verify-otp", json={"email": email, "code": code})


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


async def test_correct_code_returns_verification_token(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    assert (await send(client)).status_code == 200
    code = mailbox.last_code(EMAIL)
    assert len(code) == 6 and code.isdigit()

    stored = await db.scalar(select(EmailOtp).where(EmailOtp.email == EMAIL))
    assert stored is not None and code not in stored.code_hash  # only the HMAC is stored

    response = await verify(client, code)
    assert response.status_code == 200
    assert response.json()["email_verification_token"]
    assert response.json()["expires_in"] == 900


async def test_wrong_code(client: httpx.AsyncClient, mailbox: Mailbox) -> None:
    await send(client)
    response = await verify(client, wrong(mailbox.last_code(EMAIL)))
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "OTP_INVALID"
    assert "4 attempts left" in error["message"]


async def test_expired_code(client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox) -> None:
    await send(client)
    await db.execute(
        update(EmailOtp)
        .where(EmailOtp.email == EMAIL)
        .values(expires_at=now_utc() - timedelta(seconds=1))
    )
    await db.commit()
    response = await verify(client, mailbox.last_code(EMAIL))
    assert response.status_code == 400
    assert "expired" in response.json()["error"]["message"]


async def test_too_many_attempts_blocks_even_correct_code(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    await send(client)
    code = mailbox.last_code(EMAIL)
    for _ in range(5):
        assert (await verify(client, wrong(code))).status_code == 400
    response = await verify(client, code)
    assert response.status_code == 400
    assert "Too many incorrect attempts" in response.json()["error"]["message"]
    stored = await db.scalar(select(EmailOtp).where(EmailOtp.email == EMAIL))
    assert stored is not None
    await db.refresh(stored)
    assert stored.attempts == 5  # wrong guesses were persisted despite the 400s


async def test_code_is_single_use(client: httpx.AsyncClient, mailbox: Mailbox) -> None:
    await send(client)
    code = mailbox.last_code(EMAIL)
    assert (await verify(client, code)).status_code == 200
    assert (await verify(client, code)).status_code == 400


async def test_resend_cooldown_and_new_code_invalidates_old(
    client: httpx.AsyncClient, db: AsyncSession, mailbox: Mailbox
) -> None:
    await send(client)
    first = mailbox.last_code(EMAIL)
    assert (await send(client)).status_code == 200  # still 200 during cooldown...
    assert mailbox.count(EMAIL) == 1  # ...but nothing new is sent

    await db.execute(
        update(EmailOtp)
        .where(EmailOtp.email == EMAIL)
        .values(created_at=now_utc() - timedelta(seconds=61))
    )
    await db.commit()
    await send(client)
    assert mailbox.count(EMAIL) == 2
    second = mailbox.last_code(EMAIL)
    if first != second:
        assert (await verify(client, first)).status_code == 400
    assert (await verify(client, second)).status_code == 200


async def test_send_otp_rate_limited_per_email(client: httpx.AsyncClient) -> None:
    statuses = [(await send(client)).status_code for _ in range(4)]
    assert statuses[:3] == [200, 200, 200]
    assert statuses[3] == 429
    response = await send(client)
    assert response.json()["error"]["code"] == "RATE_LIMITED"


async def test_send_otp_validates_email(client: httpx.AsyncClient) -> None:
    response = await send(client, "not-an-email")
    assert response.status_code == 422
    assert response.json()["error"]["fields"]["email"] == "Enter a valid email address."
