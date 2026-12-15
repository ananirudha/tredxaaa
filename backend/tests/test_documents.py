import pytest
from typer.testing import CliRunner

from app.cli import cli
from app.core.config import get_settings
from app.services import mailer
from app.services.documents import clean_filename
from tests.conftest import auth, register

PDF = b"%PDF-1.4\n% test invoice\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def _shipment(client, token, title="Raw cotton import"):
    res = client.post("/api/v1/shipments", headers=auth(token), json={"title": title})
    assert res.status_code == 201, res.text
    return res.json()


def _upload(client, token, shipment_id, files, document_type=None):
    data = {"document_type": document_type} if document_type else {}
    return client.post(
        f"/api/v1/shipments/{shipment_id}/documents",
        headers=auth(token),
        files=[("files", f) for f in files],
        data=data,
    )


def _one(client, token, shipment_id, name="invoice.pdf", content=PDF, document_type="COMMERCIAL_INVOICE"):
    res = _upload(client, token, shipment_id, [(name, content, "application/pdf")], document_type)
    assert res.status_code == 201, res.text
    result = res.json()["results"][0]
    assert result["ok"], result
    return result["document"]


@pytest.fixture
def owner(client):
    return register(client, company_name="Owner Co")["access_token"]


def test_document_types_and_categories(client, owner):
    res = client.get("/api/v1/document-types", headers=auth(owner)).json()
    assert [c["code"] for c in res["categories"]][:5] == [
        "IMPORT_DOCUMENTS",
        "EXPORT_DOCUMENTS",
        "SHIPMENT_DOCUMENTS",
        "PRODUCT_CERTIFICATES",
        "VERIFICATION_REPORTS",
    ]
    types = {t["code"]: t for t in res["types"]}
    assert types["COMMERCIAL_INVOICE"]["uploadable"] is True
    assert types["VERIFICATION_REPORT"]["uploadable"] is False


def test_upload_creates_document_version_and_starts_documents_review(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"])
    assert doc["document_type"] == "COMMERCIAL_INVOICE"
    assert doc["category"] == "SHIPMENT_DOCUMENTS"
    assert doc["processing_status"] == "UPLOADED"
    assert doc["verification_status"] == "NOT_VERIFIED"
    assert doc["version_count"] == 1
    v = doc["current_version"]
    assert v["version_number"] == 1 and v["mime_type"] == "application/pdf" and v["size_bytes"] == len(PDF)
    assert v["uploaded_by"] == "Test Owner"

    shipment = client.get(f"/api/v1/shipments/{s['id']}", headers=auth(owner)).json()
    review = next(st for st in shipment["timeline"]["stages"] if st["stage"] == "DOCUMENTS_REVIEW")
    assert review["status"] == "IN_PROGRESS"  # started, never completed by an upload

    feed = client.get("/api/v1/activity", headers=auth(owner)).json()["items"]
    assert feed[0]["event_type"] == "document.uploaded"


def test_upload_without_type_is_unclassified(client, owner):
    s = _shipment(client, owner)
    res = _upload(client, owner, s["id"], [("scan.png", PNG, "image/png")])
    assert res.json()["results"][0]["document"]["document_type"] == "UNCLASSIFIED"


def test_rejects_wrong_types_spoofed_contents_and_reports_per_file(client, owner):
    s = _shipment(client, owner)
    res = _upload(
        client,
        owner,
        s["id"],
        [
            ("good.pdf", PDF, "application/pdf"),
            ("notes.txt", b"hello", "text/plain"),
            ("fake.pdf", b"MZ\x90\x00 not a pdf", "application/pdf"),
            ("photo.jpg", PNG, "image/jpeg"),  # PNG bytes with a .jpg name
            ("empty.pdf", b"", "application/pdf"),
            ("photo.jpeg", JPG, "image/jpeg"),
        ],
        "COMMERCIAL_INVOICE",
    )
    assert res.status_code == 201
    results = {r["filename"]: r for r in res.json()["results"]}
    assert results["good.pdf"]["ok"] and results["photo.jpeg"]["ok"]
    assert results["notes.txt"]["error"]["code"] == "unsupported_file_type"
    assert results["fake.pdf"]["error"]["code"] == "unsupported_file_type"
    assert results["photo.jpg"]["error"]["code"] == "unsupported_file_type"
    assert results["empty.pdf"]["error"]["code"] == "empty_file"
    listed = client.get(f"/api/v1/documents?shipment_id={s['id']}", headers=auth(owner)).json()["items"]
    assert len(listed) == 2


def test_rejects_files_over_the_size_limit(client, owner, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    s = _shipment(client, owner)
    big = PDF + b"0" * (1024 * 1024)
    res = _upload(client, owner, s["id"], [("big.pdf", big, "application/pdf")], "PACKING_LIST")
    assert res.json()["results"][0]["error"]["code"] == "file_too_large"


def test_duplicate_file_in_same_shipment_is_rejected(client, owner):
    s = _shipment(client, owner)
    _one(client, owner, s["id"])
    res = _upload(client, owner, s["id"], [("again.pdf", PDF, "application/pdf")], "PACKING_LIST")
    assert res.json()["results"][0]["error"]["code"] == "duplicate_file"
    # The same file on a different shipment is fine.
    other = _shipment(client, owner, "Second")
    _one(client, owner, other["id"])


def test_filename_is_cleaned(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"], name="../../etc/passwd.pdf")
    assert doc["current_version"]["original_filename"] == "passwd.pdf"
    assert clean_filename("C:\\x\\in\x00voice\x1f.pdf") == "invoice.pdf"
    assert clean_filename("") == "document"


def test_system_document_types_cannot_be_uploaded(client, owner):
    s = _shipment(client, owner)
    res = _upload(client, owner, s["id"], [("r.pdf", PDF, "application/pdf")], "VERIFICATION_REPORT")
    assert res.status_code == 403
    res = _upload(client, owner, s["id"], [("r.pdf", PDF, "application/pdf")], "NOT_A_TYPE")
    assert res.status_code == 422


def test_new_version_replaces_current_and_keeps_history(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"])
    v2 = PDF + b"% corrected\n"
    res = client.post(
        f"/api/v1/documents/{doc['id']}/versions",
        headers=auth(owner),
        files={"file": ("invoice-v2.pdf", v2, "application/pdf")},
        data={"note": "Quantity corrected"},
    )
    assert res.status_code == 201, res.text
    updated = res.json()
    assert updated["version_count"] == 2
    assert updated["current_version"]["version_number"] == 2
    assert updated["current_version"]["change_note"] == "Quantity corrected"

    versions = client.get(f"/api/v1/documents/{doc['id']}/versions", headers=auth(owner)).json()
    assert [v["version_number"] for v in versions] == [2, 1]
    assert versions[0]["superseded_at"] is None and versions[1]["superseded_at"] is not None

    same = client.post(
        f"/api/v1/documents/{doc['id']}/versions",
        headers=auth(owner),
        files={"file": ("again.pdf", v2, "application/pdf")},
    )
    assert same.status_code == 409


def test_private_download_link(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"])
    vid = doc["current_version"]["id"]
    link = client.get(f"/api/v1/document-versions/{vid}/download", headers=auth(owner))
    assert link.status_code == 200
    body = link.json()
    assert body["url"].startswith("/api/v1/files/") and body["expires_in"] == 300
    file = client.get(body["url"])
    assert file.status_code == 200
    assert file.content == PDF
    assert file.headers["content-type"] == "application/pdf"
    assert file.headers["content-disposition"].startswith('attachment; filename="invoice.pdf"')
    assert file.headers["x-content-type-options"] == "nosniff"
    assert "no-store" in file.headers["cache-control"]

    assert client.get("/api/v1/files/not-a-token").status_code == 403
    # Without a sign-in, the link endpoint refuses.
    assert client.get(f"/api/v1/document-versions/{vid}/download").status_code == 401


def test_documents_are_isolated_between_companies(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"])
    other = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    vid = doc["current_version"]["id"]
    assert client.get(f"/api/v1/documents/{doc['id']}", headers=auth(other)).status_code == 404
    assert client.get(f"/api/v1/documents/{doc['id']}/versions", headers=auth(other)).status_code == 404
    assert client.get(f"/api/v1/document-versions/{vid}/download", headers=auth(other)).status_code == 404
    assert client.delete(f"/api/v1/documents/{doc['id']}", headers=auth(other)).status_code == 404
    assert client.get("/api/v1/documents", headers=auth(other)).json()["items"] == []
    res = _upload(client, other, s["id"], [("x.pdf", PDF + b"x", "application/pdf")])
    assert res.status_code == 404
    assert client.get(f"/api/v1/shipments/{s['id']}/readiness", headers=auth(other)).status_code == 404
    new_version = client.post(
        f"/api/v1/documents/{doc['id']}/versions",
        headers=auth(other),
        files={"file": ("x.pdf", PDF + b"y", "application/pdf")},
    )
    assert new_version.status_code == 404


def test_cnf_reviewer_has_no_document_access(client, owner):
    runner = CliRunner()
    created = runner.invoke(cli, ["create-company", "--kind", "CNF", "--name", "Partner Under Test"])
    company_id = created.output.strip().split()[-1]
    runner.invoke(
        cli, ["invite", "--company-id", company_id, "--email", "rv@example.com", "--role", "CNF_REVIEWER"]
    )
    token = mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]
    reviewer = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": "R", "last_name": "V", "password": "reviewer-pass"},
    ).json()["access_token"]
    assert client.get("/api/v1/documents", headers=auth(reviewer)).status_code == 403
    assert client.get("/api/v1/document-types", headers=auth(reviewer)).status_code == 403


def test_soft_delete_hides_document_and_its_links(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"])
    link = client.get(
        f"/api/v1/document-versions/{doc['current_version']['id']}/download", headers=auth(owner)
    ).json()
    assert client.delete(f"/api/v1/documents/{doc['id']}", headers=auth(owner)).status_code == 200
    assert client.get(f"/api/v1/documents/{doc['id']}", headers=auth(owner)).status_code == 404
    assert client.get(link["url"]).status_code == 404
    # Once deleted, the same file can be uploaded again.
    _one(client, owner, s["id"])


def test_archived_shipment_documents_are_read_only(client, owner):
    s = _shipment(client, owner)
    doc = _one(client, owner, s["id"])
    assert client.delete(f"/api/v1/shipments/{s['id']}", headers=auth(owner)).status_code == 200
    res = _upload(client, owner, s["id"], [("x.pdf", PDF + b"z", "application/pdf")])
    assert res.status_code == 409
    assert client.delete(f"/api/v1/documents/{doc['id']}", headers=auth(owner)).status_code == 409


def test_search_and_filters(client, owner):
    s = _shipment(client, owner)
    _one(client, owner, s["id"], name="CI-0098.pdf")
    _one(client, owner, s["id"], name="packing.pdf", content=PDF + b"p", document_type="PACKING_LIST")
    q = client.get("/api/v1/documents?q=CI-0098", headers=auth(owner)).json()["items"]
    assert [d["current_version"]["original_filename"] for d in q] == ["CI-0098.pdf"]
    by_type = client.get("/api/v1/documents?document_type=PACKING_LIST", headers=auth(owner)).json()["items"]
    assert len(by_type) == 1
    by_cat = client.get("/api/v1/documents?category=IMPORT_DOCUMENTS", headers=auth(owner)).json()["items"]
    assert by_cat == []
    page = client.get("/api/v1/documents?limit=1", headers=auth(owner)).json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    rest = client.get(f"/api/v1/documents?limit=1&cursor={page['next_cursor']}", headers=auth(owner)).json()
    assert len(rest["items"]) == 1 and rest["items"][0]["id"] != page["items"][0]["id"]


def test_readiness_follows_the_formula(client, owner):
    s = _shipment(client, owner)
    url = f"/api/v1/shipments/{s['id']}/readiness"
    r = client.get(url, headers=auth(owner)).json()
    reqs = {x["document_type"]: x for x in r["requirements"]}
    assert reqs["COMMERCIAL_INVOICE"]["requirement"] == "REQUIRED"
    assert reqs["LETTER_OF_CREDIT"]["requirement"] == "CONDITIONAL"
    assert reqs["COMMERCIAL_INVOICE"]["source_verified"] is False
    # 3 required + 4 conditional not yet confirmed as not applying.
    assert r["needed"] == 7 and r["unconfirmed_conditions"] == 4
    assert r["readiness_percent"] == 0 and r["upload_percent"] == 0 and r["missing"] == 7
    assert r["verification_available"] is False

    _one(client, owner, s["id"])
    r = client.get(url, headers=auth(owner)).json()
    reqs = {x["document_type"]: x for x in r["requirements"]}
    assert reqs["COMMERCIAL_INVOICE"]["state"] == "uploaded"
    assert r["uploaded"] == 1 and r["upload_percent"] == 14
    # Uploaded is not ready: readiness needs processing and verification.
    assert r["readiness_percent"] == 0 and r["ready"] == 0

    # The importer confirms LC payment is not used: LC and LCA drop out.
    for code in ("LETTER_OF_CREDIT", "LCA_FORM"):
        res = client.patch(
            f"/api/v1/shipments/{s['id']}/requirements/{code}",
            headers=auth(owner),
            json={"condition_applies": False},
        )
        assert res.status_code == 200
    r = res.json()
    assert r["needed"] == 5 and r["unconfirmed_conditions"] == 2 and r["not_applicable"] == 2
    assert r["upload_percent"] == 20


def test_requirement_changes_need_a_note_when_lowering(client, owner):
    s = _shipment(client, owner)
    url = f"/api/v1/shipments/{s['id']}/requirements/BILL_OF_LADING"
    res = client.patch(url, headers=auth(owner), json={"requirement": "NOT_APPLICABLE"})
    assert res.status_code == 422 and res.json()["error"]["code"] == "note_required"
    res = client.patch(
        url, headers=auth(owner), json={"requirement": "NOT_APPLICABLE", "note": "Courier, no B/L"}
    )
    assert res.status_code == 200
    bl = next(x for x in res.json()["requirements"] if x["document_type"] == "BILL_OF_LADING")
    assert bl["needed"] is False and bl["set_by"] == "USER" and bl["note"] == "Courier, no B/L"
    # Condition can only be confirmed on conditional items.
    res = client.patch(url, headers=auth(owner), json={"condition_applies": True})
    assert res.status_code == 409
    # A document type without a default rule can be added to the checklist.
    res = client.patch(
        f"/api/v1/shipments/{s['id']}/requirements/PHYTOSANITARY_CERTIFICATE",
        headers=auth(owner),
        json={"requirement": "REQUIRED"},
    )
    assert any(
        x["document_type"] == "PHYTOSANITARY_CERTIFICATE" and x["needed"] for x in res.json()["requirements"]
    )


def test_reclassify_document(client, owner):
    s = _shipment(client, owner)
    res = _upload(client, owner, s["id"], [("scan.png", PNG, "image/png")])
    doc = res.json()["results"][0]["document"]
    res = client.patch(
        f"/api/v1/documents/{doc['id']}",
        headers=auth(owner),
        json={"document_type": "PACKING_LIST", "issuer": "Exporter Ltd"},
    )
    assert res.status_code == 200
    assert res.json()["document_type"] == "PACKING_LIST" and res.json()["issuer"] == "Exporter Ltd"
