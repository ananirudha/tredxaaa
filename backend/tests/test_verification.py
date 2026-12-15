import pytest

from app.core.config import get_settings
from app.services import ai_processing
from app.services.ai_provider import ExtractedField, ExtractionResult, set_extractor
from tests.conftest import auth, register

NAMES = {
    "COMMERCIAL_INVOICE": "Commercial Invoice",
    "PACKING_LIST": "Detailed Packing List",
    "BILL_OF_LADING": "Bill of Lading / Air Waybill",
}


class FieldsByType:
    """Fake AI: returns the fields set for the document type the file was uploaded as."""

    def __init__(self):
        self.fields: dict[str, dict[str, str]] = {}

    def extract(self, *, declared_type, **kwargs):
        code = next(c for c, n in NAMES.items() if n == declared_type)
        return ExtractionResult(
            model="fake",
            detected_type=code,
            readability="READABLE",
            fields=[ExtractedField(k, v, 1, None) for k, v in self.fields[code].items()],
        )


@pytest.fixture
def fake(monkeypatch):
    extractor = FieldsByType()
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key-not-real")
    set_extractor(extractor)
    yield extractor
    set_extractor(None)


@pytest.fixture
def owner(client):
    token = register(client, company_name="Owner Co")["access_token"]
    status = client.get("/api/v1/ai/status", headers=auth(token)).json()
    client.post(
        "/api/v1/ai/consent",
        headers=auth(token),
        json={"accept": True, "policy_version": status["policy_version"]},
    )
    return token


def _shipment(client, token, **extra):
    return client.post("/api/v1/shipments", headers=auth(token), json={"title": "DEV SAMPLE", **extra}).json()


_counter = iter(range(10_000))


def _upload(client, db, token, shipment_id, type_code):
    content = f"%PDF-1.4\n% DEV SAMPLE {type_code} {next(_counter)}\n%%EOF\n".encode()
    res = client.post(
        f"/api/v1/shipments/{shipment_id}/documents",
        headers=auth(token),
        files=[("files", (f"{type_code.lower()}.pdf", content, "application/pdf"))],
        data={"document_type": type_code},
    )
    doc = res.json()["results"][0]["document"]
    ai_processing.process_due_jobs(db)
    return doc


def _doc(client, token, doc_id):
    return client.get(f"/api/v1/documents/{doc_id}", headers=auth(token)).json()


def _verification(client, token, shipment_id):
    return client.get(f"/api/v1/shipments/{shipment_id}/verification", headers=auth(token)).json()


def _stage(client, token, shipment_id, stage):
    s = client.get(f"/api/v1/shipments/{shipment_id}", headers=auth(token)).json()
    return next(st for st in s["timeline"]["stages"] if st["stage"] == stage)


def test_quantity_mismatch_is_reported_with_both_values(client, db, owner, fake):
    fake.fields = {
        "COMMERCIAL_INVOICE": {"total_quantity": "98,500 KGS", "seller": "Ningbo Cotton Co., Ltd"},
        "PACKING_LIST": {"total_quantity": "100,000 kg", "seller": "NINGBO COTTON CO LTD"},
    }
    s = _shipment(client, owner)
    ci = _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    assert _doc(client, owner, ci["id"])["verification_status"] == "PENDING"  # nothing to compare yet
    pl = _upload(client, db, owner, s["id"], "PACKING_LIST")

    v = _verification(client, owner, s["id"])
    by_code = {f["check_code"]: f for f in v["findings"]}
    qty = by_code["ci_pl_quantity"]
    assert qty["severity"] == "MISMATCH" and qty["message"] == "The quantities differ by 1,500 kg."
    assert [(e["label"], e["value"], e["page"]) for e in qty["evidence"]] == [
        ("Commercial Invoice", "98,500 KGS", 1),
        ("Detailed Packing List", "100,000 kg", 1),
    ]
    assert by_code["ci_pl_seller"]["severity"] == "PASS"
    assert v["run"]["summary"]["MISMATCH"] == 1 and v["run"]["summary"]["PASS"] == 1
    assert _doc(client, owner, ci["id"])["verification_status"] == "MISMATCH_DETECTED"
    assert _doc(client, owner, pl["id"])["verification_status"] == "MISMATCH_DETECTED"
    feed = client.get("/api/v1/activity", headers=auth(owner)).json()["items"]
    assert any(e["event_type"] == "verification.completed" and "1 mismatch" in e["description"] for e in feed)

    # A mismatch cannot be waved through.
    res = client.post(
        f"/api/v1/verification-findings/{qty['id']}/acknowledge", headers=auth(owner), json={"note": "fine"}
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "cannot_acknowledge"


def test_corrected_documents_complete_documents_review_but_not_clearance(client, db, owner, fake):
    fake.fields = {
        "COMMERCIAL_INVOICE": {"total_quantity": "98,500 kg", "port_of_discharge": "Chittagong, Bangladesh"},
        "PACKING_LIST": {
            "total_quantity": "100 MT",
            "gross_weight": "101,200 KGS",
            "package_count": "400 bales",
        },
        "BILL_OF_LADING": {
            "port_of_discharge": "Chattogram Port",
            "gross_weight": "101.2 MT",
            "package_count": "400",
        },
    }
    s = _shipment(client, owner)
    for code in ("LETTER_OF_CREDIT", "LCA_FORM", "INSURANCE_COVER_NOTE", "IMPORT_PERMIT"):
        client.patch(
            f"/api/v1/shipments/{s['id']}/requirements/{code}",
            headers=auth(owner),
            json={"condition_applies": False},
        )
    ci = _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    _upload(client, db, owner, s["id"], "PACKING_LIST")
    bl = _upload(client, db, owner, s["id"], "BILL_OF_LADING")
    readiness = client.get(f"/api/v1/shipments/{s['id']}/readiness", headers=auth(owner)).json()
    # Both sides of a mismatch are flagged: the checks cannot tell which document is wrong.
    assert readiness["needed"] == 3 and readiness["ready"] == 1
    assert _stage(client, owner, s["id"], "DOCUMENTS_REVIEW")["status"] == "IN_PROGRESS"

    # Upload the corrected invoice: everything now agrees.
    fake.fields["COMMERCIAL_INVOICE"]["total_quantity"] = "100,000 kg"
    client.post(
        f"/api/v1/documents/{ci['id']}/versions",
        headers=auth(owner),
        files={"file": ("ci-v2.pdf", b"%PDF-1.4\n% DEV SAMPLE corrected\n%%EOF\n", "application/pdf")},
    )
    ai_processing.process_due_jobs(db)
    assert _doc(client, owner, ci["id"])["verification_status"] == "VERIFIED"
    readiness = client.get(f"/api/v1/shipments/{s['id']}/readiness", headers=auth(owner)).json()
    assert readiness["readiness_percent"] == 100
    review = _stage(client, owner, s["id"], "DOCUMENTS_REVIEW")
    assert review["status"] == "COMPLETED"
    # Passing document checks never clears customs.
    assert _stage(client, owner, s["id"], "CNF_CLEARANCE")["status"] == "PENDING"

    # Removing a needed document reopens the stage.
    client.delete(f"/api/v1/documents/{bl['id']}", headers=auth(owner))
    assert _stage(client, owner, s["id"], "DOCUMENTS_REVIEW")["status"] == "IN_PROGRESS"


def test_needs_review_can_be_accepted_with_a_note(client, db, owner, fake):
    fake.fields = {
        "COMMERCIAL_INVOICE": {"port_of_loading": "Ningbo, China"},
        "BILL_OF_LADING": {"port_of_loading": "Shanghai"},
    }
    s = _shipment(client, owner)
    ci = _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    _upload(client, db, owner, s["id"], "BILL_OF_LADING")
    finding = next(
        f for f in _verification(client, owner, s["id"])["findings"] if f["check_code"] == "ci_bl_pol"
    )
    assert finding["severity"] == "NEEDS_REVIEW"
    assert _doc(client, owner, ci["id"])["verification_status"] == "NEEDS_REVIEW"

    url = f"/api/v1/verification-findings/{finding['id']}/acknowledge"
    assert client.post(url, headers=auth(owner), json={"note": " "}).status_code == 422
    res = client.post(
        url, headers=auth(owner), json={"note": "Transhipped via Shanghai, confirmed with forwarder"}
    )
    assert res.status_code == 200
    assert res.json()["findings"][0]["acknowledged"] is True
    assert _doc(client, owner, ci["id"])["verification_status"] == "VERIFIED"
    # The acceptance survives a re-run; the old finding id is now stale.
    rerun = client.post(f"/api/v1/shipments/{s['id']}/verification", headers=auth(owner)).json()
    assert rerun["findings"][0]["acknowledged"] is True
    assert client.post(url, headers=auth(owner), json={"note": "again"}).status_code == 409


def test_shipment_record_checks_follow_edits(client, db, owner, fake):
    fake.fields = {"COMMERCIAL_INVOICE": {"hs_codes": "5201.00"}, "PACKING_LIST": {}}
    s = _shipment(client, owner, hs_code="5205.11")
    _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    finding = _verification(client, owner, s["id"])["findings"][0]
    assert finding["check_code"] == "ci_shipment_hs" and finding["severity"] == "NEEDS_REVIEW"
    assert finding["evidence"][1] == {
        "source": "shipment",
        "label": "Shipment record",
        "value": "5205.11",
        "page": None,
        "quote": None,
        "document_id": None,
        "version_id": None,
        "field_key": "hs_code",
    }
    client.patch(f"/api/v1/shipments/{s['id']}", headers=auth(owner), json={"hs_code": "5201.00"})
    assert _verification(client, owner, s["id"])["findings"][0]["severity"] == "PASS"


def test_verification_is_isolated(client, db, owner, fake):
    fake.fields = {
        "COMMERCIAL_INVOICE": {"port_of_loading": "Ningbo"},
        "BILL_OF_LADING": {"port_of_loading": "Xiamen"},
    }
    s = _shipment(client, owner)
    _upload(client, db, owner, s["id"], "COMMERCIAL_INVOICE")
    _upload(client, db, owner, s["id"], "BILL_OF_LADING")
    finding = _verification(client, owner, s["id"])["findings"][0]
    other = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    assert client.get(f"/api/v1/shipments/{s['id']}/verification", headers=auth(other)).status_code == 404
    assert client.post(f"/api/v1/shipments/{s['id']}/verification", headers=auth(other)).status_code == 404
    res = client.post(
        f"/api/v1/verification-findings/{finding['id']}/acknowledge", headers=auth(other), json={"note": "x"}
    )
    assert res.status_code == 404


def test_no_documents_means_no_run(client, owner):
    s = _shipment(client, owner)
    assert _verification(client, owner, s["id"]) == {"run": None, "findings": []}
    manual = client.post(f"/api/v1/shipments/{s['id']}/verification", headers=auth(owner)).json()
    assert manual["findings"] == [] and manual["run"]["summary"]["documents_compared"] == 0
