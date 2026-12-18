from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Role, VerificationStatus
from app.schemas.common import ROLE_TO_DISPLAY, role_display, role_from_display
from app.services import google_auth
from tests.conftest import auth_headers, make_user


def test_role_display_mapping() -> None:
    assert role_display(Role.CNF_AGENT) == "C&F Agent"
    assert role_from_display("C&F Agent") is Role.CNF_AGENT
    assert set(ROLE_TO_DISPLAY.values()) == {
        "Importer",
        "Exporter",
        "C&F Agent",
        "Administrator",
        "Developer",
    }
    for role in Role:
        assert role_from_display(role_display(role)) is role


@pytest.mark.parametrize("role", list(Role))
async def test_every_role_is_returned_as_display_string(
    client: httpx.AsyncClient, db: AsyncSession, role: Role
) -> None:
    await make_user(db, role=role)
    response = await client.get("/api/auth/me", headers=await auth_headers(client))
    assert response.json()["role"] == ROLE_TO_DISPLAY[role]


async def test_health(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok" and response.json()["db"] == "ok"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "strict-transport-security" not in response.headers  # not in production
    assert len(response.headers["x-request-id"]) >= 8


async def test_request_id_is_echoed(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/health", headers={"X-Request-ID": "abc12345-req"})
    assert response.headers["x-request-id"] == "abc12345-req"


async def test_error_shape_for_404_and_body_limit(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/nope")
    assert response.status_code == 404
    assert set(response.json()["error"]) == {"code", "message", "fields"}
    big = await client.post(
        "/api/auth/login",
        content=b"x" * (3 * 1024 * 1024),
        headers={"content-type": "application/json"},
    )
    assert big.status_code == 413
    assert big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


async def test_cors_allows_only_frontend_origin(client: httpx.AsyncClient) -> None:
    allowed = await client.options(
        "/api/auth/login",
        headers={"Origin": "http://localhost:8443", "Access-Control-Request-Method": "POST"},
    )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:8443"
    assert allowed.headers["access-control-allow-credentials"] == "true"
    other = await client.options(
        "/api/auth/login",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in other.headers


# ---- Google ------------------------------------------------------------------


@pytest.fixture
def google_claims(monkeypatch: pytest.MonkeyPatch, settings: Any) -> dict[str, Any]:
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "sub": "google-123",
        "email": "Nadia@Gmail.com",
        "email_verified": True,
        "given_name": "Nadia",
        "family_name": "Islam",
    }
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(google_auth, "_verify_sync", lambda credential, client_id: dict(claims))
    return claims


async def test_google_creates_pending_importer(
    client: httpx.AsyncClient, google_claims: dict[str, Any]
) -> None:
    response = await client.post("/api/auth/google", json={"credential": "x" * 40})
    assert response.status_code == 200, response.text
    body = response.json()
    # Top-level fields for the frontend's isGoogleAuthUser check.
    assert body["name"] == "Nadia Islam"
    assert body["email"] == "nadia@gmail.com"
    assert body["role"] == "Importer"
    assert body["user"]["verification_status"] == "PENDING_VERIFICATION"
    assert body["access_token"]


async def test_google_links_existing_account_and_applies_status(
    client: httpx.AsyncClient, db: AsyncSession, google_claims: dict[str, Any]
) -> None:
    user = await make_user(db, "nadia@gmail.com", status=VerificationStatus.APPROVED)
    response = await client.post("/api/auth/google", json={"credential": "x" * 40})
    assert response.json() == {"otp_required": True, "email": "nadia@gmail.com"}
    await db.refresh(user)
    assert user.google_sub == "google-123"


async def test_google_rejects_unverified_email(
    client: httpx.AsyncClient, google_claims: dict[str, Any]
) -> None:
    google_claims["email_verified"] = False
    response = await client.post("/api/auth/google", json={"credential": "x" * 40})
    assert response.status_code == 401


async def test_google_not_configured(client: httpx.AsyncClient, settings: Any) -> None:
    assert settings.GOOGLE_CLIENT_ID == ""
    response = await client.post("/api/auth/google", json={"credential": "x" * 40})
    assert response.status_code == 503


async def test_google_never_grants_staff_role(
    client: httpx.AsyncClient, db: AsyncSession, google_claims: dict[str, Any]
) -> None:
    response = await client.post("/api/auth/google", json={"credential": "x" * 40})
    assert response.json()["role"] == "Importer"


def test_db_session_commits_before_response_is_sent() -> None:
    """FastAPI's default "request" scope would run get_db's commit after the response."""
    from typing import get_args

    from app.core.deps import DbSession

    depends = get_args(DbSession)[1]
    assert depends.scope == "function"


async def test_commit_failure_is_reported_to_client(
    client: httpx.AsyncClient, db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import db as app_db

    await make_user(db)
    headers = await auth_headers(client)

    async def failing_commit(session: AsyncSession) -> None:
        raise RuntimeError("commit failed")

    monkeypatch.setattr(app_db, "_commit", failing_commit)
    from app.main import app

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as raw:
        response = await raw.patch("/api/users/me", json={"company": "X"}, headers=headers)
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
