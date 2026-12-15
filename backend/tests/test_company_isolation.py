from typer.testing import CliRunner

from app.cli import cli
from app.services import mailer
from tests.conftest import auth, register


def _invite_token() -> str:
    return mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]


def test_company_data_is_isolated(client):
    a = register(client, email="a@example.com", company_name="Company A")
    b = register(client, email="b@example.com", company_name="Company B")
    a_members = client.get("/api/v1/company/members", headers=auth(a["access_token"])).json()
    assert [m["email"] for m in a_members] == ["a@example.com"]
    b_company = client.get("/api/v1/company", headers=auth(b["access_token"])).json()
    assert b_company["name"] == "Company B"

    # A cannot remove B's member, even with B's member id: it looks like it does not exist.
    b_member_id = client.get("/api/v1/company/members", headers=auth(b["access_token"])).json()[0]["id"]
    res = client.delete(f"/api/v1/company/members/{b_member_id}", headers=auth(a["access_token"]))
    assert res.status_code == 404


def test_owner_can_update_company_but_staff_cannot(client):
    owner = register(client, email="owner@example.com")
    res = client.patch(
        "/api/v1/company", headers=auth(owner["access_token"]), json={"name": "Owner Co", "country": "BD"}
    )
    assert res.status_code == 200
    assert res.json()["country"] == "BD"

    inv = client.post(
        "/api/v1/company/invitations",
        headers=auth(owner["access_token"]),
        json={"email": "staff@example.com", "role": "IMPORTER_STAFF"},
    )
    assert inv.status_code == 201
    staff = client.post(
        "/api/v1/auth/invitations/accept",
        json={
            "token": _invite_token(),
            "first_name": "Staff",
            "last_name": "Member",
            "password": "staff-pass-1",
        },
    )
    assert staff.status_code == 200
    staff_token = staff.json()["access_token"]
    assert staff.json()["user"]["company"]["name"] == "Owner Co"
    assert (
        client.patch("/api/v1/company", headers=auth(staff_token), json={"name": "Hijack"}).status_code == 403
    )
    assert (
        client.post(
            "/api/v1/company/invitations", headers=auth(staff_token), json={"email": "x@example.com"}
        ).status_code
        == 403
    )


def test_owner_cannot_invite_reviewer_or_admin(client):
    owner = register(client)
    for role in ("CNF_REVIEWER", "PLATFORM_ADMIN"):
        res = client.post(
            "/api/v1/company/invitations",
            headers=auth(owner["access_token"]),
            json={"email": "r@example.com", "role": role},
        )
        assert res.status_code == 403


def test_invitation_cannot_be_reused(client):
    owner = register(client)
    client.post(
        "/api/v1/company/invitations",
        headers=auth(owner["access_token"]),
        json={"email": "staff@example.com"},
    )
    token = _invite_token()
    body = {"token": token, "first_name": "S", "last_name": "M", "password": "staff-pass-1"}
    assert client.post("/api/v1/auth/invitations/accept", json=body).status_code == 200
    assert client.post("/api/v1/auth/invitations/accept", json=body).status_code == 400


def test_removed_member_loses_access(client):
    owner = register(client)
    client.post(
        "/api/v1/company/invitations", headers=auth(owner["access_token"]), json={"email": "s@example.com"}
    )
    staff = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": _invite_token(), "first_name": "S", "last_name": "M", "password": "staff-pass-1"},
    ).json()
    members = client.get("/api/v1/company/members", headers=auth(owner["access_token"])).json()
    staff_member = next(m for m in members if m["email"] == "s@example.com")
    assert (
        client.delete(
            f"/api/v1/company/members/{staff_member['id']}", headers=auth(owner["access_token"])
        ).status_code
        == 200
    )
    assert client.get("/api/v1/me", headers=auth(staff["access_token"])).status_code == 401


def test_last_owner_cannot_be_removed_or_remove_self(client):
    owner = register(client)
    me = client.get("/api/v1/company/members", headers=auth(owner["access_token"])).json()[0]
    res = client.delete(f"/api/v1/company/members/{me['id']}", headers=auth(owner["access_token"]))
    assert res.status_code == 400


def test_cnf_reviewer_is_created_only_by_operator_and_has_no_trade_access(client):
    runner = CliRunner()
    created = runner.invoke(cli, ["create-company", "--kind", "CNF", "--name", "Partner Under Test"])
    assert created.exit_code == 0, created.output
    company_id = created.output.strip().split()[-1]
    invited = runner.invoke(
        cli,
        ["invite", "--company-id", company_id, "--email", "reviewer@example.com", "--role", "CNF_REVIEWER"],
    )
    assert invited.exit_code == 0, invited.output
    reviewer = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": _invite_token(), "first_name": "R", "last_name": "V", "password": "reviewer-pass"},
    )
    assert reviewer.status_code == 200
    me = reviewer.json()["user"]
    assert me["role"] == "CNF_REVIEWER"
    assert me["role_label"] == "C&F Agent"
    assert "trade:read" not in me["permissions"]
    assert (
        client.get("/api/v1/company/members", headers=auth(reviewer.json()["access_token"])).status_code
        == 403
    )


def test_cli_rejects_role_that_does_not_fit_company(client):
    runner = CliRunner()
    created = runner.invoke(cli, ["create-company", "--kind", "CNF", "--name", "Partner Under Test"])
    company_id = created.output.strip().split()[-1]
    res = runner.invoke(
        cli, ["invite", "--company-id", company_id, "--email", "x@example.com", "--role", "PLATFORM_ADMIN"]
    )
    assert res.exit_code != 0


def test_errors_use_one_shape(client):
    res = client.get("/api/v1/does-not-exist")
    assert res.status_code == 404
    assert set(res.json()["error"]) == {"code", "message", "details"}
