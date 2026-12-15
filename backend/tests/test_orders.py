from tests.conftest import APP_HEADERS, auth, register

REQUEST = {
    "title": "DEV SAMPLE raw cotton",
    "hs_code": "5201.00",
    "quantity": "100",
    "quantity_unit": "MT",
    "incoterms": "cif",
    "preferred_origin_country": "IN",
    "port_of_discharge": "Chattogram",
}


def _token(client, email="owner@example.com", company="Owner Co"):
    return register(client, email=email, company_name=company)["access_token"]


def test_request_lifecycle_and_overview_count(client):
    t = _token(client)
    draft = client.post("/api/v1/import-requests", headers=auth(t), json=REQUEST)
    assert draft.status_code == 201, draft.text
    draft = draft.json()
    assert draft["status"] == "DRAFT" and draft["reference"].startswith("IR-") and draft["incoterms"] == "CIF"
    stat = client.get("/api/v1/dashboard/summary", headers=auth(t)).json()["stats"]["open_requests"]
    assert stat["count"] == 0 and stat["drafts"] == 1

    opened = client.post(f"/api/v1/import-requests/{draft['id']}/open", headers=auth(t)).json()
    assert opened["status"] == "OPEN" and opened["opened_at"]
    edited = client.patch(f"/api/v1/import-requests/{draft['id']}", headers=auth(t), json={"quantity": "120"})
    assert float(edited.json()["quantity"]) == 120
    assert (
        client.get("/api/v1/dashboard/summary", headers=auth(t)).json()["stats"]["open_requests"]["count"]
        == 1
    )

    closed = client.post(
        f"/api/v1/import-requests/{draft['id']}/close", headers=auth(t), json={"reason": "No longer needed"}
    ).json()
    assert closed["status"] == "CLOSED" and closed["close_reason"] == "No longer needed"
    res = client.patch(f"/api/v1/import-requests/{draft['id']}", headers=auth(t), json={"title": "x"})
    assert res.status_code == 409


def test_order_from_request_confirms_and_creates_shipment(client):
    t = _token(client)
    req = client.post("/api/v1/import-requests", headers=auth(t), json={**REQUEST, "open": True}).json()
    res = client.post(
        "/api/v1/orders",
        headers=auth(t),
        json={"import_request_id": req["id"], "total_amount": "182400.50", "currency": "USD"},
    )
    assert res.status_code == 201, res.text
    order = res.json()
    assert (
        order["title"] == REQUEST["title"] and order["hs_code"] == "5201.00" and order["incoterms"] == "CIF"
    )
    assert order["exporter_country"] == "IN" and order["total_amount"] == "182400.50"
    assert order["import_request_reference"] == req["reference"]
    assert client.get(f"/api/v1/import-requests/{req['id']}", headers=auth(t)).json()["status"] == "ORDERED"

    res = client.post(f"/api/v1/orders/{order['id']}/confirm", headers=auth(t), json={})
    assert res.status_code == 422 and res.json()["error"]["code"] == "exporter_required"
    client.patch(
        f"/api/v1/orders/{order['id']}",
        headers=auth(t),
        json={"exporter_name": "DEV SAMPLE Exporter", "exporter_contact_email": "exporter@example.com"},
    )
    confirmed = client.post(
        f"/api/v1/orders/{order['id']}/confirm", headers=auth(t), json={"estimated_arrival": "2027-02-01"}
    ).json()
    assert confirmed["status"] == "CONFIRMED" and confirmed["shipment_reference"].startswith("SHP-")

    s = client.get(f"/api/v1/shipments/{confirmed['shipment_id']}", headers=auth(t)).json()
    stages = {st["stage"]: st for st in s["timeline"]["stages"]}
    assert [stages[k]["status"] for k in ("REQUEST_CREATED", "EXPORTER_MATCHED", "ORDER_CONFIRMED")] == [
        "COMPLETED"
    ] * 3
    assert (
        stages["DOCUMENTS_REVIEW"]["status"] == "PENDING" and stages["CNF_CLEARANCE"]["status"] == "PENDING"
    )
    assert s["estimated_arrival"] == "2027-02-01" and s["port_of_discharge"] == "Chattogram"
    assert any(p["role"] == "EXPORTER" and p["name"] == "DEV SAMPLE Exporter" for p in s["parties"])

    res = client.post(f"/api/v1/orders/{order['id']}/shipment", headers=auth(t), json={})
    assert res.status_code == 409
    done = client.post(f"/api/v1/orders/{order['id']}/complete", headers=auth(t)).json()
    assert done["status"] == "COMPLETED"
    feed = [e["event_type"] for e in client.get("/api/v1/activity", headers=auth(t)).json()["items"]]
    for event in ("import_request.created", "order.created", "order.confirmed", "order.completed"):
        assert event in feed


def test_standalone_order_without_shipment_and_cancel(client):
    t = _token(client)
    res = client.post("/api/v1/orders", headers=auth(t), json={"exporter_name": "X"})
    assert res.status_code == 422 and res.json()["error"]["code"] == "title_required"
    res = client.post("/api/v1/orders", headers=auth(t), json={"title": "Dyes", "total_amount": "10"})
    assert res.status_code == 422 and res.json()["error"]["code"] == "currency_required"
    order = client.post(
        "/api/v1/orders", headers=auth(t), json={"title": "Dyes", "exporter_name": "X"}
    ).json()
    confirmed = client.post(
        f"/api/v1/orders/{order['id']}/confirm", headers=auth(t), json={"create_shipment": False}
    ).json()
    assert confirmed["shipment_id"] is None and confirmed["order_date"]
    later = client.post(f"/api/v1/orders/{order['id']}/shipment", headers=auth(t), json={}).json()
    s = client.get(f"/api/v1/shipments/{later['shipment_id']}", headers=auth(t)).json()
    first = next(st for st in s["timeline"]["stages"] if st["stage"] == "REQUEST_CREATED")
    assert first["status"] == "NOT_APPLICABLE"
    cancelled = client.post(
        f"/api/v1/orders/{order['id']}/cancel", headers=auth(t), json={"reason": "r"}
    ).json()
    assert cancelled["status"] == "CANCELLED"
    assert client.post(f"/api/v1/orders/{order['id']}/complete", headers=auth(t)).status_code == 409


def test_cancelling_the_order_reopens_its_request(client):
    t = _token(client)
    req = client.post("/api/v1/import-requests", headers=auth(t), json={**REQUEST, "open": True}).json()
    order = client.post("/api/v1/orders", headers=auth(t), json={"import_request_id": req["id"]}).json()
    client.post(f"/api/v1/orders/{order['id']}/cancel", headers=auth(t), json={})
    assert client.get(f"/api/v1/import-requests/{req['id']}", headers=auth(t)).json()["status"] == "OPEN"


def test_requests_and_orders_are_isolated(client):
    a = _token(client)
    b = _token(client, email="b@example.com", company="B Co")
    req = client.post("/api/v1/import-requests", headers=auth(a), json=REQUEST).json()
    order = client.post("/api/v1/orders", headers=auth(a), json={"title": "x"}).json()
    assert client.get(f"/api/v1/import-requests/{req['id']}", headers=auth(b)).status_code == 404
    assert client.get(f"/api/v1/orders/{order['id']}", headers=auth(b)).status_code == 404
    assert client.get("/api/v1/import-requests", headers=auth(b)).json() == []
    res = client.post("/api/v1/orders", headers=auth(b), json={"import_request_id": req["id"]})
    assert res.status_code == 404
    assert client.get("/api/v1/orders", headers=APP_HEADERS).status_code == 401
