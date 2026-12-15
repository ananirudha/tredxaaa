from datetime import UTC, datetime, timedelta

from tests.conftest import auth, register

NEW = {
    "title": "Raw cotton import",
    "destination": "Chattogram, Bangladesh",
    "hs_code": "5201.00",
    "incoterms": "cif",
}


def _create(client, token, **extra):
    res = client.post("/api/v1/shipments", headers=auth(token), json={**NEW, **extra})
    assert res.status_code == 201, res.text
    return res.json()


def _stage(shipment, stage):
    return next(s for s in shipment["timeline"]["stages"] if s["stage"] == stage)


def test_create_shipment_starts_with_pending_timeline(client):
    token = register(client, company_name="Owner Co")["access_token"]
    s = _create(client, token)
    assert s["reference"].startswith("SHP-") and s["reference"].endswith("-00001")
    assert s["status"] == "PLANNED"
    assert s["incoterms"] == "CIF"
    assert [st["stage"] for st in s["timeline"]["stages"]] == [
        "REQUEST_CREATED",
        "EXPORTER_MATCHED",
        "ORDER_CONFIRMED",
        "DOCUMENTS_REVIEW",
        "CNF_CLEARANCE",
        "SHIPMENT_DELIVERY",
    ]
    assert all(st["status"] == "PENDING" for st in s["timeline"]["stages"])
    assert s["timeline"]["current_stage"] == "REQUEST_CREATED"
    assert [p["role"] for p in s["parties"]] == ["IMPORTER"]
    assert _create(client, token)["reference"].endswith("-00002")


def test_references_are_per_company(client):
    a = register(client, email="a@example.com")["access_token"]
    b = register(client, email="b@example.com")["access_token"]
    assert _create(client, a)["reference"].endswith("-00001")
    assert _create(client, b)["reference"].endswith("-00001")


def test_shipments_are_isolated_between_companies(client):
    a = register(client, email="a@example.com")["access_token"]
    b = register(client, email="b@example.com")["access_token"]
    s = _create(client, a)
    for method, path, body in [
        ("get", f"/api/v1/shipments/{s['id']}", None),
        ("patch", f"/api/v1/shipments/{s['id']}", {"title": "x"}),
        ("delete", f"/api/v1/shipments/{s['id']}", None),
        ("put", f"/api/v1/shipments/{s['id']}/priority", None),
        ("post", f"/api/v1/shipments/{s['id']}/status", {"status": "BOOKED"}),
        ("get", f"/api/v1/shipments/{s['id']}/timeline", None),
        ("patch", f"/api/v1/shipments/{s['id']}/timeline/ORDER_CONFIRMED", {"status": "COMPLETED"}),
        ("get", f"/api/v1/shipments/{s['id']}/status-history", None),
    ]:
        res = client.request(method.upper(), path, headers=auth(b), json=body)
        assert res.status_code == 404, (method, path, res.text)
    assert client.get("/api/v1/shipments", headers=auth(b)).json()["items"] == []
    assert client.get("/api/v1/activity", headers=auth(b)).json()["items"] == []


def test_validation(client):
    token = register(client)["access_token"]
    bad = [
        {"title": ""},
        {**NEW, "incoterms": "XYZ"},
        {**NEW, "hs_code": "abc"},
        {**NEW, "origin_country": "china"},
        {**NEW, "company_id": "00000000-0000-0000-0000-000000000000"},
    ]
    for body in bad:
        assert client.post("/api/v1/shipments", headers=auth(token), json=body).status_code == 422, body


def test_status_transitions(client):
    token = register(client)["access_token"]
    s = _create(client, token)
    url = f"/api/v1/shipments/{s['id']}/status"
    assert client.post(url, headers=auth(token), json={"status": "CLEARANCE_IN_PROGRESS"}).status_code == 403
    r = client.post(url, headers=auth(token), json={"status": "IN_TRANSIT", "note": "Departed Ningbo"})
    assert r.status_code == 200 and r.json()["status"] == "IN_TRANSIT"
    assert r.json()["actual_departure"] is not None
    assert client.post(url, headers=auth(token), json={"status": "BOOKED"}).status_code == 409
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert (
        client.post(url, headers=auth(token), json={"status": "ARRIVED", "occurred_at": future}).status_code
        == 422
    )
    assert client.post(url, headers=auth(token), json={"status": "ARRIVED"}).status_code == 200
    delivered = client.post(url, headers=auth(token), json={"status": "DELIVERED"}).json()
    assert _stage(delivered, "SHIPMENT_DELIVERY")["status"] == "COMPLETED"
    # Delivery never completes clearance on its own.
    assert _stage(delivered, "CNF_CLEARANCE")["status"] == "PENDING"
    assert client.post(url, headers=auth(token), json={"status": "CANCELLED"}).status_code == 409
    history = client.get(f"/api/v1/shipments/{s['id']}/status-history", headers=auth(token)).json()
    assert [h["to_status"] for h in history] == ["DELIVERED", "ARRIVED", "IN_TRANSIT", "PLANNED"]


def test_timeline_rules(client):
    token = register(client)["access_token"]
    s = _create(client, token)
    base = f"/api/v1/shipments/{s['id']}/timeline"
    for stage in ("DOCUMENTS_REVIEW", "CNF_CLEARANCE"):
        res = client.patch(f"{base}/{stage}", headers=auth(token), json={"status": "COMPLETED"})
        assert res.status_code == 403
    res = client.patch(f"{base}/REQUEST_CREATED", headers=auth(token), json={"status": "NOT_APPLICABLE"})
    assert res.status_code == 422  # note required
    res = client.patch(
        f"{base}/REQUEST_CREATED",
        headers=auth(token),
        json={"status": "NOT_APPLICABLE", "note": "Ordered directly with supplier"},
    )
    assert res.status_code == 200
    res = client.patch(f"{base}/EXPORTER_MATCHED", headers=auth(token), json={"status": "COMPLETED"})
    tl = res.json()
    done = next(st for st in tl["stages"] if st["stage"] == "EXPORTER_MATCHED")
    assert done["completed_at"] is not None
    assert tl["current_stage"] == "ORDER_CONFIRMED"
    # Reopening a completed stage needs a reason.
    assert (
        client.patch(f"{base}/EXPORTER_MATCHED", headers=auth(token), json={"status": "PENDING"}).status_code
        == 422
    )
    # Delivery is completed by recording the DELIVERED status, not directly.
    assert (
        client.patch(
            f"{base}/SHIPMENT_DELIVERY", headers=auth(token), json={"status": "COMPLETED"}
        ).status_code
        == 409
    )
    history = client.get(f"/api/v1/shipments/{s['id']}/milestones/history", headers=auth(token)).json()
    assert {h["stage"] for h in history} == {"REQUEST_CREATED", "EXPORTER_MATCHED"}


def test_priority(client):
    token = register(client)["access_token"]
    assert client.get("/api/v1/dashboard/priority-shipment", headers=auth(token)).json() is None
    first = _create(client, token, title="First")
    second = _create(client, token, title="Second")
    _create(client, token, title="Not marked")
    assert client.get("/api/v1/dashboard/priority-shipment", headers=auth(token)).json() is None
    client.put(f"/api/v1/shipments/{first['id']}/priority", headers=auth(token))
    client.put(f"/api/v1/shipments/{second['id']}/priority", headers=auth(token))
    assert client.get("/api/v1/dashboard/priority-shipment", headers=auth(token)).json()["title"] == "Second"
    client.delete(f"/api/v1/shipments/{second['id']}/priority", headers=auth(token))
    assert client.get("/api/v1/dashboard/priority-shipment", headers=auth(token)).json()["title"] == "First"
    client.post(f"/api/v1/shipments/{first['id']}/status", headers=auth(token), json={"status": "CANCELLED"})
    assert client.get("/api/v1/dashboard/priority-shipment", headers=auth(token)).json() is None
    res = client.put(f"/api/v1/shipments/{first['id']}/priority", headers=auth(token))
    assert res.status_code == 409
    listed = client.get("/api/v1/shipments?priority=true", headers=auth(token)).json()["items"]
    assert listed == []


def test_archive_hides_and_locks(client):
    token = register(client)["access_token"]
    s = _create(client, token)
    assert client.delete(f"/api/v1/shipments/{s['id']}", headers=auth(token)).status_code == 200
    assert client.get("/api/v1/shipments", headers=auth(token)).json()["items"] == []
    assert (
        len(client.get("/api/v1/shipments?include_archived=true", headers=auth(token)).json()["items"]) == 1
    )
    assert (
        client.patch(f"/api/v1/shipments/{s['id']}", headers=auth(token), json={"title": "x"}).status_code
        == 409
    )


def test_list_search_filter_and_pagination(client):
    token = register(client)["access_token"]
    for i in range(5):
        _create(client, token, title=f"Cotton lot {i}")
    _create(client, token, title="Machinery parts", hs_code="8448.59")
    res = client.get("/api/v1/shipments?q=machinery", headers=auth(token)).json()
    assert [s["title"] for s in res["items"]] == ["Machinery parts"]
    assert (
        client.get("/api/v1/shipments?q=8448", headers=auth(token)).json()["items"][0]["title"]
        == "Machinery parts"
    )
    page1 = client.get("/api/v1/shipments?limit=4", headers=auth(token)).json()
    assert len(page1["items"]) == 4 and page1["next_cursor"]
    page2 = client.get(f"/api/v1/shipments?limit=4&cursor={page1['next_cursor']}", headers=auth(token)).json()
    assert len(page2["items"]) == 2 and page2["next_cursor"] is None
    ids = [s["id"] for s in page1["items"] + page2["items"]]
    assert len(set(ids)) == 6
    assert client.get("/api/v1/shipments?cursor=garbage", headers=auth(token)).status_code == 400
    assert client.get("/api/v1/shipments?status=IN_TRANSIT", headers=auth(token)).json()["items"] == []


def test_activity_feed_records_real_events(client):
    token = register(client)["access_token"]
    s = _create(client, token)
    client.put(f"/api/v1/shipments/{s['id']}/priority", headers=auth(token))
    client.post(f"/api/v1/shipments/{s['id']}/status", headers=auth(token), json={"status": "BOOKED"})
    feed = client.get("/api/v1/activity", headers=auth(token)).json()["items"]
    assert [e["event_type"] for e in feed] == [
        "shipment.status_changed",
        "shipment.priority_set",
        "shipment.created",
    ]
    assert all(e["shipment_reference"] == s["reference"] for e in feed)
    assert feed[0]["actor_label"] == "Test Owner"
    only = client.get("/api/v1/activity?event_type=shipment.created", headers=auth(token)).json()["items"]
    assert len(only) == 1


def test_reviewer_cannot_read_shipments(client):
    from typer.testing import CliRunner

    from app.cli import cli
    from app.services import mailer

    runner = CliRunner()
    company_id = (
        runner.invoke(cli, ["create-company", "--kind", "CNF", "--name", "Partner"])
        .output.strip()
        .split()[-1]
    )
    runner.invoke(
        cli, ["invite", "--company-id", company_id, "--email", "r@example.com", "--role", "CNF_REVIEWER"]
    )
    token = mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]
    reviewer = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": "R", "last_name": "V", "password": "reviewer-pass"},
    )
    rt = reviewer.json()["access_token"]
    owner = register(client)["access_token"]
    s = _create(client, owner)
    assert client.get("/api/v1/shipments", headers=auth(rt)).status_code == 403
    assert client.get(f"/api/v1/shipments/{s['id']}", headers=auth(rt)).status_code == 403
    assert client.get("/api/v1/activity", headers=auth(rt)).status_code == 403
