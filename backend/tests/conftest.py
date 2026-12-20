"""Test setup: a real Postgres database (TEST_DATABASE_URL), one rolled-back transaction per
test, captured email instead of SMTP."""

import os
import secrets
import tempfile
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Configure before anything imports app.config.
_upload_dir = tempfile.mkdtemp(prefix="tradexa-test-uploads-")
os.environ["ENV"] = "test"
os.environ["UPLOAD_DIR"] = _upload_dir
os.environ["GEMINI_API_KEY"] = ""  # tests never call Gemini; they mock it
os.environ.setdefault("JWT_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("OTP_HMAC_KEY", secrets.token_urlsafe(48))


def _test_database_url() -> str:
    from dotenv import dotenv_values

    env_file = Path(__file__).resolve().parent.parent / ".env"
    file_values = dotenv_values(env_file) if env_file.exists() else {}
    return (
        os.environ.get("TEST_DATABASE_URL")
        or file_values.get("TEST_DATABASE_URL")
        or "postgresql+asyncpg://tradexa:tradexa@localhost:5432/tradexa_test"
    )


TEST_DATABASE_URL = _test_database_url()
if "test" not in TEST_DATABASE_URL.rsplit("/", 1)[-1]:
    raise RuntimeError("TEST_DATABASE_URL must point at a database whose name contains 'test'.")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL

import httpx  # noqa: E402
import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from alembic import command  # noqa: E402
from app import db as app_db  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.core.rate_limit import reset_rate_limits  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    ApplicationStatus,
    BusinessApplication,
    Role,
    User,
    VerificationStatus,
)
from app.services import email_service  # noqa: E402
from app.services.ai import client as ai_client  # noqa: E402
from app.services.email_service import OutgoingEmail  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parent.parent
PASSWORD = "Str0ng!Pass"


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[None]:
    """Rebuild the test schema from the Alembic migrations once per run."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = TEST_DATABASE_URL
    config.attributes["configure_logger"] = False
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    yield


@pytest.fixture(scope="session")
async def engine() -> AsyncIterator[Any]:
    test_engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool)
    yield test_engine
    await test_engine.dispose()


@pytest.fixture
async def connection(engine: Any) -> AsyncIterator[AsyncConnection]:
    async with engine.connect() as conn:
        transaction = await conn.begin()
        try:
            yield conn
        finally:
            await transaction.rollback()


@pytest.fixture
async def db(
    connection: AsyncConnection, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncSession]:
    """A session for test setup and assertions. The app gets sessions on the same
    connection, so app commits become savepoints inside the rolled-back transaction."""

    def session_factory() -> AsyncSession:
        return AsyncSession(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )

    monkeypatch.setattr(app_db, "SessionLocal", session_factory)
    session = session_factory()
    try:
        yield session
    finally:
        await session.close()


@pytest.fixture(autouse=True)
def _reset_limits() -> None:
    reset_rate_limits()


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []

    def last(self, to: str | None = None) -> OutgoingEmail:
        mails = [m for m in self.sent if to is None or m.to == to]
        assert mails, f"no email sent to {to or 'anyone'}"
        return mails[-1]

    def last_code(self, to: str | None = None) -> str:
        return str(self.last(to).context["code"])

    def count(self, to: str | None = None) -> int:
        return len([m for m in self.sent if to is None or m.to == to])


@pytest.fixture(autouse=True)
def mailbox(monkeypatch: pytest.MonkeyPatch) -> Mailbox:
    box = Mailbox()

    async def capture(mail: OutgoingEmail) -> None:
        email_service.render(mail.template, {"subject": mail.subject, **mail.context})
        box.sent.append(mail)

    monkeypatch.setattr(email_service, "dispatch", capture)
    return box


@pytest.fixture
async def client(db: AsyncSession) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def settings() -> Any:
    return get_settings()


@pytest.fixture(autouse=True)
def _inline_ai_jobs(monkeypatch: pytest.MonkeyPatch, settings: Any) -> None:
    """AI jobs (including built-in verification runs) finish inside the request in tests."""
    monkeypatch.setattr(settings, "AI_JOBS_INLINE", True)


async def make_user(
    db: AsyncSession,
    email: str = "user@example.com",
    *,
    password: str | None = PASSWORD,
    role: Role = Role.IMPORTER,
    status: VerificationStatus = VerificationStatus.VERIFIED,
    first_name: str = "Rahim",
    last_name: str = "Uddin",
    **extra: Any,
) -> User:
    user = User(
        email=email,
        password_hash=hash_password(password) if password else None,
        first_name=first_name,
        last_name=last_name,
        role=role,
        verification_status=status,
        **extra,
    )
    db.add(user)
    await db.commit()
    return user


async def login(
    client: httpx.AsyncClient,
    email: str = "user@example.com",
    password: str = PASSWORD,
    remember_me: bool = False,
) -> dict[str, Any]:
    response = await client.post(
        "/api/auth/login", json={"email": email, "password": password, "remember_me": remember_me}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def auth_headers(
    client: httpx.AsyncClient, email: str = "user@example.com", password: str = PASSWORD
) -> dict[str, str]:
    return bearer((await login(client, email, password))["access_token"])


async def make_application(
    db: AsyncSession,
    user: User,
    *,
    status: ApplicationStatus = ApplicationStatus.SUBMITTED,
    reference: str | None = "TRX-2026-900001",
    **extra: Any,
) -> BusinessApplication:
    """An application row written directly, for admin tests that don't walk the flow."""
    application = BusinessApplication(
        user_id=user.id,
        account_type=user.role,
        status=status,
        reference=reference if status is not ApplicationStatus.DRAFT else None,
        company_name=user.company_name,
        **extra,
    )
    db.add(application)
    await db.commit()
    return application


@dataclass
class FakeServices:
    """Answers AI calls by URL; records each request."""

    routes: dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]] = field(
        default_factory=dict
    )
    calls: list[httpx.Request] = field(default_factory=list)

    def on(self, method: str, url: str, status: int = 200, body: Any = None) -> None:
        self.routes[(method, url)] = lambda _: httpx.Response(status, json=body)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = (request.method, str(request.url))
        if key not in self.routes:
            return httpx.Response(404, json={"detail": "no route"})
        return self.routes[key](request)


VERIFY_URL = "http://ai.test/verify"
REVIEW_URL = "http://ai.test/review"
BOE_URL = "http://ai.test/boe"


@pytest.fixture
def ai(monkeypatch: pytest.MonkeyPatch, settings: Any) -> FakeServices:
    fake = FakeServices()
    monkeypatch.setattr(settings, "AI_JOBS_INLINE", True)
    monkeypatch.setattr(settings, "DOCUMENT_VERIFICATION_URL", VERIFY_URL)
    monkeypatch.setattr(settings, "HUMAN_REVIEW_URL", REVIEW_URL)
    monkeypatch.setattr(settings, "BILL_OF_ENTRY_URL", BOE_URL)
    monkeypatch.setattr(ai_client, "transport", httpx.MockTransport(fake.handler))
    return fake
