from app.services import mailer
from tests.conftest import auth, register

AGENT = {"agent_name": "DEV SAMPLE C&F Agency"}


def _staff(client, owner):
    client.post(
        "/api/v1/company/invitations",
        headers=auth(owner),
        json={"email": "staff@example.com", "role": "IMPORTER_STAFF"},
    )
    token = mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]
    return client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": "Staff", "last_name": "Member", "password": "staff-pass-1"},
    ).json()["access_token"]


def _clearance(client, t, title="DEV SAMPLE cotton"):
    s = client.post("/api/v1/shipments", headers=auth(t), json={"title": title}).json()
    c = client.post("/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT}).json()
    return s, c


def test_team_is_notified_but_not_the_actor(client):
    owner = register(client, email="owner@example.com", company_name="Owner Co")["access_token"]
    staff = _staff(client, owner)
    _, c = _clearance(client, owner)
    client.post(
        f"/api/v1/clearances/{c['id']}/steps/DOCUMENTS_REVIEWED",
        headers=auth(staff),
        json={"status": "BLOCKED", "note": "Waiting for the original LC"},
    )
    # Opening the clearance notifies nobody; the blocked step notifies the owner only.
    assert client.get("/api/v1/notifications/unread-count", headers=auth(staff)).json() == {"unread": 0}
    assert client.get("/api/v1/notifications/unread-count", headers=auth(owner)).json() == {"unread": 1}
    page = client.get("/api/v1/notifications", headers=auth(owner)).json()
    n = page["items"][0]
    assert n["title"] == "Customs clearance blocked" and n["level"] == "HIGH" and n["page"] == "Clearance"
    assert "Waiting for the original LC" in n["body"] and n["read"] is False and n["shipment_id"]

    # Someone else cannot mark it read.
    assert client.post(f"/api/v1/notifications/{n['id']}/read", headers=auth(staff)).status_code == 404
    assert client.post(f"/api/v1/notifications/{n['id']}/read", headers=auth(owner)).json()["read"] is True
    assert client.get("/api/v1/notifications/unread-count", headers=auth(owner)).json() == {"unread": 0}
    assert client.get("/api/v1/notifications?unread_only=true", headers=auth(owner)).json()["items"] == []
    assert len(client.get("/api/v1/notifications", headers=auth(owner)).json()["items"]) == 1


def test_read_all_and_paging(client):
    owner = register(client, email="owner@example.com", company_name="Owner Co")["access_token"]
    staff = _staff(client, owner)
    for i in range(3):
        _, c = _clearance(client, owner, title=f"DEV SAMPLE {i}")
        client.post(
            f"/api/v1/clearances/{c['id']}/steps/DOCUMENTS_REVIEWED",
            headers=auth(owner),
            json={"status": "BLOCKED", "note": f"reason {i}"},
        )
    first = client.get("/api/v1/notifications?limit=2", headers=auth(staff)).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    rest = client.get(
        f"/api/v1/notifications?limit=2&cursor={first['next_cursor']}", headers=auth(staff)
    ).json()
    assert len(rest["items"]) == 1 and rest["next_cursor"] is None
    assert client.post("/api/v1/notifications/read-all", headers=auth(staff)).json() == {"marked": 3}
    assert client.get("/api/v1/notifications/unread-count", headers=auth(staff)).json() == {"unread": 0}


def test_search_finds_own_records_only(client):
    a = register(client, email="a@example.com", company_name="A Co")["access_token"]
    b = register(client, email="b@example.com", company_name="B Co")["access_token"]
    s, c = _clearance(client, a, title="DEV SAMPLE raw cotton")
    client.post(
        "/api/v1/orders",
        headers=auth(a),
        json={"title": "DEV SAMPLE cotton order", "exporter_name": "Cotton Exp"},
    )
    client.post("/api/v1/import-requests", headers=auth(a), json={"title": "DEV SAMPLE cotton yarn"})
    res = client.get("/api/v1/search?q=cotton", headers=auth(a)).json()
    types = sorted(r["type"] for r in res["results"])
    assert types == ["import_request", "order", "shipment"]
    by_ref = client.get(f"/api/v1/search?q={c['reference']}", headers=auth(a)).json()["results"]
    assert [r["type"] for r in by_ref] == ["clearance"] and by_ref[0]["page"] == "Clearance"
    assert (
        client.get(f"/api/v1/search?q={s['reference']}", headers=auth(a)).json()["results"][0]["id"]
        == s["id"]
    )
    assert client.get("/api/v1/search?q=cotton", headers=auth(b)).json()["results"] == []
    # Wildcards are treated as text.
    assert client.get("/api/v1/search?q=%25%25", headers=auth(a)).json()["results"] == []
    assert client.get("/api/v1/search?q=c", headers=auth(a)).status_code == 422
