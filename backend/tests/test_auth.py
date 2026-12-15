from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models import AuditLog, AuthSession, MemberRole, PasswordResetToken, User
from app.services import mailer
from tests.conftest import APP_HEADERS, auth, register


def test_register_creates_importer_owner_and_hashes_password(client, db):
    data = register(client, company_name="Sample Trading Ltd")
    me = data["user"]
    assert me["role"] == "IMPORTER_OWNER"
    assert me["role_label"] == "Importer"
    assert me["company"]["kind"] == "IMPORTER"
    assert me["company"]["name"] == "Sample Trading Ltd"
    user = db.scalar(select(User))
    assert user.password_hash and user.password_hash.startswith("$argon2")
    assert "correct-horse-1" not in user.password_hash
    assert client.cookies.get("tradexa_refresh")


def test_register_cannot_choose_role(client):
    res = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "A",
            "last_name": "B",
            "email": "x@example.com",
            "password": "longenough1",
            "accepted_terms": True,
            "role": "PLATFORM_ADMIN",
        },
    )
    assert res.status_code == 422


def test_register_requires_terms_and_password_length(client):
    base = {"first_name": "A", "last_name": "B", "email": "x@example.com"}
    assert (
        client.post(
            "/api/v1/auth/register", json={**base, "password": "longenough1", "accepted_terms": False}
        ).status_code
        == 422
    )
    res = client.post("/api/v1/auth/register", json={**base, "password": "short", "accepted_terms": True})
    assert res.status_code == 422
    assert "short" not in res.text  # submitted values are never echoed


def test_duplicate_email_is_rejected_case_insensitively(client):
    register(client, email="Owner@Example.com")
    res = client.post(
        "/api/v1/auth/register",
        json={
            "first_name": "A",
            "last_name": "B",
            "email": "owner@example.COM",
            "password": "longenough1",
            "accepted_terms": True,
        },
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "email_taken"


def test_login_checks_password(client):
    register(client)
    bad = client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "wrong-password"})
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_credentials"
    unknown = client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "whatever"})
    assert unknown.status_code == 401
    assert unknown.json()["error"]["message"] == bad.json()["error"]["message"]
    ok = client.post("/api/v1/auth/login", json={"email": "OWNER@example.com", "password": "correct-horse-1"})
    assert ok.status_code == 200
    assert ok.json()["user"]["email"] == "owner@example.com"


def test_login_is_rate_limited(client):
    register(client)
    for _ in range(10):
        client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "wrong"})
    res = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": "correct-horse-1"}
    )
    assert res.status_code == 429


def test_me_requires_valid_token(client):
    assert client.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    token = register(client)["access_token"]
    res = client.get("/api/v1/me", headers=auth(token))
    assert res.status_code == 200
    assert "trade:read" in res.json()["permissions"]


def test_refresh_rotates_token_and_detects_reuse(client):
    register(client)
    first_cookie = client.cookies.get("tradexa_refresh")
    assert client.post("/api/v1/auth/refresh").status_code == 403  # missing app header
    res = client.post("/api/v1/auth/refresh", headers=APP_HEADERS)
    assert res.status_code == 200
    second_cookie = client.cookies.get("tradexa_refresh")
    assert second_cookie != first_cookie

    # Replace the jar so only the old cookie is sent (cookie jars differ in how they overwrite).
    client.cookies.clear()
    client.cookies.set("tradexa_refresh", first_cookie, path="/api/v1/auth")
    reused = client.post("/api/v1/auth/refresh", headers=APP_HEADERS)
    assert reused.status_code == 401
    client.cookies.clear()
    client.cookies.set("tradexa_refresh", second_cookie, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers=APP_HEADERS).status_code == 401


def test_logout_revokes_session(client):
    token = register(client)["access_token"]
    assert client.post("/api/v1/auth/logout", headers=auth(token)).status_code == 200
    assert client.get("/api/v1/me", headers=auth(token)).status_code == 401
    assert client.post("/api/v1/auth/refresh", headers=APP_HEADERS).status_code == 401


def test_profile_update_cannot_change_email_or_role(client):
    token = register(client)["access_token"]
    res = client.patch(
        "/api/v1/me", headers=auth(token), json={"first_name": "New", "phone": "+880 1700 000000"}
    )
    assert res.status_code == 200
    assert res.json()["full_name"] == "New Owner"
    assert client.patch("/api/v1/me", headers=auth(token), json={"role": "PLATFORM_ADMIN"}).status_code == 422
    assert client.patch("/api/v1/me", headers=auth(token), json={"email": "x@example.com"}).status_code == 422


def test_change_password_signs_out_other_sessions(client):
    token_a = register(client)["access_token"]
    token_b = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": "correct-horse-1"}
    ).json()["access_token"]
    wrong = client.post(
        "/api/v1/me/password",
        headers=auth(token_a),
        json={"current_password": "nope", "new_password": "brand-new-pass"},
    )
    assert wrong.status_code == 400
    ok = client.post(
        "/api/v1/me/password",
        headers=auth(token_a),
        json={"current_password": "correct-horse-1", "new_password": "brand-new-pass"},
    )
    assert ok.status_code == 200
    assert client.get("/api/v1/me", headers=auth(token_a)).status_code == 200
    assert client.get("/api/v1/me", headers=auth(token_b)).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "owner@example.com", "password": "brand-new-pass"}
        ).status_code
        == 200
    )


def test_password_reset_flow(client, db):
    register(client)
    res = client.post("/api/v1/auth/password/forgot", json={"email": "owner@example.com"})
    assert res.status_code == 202
    unknown = client.post("/api/v1/auth/password/forgot", json={"email": "nobody@example.com"})
    assert unknown.json() == res.json()
    assert len(mailer.outbox) == 1
    body = mailer.outbox[0].get_content()
    token = body.split("reset_token=")[1].split()[0]
    assert db.scalar(select(PasswordResetToken)).token_hash != token  # only the hash is stored

    assert (
        client.post(
            "/api/v1/auth/password/reset", json={"token": "x" * 20, "new_password": "another-pass"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/auth/password/reset", json={"token": token, "new_password": "another-pass"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/auth/password/reset", json={"token": token, "new_password": "third-pass-1"}
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/auth/login", json={"email": "owner@example.com", "password": "another-pass"}
        ).status_code
        == 200
    )


def test_expired_reset_token_is_rejected(client, db):
    register(client)
    client.post("/api/v1/auth/password/forgot", json={"email": "owner@example.com"})
    token = mailer.outbox[0].get_content().split("reset_token=")[1].split()[0]
    record = db.scalar(select(PasswordResetToken))
    record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert (
        client.post(
            "/api/v1/auth/password/reset", json={"token": token, "new_password": "another-pass"}
        ).status_code
        == 400
    )


def test_sessions_list_and_revoke(client, db):
    token = register(client)["access_token"]
    other = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.com", "password": "correct-horse-1"}
    ).json()
    sessions = client.get("/api/v1/me/sessions", headers=auth(token)).json()
    assert len(sessions) == 2
    target = next(s for s in sessions if not s["current"])
    assert client.delete(f"/api/v1/me/sessions/{target['id']}", headers=auth(token)).status_code == 200
    assert client.get("/api/v1/me", headers=auth(other["access_token"])).status_code == 401


def test_google_login_reports_missing_configuration(client):
    res = client.post("/api/v1/auth/google", json={"credential": "x" * 50})
    assert res.status_code == 503
    assert res.json()["error"]["code"] == "google_not_configured"


def test_audit_log_never_contains_password(client, db):
    register(client)
    client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "wrong-secret-xyz"})
    logs = db.scalars(select(AuditLog)).all()
    actions = {log.action for log in logs}
    assert {"user.registered", "auth.login_failed"} <= actions
    for log in logs:
        assert "wrong-secret-xyz" not in str(log.details)
        assert "correct-horse-1" not in str(log.details)


def test_refresh_token_is_stored_hashed(client, db):
    register(client)
    cookie = client.cookies.get("tradexa_refresh")
    session = db.scalar(select(AuthSession))
    assert session.refresh_token_hash != cookie
    assert len(session.refresh_token_hash) == 64


def test_new_users_are_importer_owners(client, db):
    register(client)
    from app.models import CompanyMember

    assert db.scalar(select(CompanyMember)).role == MemberRole.IMPORTER_OWNER
