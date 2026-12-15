import os
import tempfile

os.environ.setdefault("APP_ENV", "test")
os.environ["STORAGE_BACKEND"] = "local"
# AI processing stays off unless a test switches it on with a fake provider.
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["STORAGE_LOCAL_PATH"] = tempfile.mkdtemp(prefix="tradexa-test-storage-")
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://tradexa:tradexa@localhost:5432/tradexa_test"
)

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from alembic import command  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.services import mailer  # noqa: E402

APP_HEADERS = {"X-Requested-With": "tradexa"}
# Seeded by migrations and kept between tests.
REFERENCE_TABLES = {"document_categories", "document_types", "document_requirement_rules"}


@pytest.fixture(scope="session", autouse=True)
def _migrate():
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "head")
    yield


@pytest.fixture(autouse=True)
def _clean():
    tables = ", ".join(
        t.name for t in reversed(Base.metadata.sorted_tables) if t.name not in REFERENCE_TABLES
    )
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    limiter.reset()
    mailer.outbox = []
    yield
    mailer.outbox = None


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


def register(
    client, email="owner@example.com", password="correct-horse-1", first="Test", last="Owner", **extra
):
    body = {
        "first_name": first,
        "last_name": last,
        "email": email,
        "password": password,
        "accepted_terms": True,
    }
    body.update(extra)
    res = client.post("/api/v1/auth/register", json=body)
    assert res.status_code == 201, res.text
    return res.json()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", **APP_HEADERS}
