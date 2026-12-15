from app.services import mailer
from tests.conftest import auth, register


def _token_from_mail() -> str:
    return mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]


def _accept(client, token, first="Staff"):
    res = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": first, "last_name": "Member", "password": "staff-pass-1"},
    )
    return res


def test_invitation_lifecycle(client):
    owner = register(client, email="owner@example.com", company_name="Owner Co")["access_token"]
    first = client.post(
        "/api/v1/company/invitations", headers=auth(owner), json={"email": "Staff@Example.com"}
    )
    assert first.status_code == 201 and first.json()["status"] == "PENDING"
    assert first.json()["email_sent"] is True and first.json()["invited_by_name"]
    old_token = _token_from_mail()

    # Resending replaces the link: the old one stops working.
    resent = client.post(
        f"/api/v1/company/invitations/{first.json()['id']}/resend", headers=auth(owner)
    ).json()
    assert resent["id"] != first.json()["id"] and resent["email"] == "staff@example.com"
    new_token = _token_from_mail()
    listed = client.get("/api/v1/company/invitations", headers=auth(owner)).json()
    assert [i["id"] for i in listed] == [resent["id"]]
    assert _accept(client, old_token).status_code != 200
    assert _accept(client, new_token).status_code == 200
    listed = client.get("/api/v1/company/invitations", headers=auth(owner)).json()
    assert listed[0]["status"] == "ACCEPTED"
    res = client.delete(f"/api/v1/company/invitations/{resent['id']}", headers=auth(owner))
    assert res.status_code == 409

    # Revoking a pending one removes it and kills its link.
    other = client.post(
        "/api/v1/company/invitations", headers=auth(owner), json={"email": "x@example.com"}
    ).json()
    token = _token_from_mail()
    assert client.delete(f"/api/v1/company/invitations/{other['id']}", headers=auth(owner)).status_code == 200
    assert _accept(client, token).status_code != 200
    assert all(
        i["id"] != other["id"] for i in client.get("/api/v1/company/invitations", headers=auth(owner)).json()
    )


def test_role_changes_and_guards(client):
    owner = register(client, email="owner@example.com", company_name="Owner Co")["access_token"]
    client.post("/api/v1/company/invitations", headers=auth(owner), json={"email": "staff@example.com"})
    staff = _accept(client, _token_from_mail()).json()["access_token"]
    members = {m["email"]: m for m in client.get("/api/v1/company/members", headers=auth(owner)).json()}
    staff_id, owner_id = members["staff@example.com"]["id"], members["owner@example.com"]["id"]

    # Staff cannot manage the team.
    assert (
        client.patch(
            f"/api/v1/company/members/{owner_id}", headers=auth(staff), json={"role": "IMPORTER_STAFF"}
        ).status_code
        == 403
    )
    assert client.get("/api/v1/company/invitations", headers=auth(staff)).status_code == 403
    # The only owner cannot demote themselves; reviewer roles cannot be granted.
    res = client.patch(
        f"/api/v1/company/members/{owner_id}", headers=auth(owner), json={"role": "IMPORTER_STAFF"}
    )
    assert res.json()["error"]["code"] == "cannot_change_self"
    res = client.patch(
        f"/api/v1/company/members/{staff_id}", headers=auth(owner), json={"role": "CNF_REVIEWER"}
    )
    assert res.status_code == 403

    promoted = client.patch(
        f"/api/v1/company/members/{staff_id}", headers=auth(owner), json={"role": "IMPORTER_OWNER"}
    )
    assert promoted.json()["role"] == "IMPORTER_OWNER"
    # The change applies straight away: the promoted person can now see invitations.
    assert client.get("/api/v1/company/invitations", headers=auth(staff)).status_code == 200
    # Now two owners: the new owner may demote the first one, but then not themselves.
    assert (
        client.patch(
            f"/api/v1/company/members/{owner_id}", headers=auth(staff), json={"role": "IMPORTER_STAFF"}
        ).json()["role"]
        == "IMPORTER_STAFF"
    )
    assert client.get("/api/v1/company/invitations", headers=auth(owner)).status_code == 403

    other = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    assert (
        client.patch(
            f"/api/v1/company/members/{owner_id}", headers=auth(other), json={"role": "IMPORTER_OWNER"}
        ).status_code
        == 404
    )
