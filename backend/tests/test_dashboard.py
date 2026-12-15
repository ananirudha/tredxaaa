from datetime import date, timedelta

from tests.conftest import auth, register
from tests.test_verification import _shipment, _upload, fake, owner  # noqa: F401  (fixtures)


def _summary(client, token):
    res = client.get("/api/v1/dashboard/summary", headers=auth(token))
    assert res.status_code == 200, res.text
    return res.json()


def _status(client, token, shipment_id, status):
    res = client.post(f"/api/v1/shipments/{shipment_id}/status", headers=auth(token), json={"status": status})
    assert res.status_code == 200, res.text


def test_new_company_sees_empty_dashboard_not_sample_numbers(client):
    token = register(client, company_name="Empty Co")["access_token"]
    d = _summary(client, token)
    assert d["stats"]["active_imports"] == {"count": 0, "added_this_month": 0}
    assert d["stats"]["in_transit"]["count"] == 0 and d["stats"]["in_transit"]["arriving_soon"] == 0
    assert d["stats"]["document_health"]["percent"] is None
    assert d["stats"]["open_requests"] == {"available": True, "count": 0, "drafts": 0, "active_orders": 0}
    assert d["priority"] is None
    assert d["attention"] == [] and d["attention_total"] == 0


def test_counts_follow_shipments(client):
    token = register(client, company_name="Counts Co")["access_token"]
    today = date.today()
    soon = _shipment(client, token, estimated_arrival=str(today + timedelta(days=3)))
    later = _shipment(client, token, estimated_arrival=str(today + timedelta(days=30)))
    cancelled = _shipment(client, token)
    _status(client, token, soon["id"], "IN_TRANSIT")
    _status(client, token, later["id"], "IN_TRANSIT")
    _status(client, token, cancelled["id"], "CANCELLED")

    d = _summary(client, token)
    assert d["stats"]["active_imports"] == {"count": 2, "added_this_month": 3}
    assert d["stats"]["in_transit"]["count"] == 2
    assert d["stats"]["in_transit"]["arriving_soon"] == 1
    health = d["stats"]["document_health"]
    assert health["percent"] == 0 and health["ready"] == 0 and health["needed"] > 0
    assert health["missing"] == health["needed"]

    missing = [i for i in d["attention"] if i["kind"] == "missing_documents"]
    assert [(i["shipment_reference"], i["level"]) for i in missing] == [
        (soon["reference"], "DUE_SOON"),
        (later["reference"], "UPDATE"),
    ]
    assert "arrives" in missing[0]["detail"] and missing[0]["page"] == "Documents"
    assert all(i["shipment_id"] != cancelled["id"] for i in d["attention"])


def test_mismatch_shows_on_priority_card_and_tops_attention(client, db, owner, fake):  # noqa: F811
    fake.fields = {
        "COMMERCIAL_INVOICE": {"total_quantity": "98,500 kg"},
        "PACKING_LIST": {"total_quantity": "100,000 kg"},
    }
    s = _shipment(client, owner, estimated_arrival=str(date.today() + timedelta(days=60)))
    _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    _upload(client, db, owner, s["id"], "PACKING_LIST")

    assert _summary(client, owner)["priority"] is None  # never picks one the importer did not mark
    assert client.put(f"/api/v1/shipments/{s['id']}/priority", headers=auth(owner)).status_code == 200

    d = _summary(client, owner)
    p = d["priority"]
    assert p["shipment"]["id"] == s["id"]
    assert p["issue"]["severity"] == "MISMATCH" and p["issue"]["count"] == 1
    assert p["issue"]["message"] == "The quantities differ by 1,500 kg."
    assert p["readiness_percent"] == 0
    first = d["attention"][0]
    assert first["level"] == "HIGH" and first["kind"] == "mismatch" and first["detail"].endswith("1 mismatch")
    assert d["stats"]["document_health"]["needs_attention"] == 2


def test_dashboard_is_isolated_per_company(client, db, owner, fake):  # noqa: F811
    fake.fields = {
        "COMMERCIAL_INVOICE": {"total_quantity": "1 kg"},
        "PACKING_LIST": {"total_quantity": "2 kg"},
    }
    s = _shipment(client, owner)
    _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    _upload(client, db, owner, s["id"], "PACKING_LIST")
    client.put(f"/api/v1/shipments/{s['id']}/priority", headers=auth(owner))

    other = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    d = _summary(client, other)
    assert d["stats"]["active_imports"]["count"] == 0
    assert d["priority"] is None and d["attention"] == []


def test_dashboard_requires_sign_in(client):
    assert client.get("/api/v1/dashboard/summary", headers={"X-Requested-With": "tradexa"}).status_code == 401
