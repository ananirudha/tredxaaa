from tests.conftest import auth, register
from tests.test_clearance import AGENT, _shipment

URL = "/api/v1/partners"


def _token(client, email="owner@example.com", company="Owner Co"):
    return register(client, email=email, company_name=company)["access_token"]


def _create(client, t, **body):
    return client.post(URL, headers=auth(t), json=body)


def test_save_list_update_and_archive(client):
    t = _token(client)
    res = _create(
        client,
        t,
        kind="CNF_AGENT",
        name="  DEV SAMPLE   C&F Agency ",
        email="agent@example.com",
        license_number="DEV-LIC-1",
        customs_stations="Chattogram",
        preferred=True,
    )
    assert res.status_code == 201, res.text
    agent = res.json()
    assert agent["name"] == "DEV SAMPLE C&F Agency" and agent["preferred"] is True
    assert agent["usage"]["clearances"] == 0 and agent["history"] == []
    # Same name (any case) can't be saved twice; licence is for agents only.
    assert _create(client, t, kind="CNF_AGENT", name="dev sample c&f agency").status_code == 409
    assert _create(client, t, kind="EXPORTER", name="DEV SAMPLE Mills", license_number="X").status_code == 422
    assert _create(client, t, kind="EXPORTER", name="DEV SAMPLE Mills", country="cn").status_code == 422
    exp = _create(client, t, kind="EXPORTER", name="DEV SAMPLE Mills", country="CN").json()

    assert [p["kind"] for p in client.get(URL, headers=auth(t)).json()] == ["CNF_AGENT", "EXPORTER"]
    assert [p["id"] for p in client.get(URL, headers=auth(t), params={"kind": "EXPORTER"}).json()] == [
        exp["id"]
    ]

    res = client.patch(f"{URL}/{exp['id']}", headers=auth(t), json={"phone": "+880 1700 000000"})
    assert res.status_code == 200 and res.json()["phone"] == "+880 1700 000000"
    assert client.patch(f"{URL}/{exp['id']}", headers=auth(t), json={}).status_code == 409

    archived = client.post(f"{URL}/{agent['id']}/archive", headers=auth(t)).json()
    assert archived["archived_at"] and archived["preferred"] is False
    assert [p["id"] for p in client.get(URL, headers=auth(t)).json()] == [exp["id"]]
    assert len(client.get(URL, headers=auth(t), params={"include_archived": True}).json()) == 2
    assert client.patch(f"{URL}/{agent['id']}", headers=auth(t), json={"phone": "1"}).status_code == 409
    # Once archived the name is free again; restoring then clashes with the new entry.
    _create(client, t, kind="CNF_AGENT", name="DEV SAMPLE C&F Agency")
    assert client.post(f"{URL}/{agent['id']}/restore", headers=auth(t)).status_code == 409


def test_usage_history_and_suggestions_come_from_real_records(client):
    t = _token(client)
    s = _shipment(client, t)
    client.post("/api/v1/clearances", headers=auth(t), json={"shipment_id": s["id"], **AGENT})
    for title in ("DEV SAMPLE dyes", "DEV SAMPLE yarn"):
        client.post(
            "/api/v1/orders",
            headers=auth(t),
            json={"title": title, "exporter_name": "Dev Sample Mills", "exporter_country": "IN"},
        )
    cancelled = client.post(
        "/api/v1/orders", headers=auth(t), json={"title": "x", "exporter_name": "DEV SAMPLE Mills"}
    ).json()
    client.post(f"/api/v1/orders/{cancelled['id']}/cancel", headers=auth(t), json={})

    sugg = client.get(f"{URL}/suggestions", headers=auth(t), params={"kind": "EXPORTER"}).json()
    assert [(x["name"], x["times_used"], x["country"]) for x in sugg] == [("Dev Sample Mills", 2, "IN")]
    agents = client.get(f"{URL}/suggestions", headers=auth(t), params={"kind": "CNF_AGENT"}).json()
    assert agents[0]["name"] == AGENT["agent_name"] and agents[0]["customs_stations"] == "Chattogram"

    exp = _create(client, t, kind="EXPORTER", name="DEV SAMPLE MILLS").json()
    assert exp["usage"]["orders"] == 2 and exp["usage"]["active_orders"] == 2
    assert {h["title"] for h in exp["history"]} >= {"DEV SAMPLE dyes", "DEV SAMPLE yarn"}
    assert client.get(f"{URL}/suggestions", headers=auth(t), params={"kind": "EXPORTER"}).json() == []
    agent = _create(client, t, kind="CNF_AGENT", name=AGENT["agent_name"]).json()
    assert agent["usage"]["open_clearances"] == 1 and agent["history"][0]["type"] == "clearance"
    assert agent["usage"]["orders"] == 0  # an agent is never matched to orders


def test_partners_are_private_to_the_company(client):
    a = _token(client)
    b = _token(client, email="b@example.com", company="Other Co")
    p = _create(client, a, kind="EXPORTER", name="DEV SAMPLE Mills").json()
    assert client.get(URL, headers=auth(b)).json() == []
    assert client.get(f"{URL}/{p['id']}", headers=auth(b)).status_code == 404
    assert client.patch(f"{URL}/{p['id']}", headers=auth(b), json={"phone": "1"}).status_code == 404
    assert client.post(f"{URL}/{p['id']}/archive", headers=auth(b)).status_code == 404
    # Other companies can save the same name for themselves.
    assert _create(client, b, kind="EXPORTER", name="DEV SAMPLE Mills").status_code == 201
