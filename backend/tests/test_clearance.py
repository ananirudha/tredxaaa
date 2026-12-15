from app.services import mailer
from tests.conftest import auth, register

AGENT = {
    "agent_name": "DEV SAMPLE C&F Agency",
    "agent_email": "agent@example.com",
    "customs_station": "Chattogram",
}


def _token(client, email="owner@example.com", company="Owner Co"):
    return register(client, email=email, company_name=company)["access_token"]


def _shipment(client, t, **extra):
    res = client.post(
        "/api/v1/shipments",
        headers=auth(t),
        json={"title": "DEV SAMPLE cotton", "port_of_discharge": "Chattogram", **extra},
    )
    assert res.status_code == 201, res.text
    return res.json()


def _status(client, t, sid, status):
    res = client.post(f"/api/v1/shipments/{sid}/status", headers=auth(t), json={"status": status})
    assert res.status_code == 200, res.text
    return res.json()


def _stage(client, t, sid, stage="CNF_CLEARANCE"):
    s = client.get(f"/api/v1/shipments/{sid}", headers=auth(t)).json()
    return next(st for st in s["timeline"]["stages"] if st["stage"] == stage)


def _step(client, t, cid, key, **body):
    return client.post(f"/api/v1/clearances/{cid}/steps/{key}", headers=auth(t), json=body)


def test_open_clearance_sets_stage_and_agent(client):
    t = _token(client)
    s = _shipment(client, t)
    cands = client.get("/api/v1/clearances/candidates", headers=auth(t)).json()
    assert [c["id"] for c in cands] == [s["id"]]

    res = client.post("/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT})
    assert res.status_code == 201, res.text
    case = res.json()
    assert case["reference"].startswith("CLR-") and case["status"] == "IN_PROGRESS"
    assert [st["status"] for st in case["steps"]] == ["PENDING"] * 6
    assert case["next_step"] == "DOCUMENTS_REVIEWED" and case["can_release"] is True
    assert case["documents"]["documents_review"] in ("PENDING", "IN_PROGRESS")
    stage = _stage(client, t, s["id"])
    assert stage["status"] == "IN_PROGRESS" and stage["responsible_party"] == AGENT["agent_name"]
    parties = client.get(f"/api/v1/shipments/{s['id']}", headers=auth(t)).json()["parties"]
    assert any(p["role"] == "CNF_AGENT" and p["name"] == AGENT["agent_name"] for p in parties)

    again = client.post("/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT})
    assert again.status_code == 409
    assert client.get("/api/v1/clearances/candidates", headers=auth(t)).json() == []


def test_steps_in_order_with_required_details_and_release(client):
    t = _token(client)
    s = _shipment(client, t)
    cid = client.post("/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT}).json()[
        "id"
    ]

    # Steps go in order.
    res = _step(client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="COMPLETED", bill_of_entry_number="C-1")
    assert res.status_code == 409 and res.json()["error"]["code"] == "previous_steps"
    # Tradexa's checks are not complete (no documents), so the team must say what was reviewed.
    res = _step(client, t, cid, "DOCUMENTS_REVIEWED", status="COMPLETED")
    assert res.status_code == 422 and res.json()["error"]["code"] == "note_required"
    assert (
        _step(
            client, t, cid, "DOCUMENTS_REVIEWED", status="COMPLETED", note="Agent checked originals"
        ).status_code
        == 200
    )

    res = _step(client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="COMPLETED")
    assert res.json()["error"]["code"] == "bill_of_entry_required"
    case = _step(
        client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="COMPLETED", bill_of_entry_number="C-123"
    ).json()
    assert case["bill_of_entry_number"] == "C-123" and case["bill_of_entry_date"]
    # Not arrived yet: the shipment stays where it was.
    assert client.get(f"/api/v1/shipments/{s['id']}", headers=auth(t)).json()["status"] == "PLANNED"

    # Blocking needs a note and blocks the timeline stage; the dashboard shows it.
    assert _step(client, t, cid, "ASSESSMENT_RECEIVED", status="BLOCKED").status_code == 422
    assert (
        _step(
            client, t, cid, "ASSESSMENT_RECEIVED", status="BLOCKED", note="Waiting for HS query"
        ).status_code
        == 200
    )
    assert _stage(client, t, s["id"])["status"] == "BLOCKED"
    items = client.get("/api/v1/dashboard/summary", headers=auth(t)).json()["attention"]
    assert any(i["kind"] == "clearance_blocked" and i["page"] == "Clearance" for i in items)

    assert _step(client, t, cid, "ASSESSMENT_RECEIVED", status="COMPLETED").json()["error"]["code"] == (
        "assessment_required"
    )
    case = _step(client, t, cid, "ASSESSMENT_RECEIVED", status="COMPLETED", assessed_duty="412500.50").json()
    assert case["assessed_duty"] == "412500.50" and case["blocked"] is False
    assert _stage(client, t, s["id"])["status"] == "IN_PROGRESS"

    assert (
        _step(client, t, cid, "DUTY_PAID", status="COMPLETED", duty_payment_reference="PAY-9").status_code
        == 200
    )
    assert (
        _step(client, t, cid, "DUTY_PAID", status="NOT_APPLICABLE").json()["error"]["code"] == "not_skippable"
    )
    assert (
        _step(
            client, t, cid, "PHYSICAL_INSPECTION", status="NOT_APPLICABLE", note="No inspection"
        ).status_code
        == 200
    )

    # Release needs the goods to have arrived, and arrival with a lodged Bill of Entry starts customs.
    res = _step(client, t, cid, "RELEASE_ORDER_ISSUED", status="COMPLETED", release_order_number="R-1")
    assert res.status_code == 409 and res.json()["error"]["code"] == "not_arrived"
    _status(client, t, s["id"], "IN_TRANSIT")
    assert _status(client, t, s["id"], "ARRIVED")["status"] == "CLEARANCE_IN_PROGRESS"
    # Delivery cannot be recorded while customs still holds the goods.
    res = client.post(f"/api/v1/shipments/{s['id']}/status", headers=auth(t), json={"status": "DELIVERED"})
    assert res.status_code == 409 and res.json()["error"]["code"] == "clearance_open"

    assert _step(client, t, cid, "RELEASE_ORDER_ISSUED", status="COMPLETED").status_code == 422
    case = _step(
        client, t, cid, "RELEASE_ORDER_ISSUED", status="COMPLETED", release_order_number="R-77"
    ).json()
    assert case["status"] == "RELEASED" and case["released_on"] and case["completed_steps"] == 5
    assert case["applicable_steps"] == 5 and case["next_step"] is None
    stage = _stage(client, t, s["id"])
    assert stage["status"] == "COMPLETED" and "R-77" in stage["note"]
    assert _step(client, t, cid, "DUTY_PAID", status="PENDING", note="x").status_code == 409
    assert _status(client, t, s["id"], "DELIVERED")["status"] == "DELIVERED"


def test_reopen_rules_and_cancel(client):
    t = _token(client)
    s = _shipment(client, t)
    cid = client.post("/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT}).json()[
        "id"
    ]
    _step(client, t, cid, "DOCUMENTS_REVIEWED", status="COMPLETED", note="ok")
    _step(client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="COMPLETED", bill_of_entry_number="C-1")
    res = _step(client, t, cid, "DOCUMENTS_REVIEWED", status="PENDING", note="Wrong set")
    assert res.status_code == 409 and res.json()["error"]["code"] == "later_steps_done"
    assert _step(client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="PENDING").status_code == 422
    case = _step(client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="PENDING", note="Amended").json()
    assert case["steps"][1]["status"] == "PENDING" and case["next_step"] == "BILL_OF_ENTRY_SUBMITTED"
    future = _step(client, t, cid, "BILL_OF_ENTRY_SUBMITTED", status="COMPLETED", completed_on="2999-01-01")
    assert future.status_code == 422

    res = client.post(f"/api/v1/clearances/{cid}/cancel", headers=auth(t), json={"reason": "Agent changed"})
    assert res.json()["status"] == "CANCELLED"
    assert _stage(client, t, s["id"])["status"] == "PENDING"
    # A new clearance can follow a cancelled one.
    res = client.post(
        "/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT, "agent_name": "Other"}
    )
    assert res.status_code == 201
    assert len(client.get("/api/v1/clearances", headers=auth(t)).json()) == 2


def test_staff_cannot_release_and_companies_are_isolated(client):
    owner = _token(client)
    s = _shipment(client, owner)
    cid = client.post(
        "/api/v1/clearances", headers=auth(owner), json={"shipment_id": s["id"], **AGENT}
    ).json()["id"]
    for key, extra in [
        ("DOCUMENTS_REVIEWED", {"note": "ok"}),
        ("BILL_OF_ENTRY_SUBMITTED", {"bill_of_entry_number": "C-1"}),
        ("ASSESSMENT_RECEIVED", {"assessed_duty": "10"}),
        ("DUTY_PAID", {}),
        ("PHYSICAL_INSPECTION", {}),
    ]:
        assert _step(client, owner, cid, key, status="COMPLETED", **extra).status_code == 200, key
    _status(client, owner, s["id"], "ARRIVED")

    client.post(
        "/api/v1/company/invitations",
        headers=auth(owner),
        json={"email": "staff@example.com", "role": "IMPORTER_STAFF"},
    )
    token = mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]
    staff = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": "Staff", "last_name": "Member", "password": "staff-pass-1"},
    ).json()["access_token"]
    view = client.get(f"/api/v1/clearances/{cid}", headers=auth(staff)).json()
    assert view["can_release"] is False
    res = _step(client, staff, cid, "RELEASE_ORDER_ISSUED", status="COMPLETED", release_order_number="R-1")
    assert res.status_code == 403 and res.json()["error"]["code"] == "release_not_allowed"

    other = _token(client, email="other@example.com", company="Other Co")
    assert client.get(f"/api/v1/clearances/{cid}", headers=auth(other)).status_code == 404
    assert _step(client, other, cid, "DUTY_PAID", status="PENDING", note="x").status_code == 404
    assert client.get("/api/v1/clearances", headers=auth(other)).json() == []
    res = client.post("/api/v1/clearances", headers=auth(other), json={"shipment_id": s["id"], **AGENT})
    assert res.status_code == 404
