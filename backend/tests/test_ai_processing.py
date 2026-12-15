from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import AuditLog, DocumentProcessingJob, JobStatus
from app.services import ai_processing, mailer
from app.services.ai_provider import (
    ExtractedField,
    ExtractionResult,
    ProviderError,
    parse_payload,
    set_extractor,
)
from tests.conftest import auth, register

PDF = b"%PDF-1.4\n% DEV SAMPLE invoice\n%%EOF\n"


class FakeExtractor:
    def __init__(self):
        self.calls = []
        self.result = ExtractionResult(
            model="fake-model",
            detected_type="COMMERCIAL_INVOICE",
            readability="READABLE",
            fields=[
                ExtractedField(
                    key="document_number", value="INV-DEV-001", page=1, quote="Invoice No: INV-DEV-001"
                ),
                ExtractedField(key="total_quantity", value="100,000", page=1, quote="Total 100,000 kg"),
            ],
            notes=["No signature on page 1"],
        )
        self.error: ProviderError | None = None

    def extract(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def owner(client):
    return register(client, company_name="Owner Co")["access_token"]


@pytest.fixture
def fake(monkeypatch):
    extractor = FakeExtractor()
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key-not-real")
    set_extractor(extractor)
    yield extractor
    set_extractor(None)


def _consent(client, token):
    status = client.get("/api/v1/ai/status", headers=auth(token)).json()
    res = client.post(
        "/api/v1/ai/consent",
        headers=auth(token),
        json={"accept": True, "policy_version": status["policy_version"]},
    )
    assert res.status_code == 200, res.text


def _upload(client, token, content=PDF, doc_type="COMMERCIAL_INVOICE"):
    s = client.post("/api/v1/shipments", headers=auth(token), json={"title": "DEV SAMPLE"}).json()
    res = client.post(
        f"/api/v1/shipments/{s['id']}/documents",
        headers=auth(token),
        files=[("files", ("invoice.pdf", content, "application/pdf"))],
        data={"document_type": doc_type},
    )
    return s, res.json()["results"][0]["document"]


def _doc(client, token, doc_id):
    return client.get(f"/api/v1/documents/{doc_id}", headers=auth(token)).json()


def test_status_when_not_configured(client, owner):
    status = client.get("/api/v1/ai/status", headers=auth(owner)).json()
    assert status["configured"] is False
    assert status["consent"] is None
    assert status["can_manage"] is True
    assert "Anthropic" in status["policy_text"]
    _, doc = _upload(client, owner)
    assert doc["processing_status"] == "UPLOADED"
    res = client.post(f"/api/v1/documents/{doc['id']}/process", headers=auth(owner))
    assert res.status_code == 503 and res.json()["error"]["code"] == "ai_not_configured"


def test_nothing_is_sent_without_consent(client, owner, db, fake):
    _, doc = _upload(client, owner)
    assert doc["processing_status"] == "UPLOADED"
    res = client.post(f"/api/v1/documents/{doc['id']}/process", headers=auth(owner))
    assert res.status_code == 409 and res.json()["error"]["code"] == "ai_consent_required"
    assert ai_processing.process_due_jobs(db) == 0
    assert fake.calls == []


def test_consent_requires_acceptance_and_current_policy(client, owner):
    res = client.post(
        "/api/v1/ai/consent", headers=auth(owner), json={"accept": False, "policy_version": "2026-12"}
    )
    assert res.status_code == 422
    res = client.post(
        "/api/v1/ai/consent", headers=auth(owner), json={"accept": True, "policy_version": "old"}
    )
    assert res.status_code == 409 and res.json()["error"]["code"] == "policy_changed"


def test_only_owner_can_turn_ai_on(client, owner):
    client.post("/api/v1/company/invitations", headers=auth(owner), json={"email": "staff@example.com"})
    token = mailer.outbox[-1].get_content().split("invite_token=")[1].split()[0]
    staff = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": "S", "last_name": "M", "password": "staff-pass-1"},
    ).json()["access_token"]
    assert client.get("/api/v1/ai/status", headers=auth(staff)).json()["can_manage"] is False
    res = client.post(
        "/api/v1/ai/consent", headers=auth(staff), json={"accept": True, "policy_version": "2026-12"}
    )
    assert res.status_code == 403
    assert client.delete("/api/v1/ai/consent", headers=auth(staff)).status_code == 403


def test_upload_is_queued_and_processed_but_not_verified(client, owner, db, fake):
    _consent(client, owner)
    status = client.get("/api/v1/ai/status", headers=auth(owner)).json()
    assert status["consent"]["granted_by"] == "Test Owner" and status["consent"]["current"] is True
    shipment, doc = _upload(client, owner)
    assert doc["processing_status"] == "QUEUED"

    assert ai_processing.process_due_jobs(db) == 1
    call = fake.calls[0]
    assert call["data"] == PDF and call["mime_type"] == "application/pdf"
    assert "total_quantity" in call["field_keys"] and "bin_number" not in call["field_keys"]
    assert "COMMERCIAL_INVOICE" in call["type_codes"] and "UNCLASSIFIED" not in call["type_codes"]

    after = _doc(client, owner, doc["id"])
    assert after["processing_status"] == "PROCESSED"
    # Reading is not verifying: with nothing to compare against, it waits for other documents.
    assert after["verification_status"] == "PENDING"

    ex = client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=auth(owner)).json()
    assert ex["job"]["status"] == "SUCCEEDED"
    fields = {f["key"]: f for f in ex["extraction"]["fields"]}
    assert fields["document_number"]["value"] == "INV-DEV-001"
    assert fields["total_quantity"]["label"] == "Total quantity" and fields["total_quantity"]["page"] == 1
    assert ex["extraction"]["notes"] == ["No signature on page 1"]
    assert ex["extraction"]["suggested_type"] is None

    readiness = client.get(f"/api/v1/shipments/{shipment['id']}/readiness", headers=auth(owner)).json()
    assert readiness["ready"] == 0 and readiness["readiness_percent"] == 0
    feed = client.get("/api/v1/activity", headers=auth(owner)).json()["items"]
    assert feed[0]["event_type"] == "document.processed" and feed[0]["actor_label"] == "Tradexa AI"

    # Extracted values never reach the audit log.
    for row in db.scalars(select(AuditLog)):
        assert "INV-DEV-001" not in str(row.details)


def test_unreadable_document_needs_reupload(client, owner, db, fake):
    _consent(client, owner)
    fake.result.readability = "UNREADABLE"
    fake.result.fields = []
    shipment, doc = _upload(client, owner)
    ai_processing.process_due_jobs(db)
    assert _doc(client, owner, doc["id"])["processing_status"] == "REQUIRES_REUPLOAD"
    readiness = client.get(f"/api/v1/shipments/{shipment['id']}/readiness", headers=auth(owner)).json()
    ci = next(r for r in readiness["requirements"] if r["document_type"] == "COMMERCIAL_INVOICE")
    assert ci["state"] == "needs_attention"


def test_retryable_errors_retry_then_fail(client, owner, db, fake):
    _consent(client, owner)
    fake.error = ProviderError("ai_unreachable", retryable=True)
    _, doc = _upload(client, owner)
    for attempt in range(1, get_settings().ai_max_attempts + 1):
        assert ai_processing.process_due_jobs(db) == 1
        job = db.scalar(select(DocumentProcessingJob))
        db.refresh(job)
        assert job.attempts == attempt
        if job.status == JobStatus.QUEUED:
            assert job.run_after > datetime.now(UTC)
            job.run_after = datetime.now(UTC)
            db.commit()
            assert _doc(client, owner, doc["id"])["processing_status"] == "QUEUED"
    assert job.status == JobStatus.FAILED and job.error_code == "ai_unreachable"
    assert _doc(client, owner, doc["id"])["processing_status"] == "FAILED"
    # The importer can try again.
    fake.error = None
    assert client.post(f"/api/v1/documents/{doc['id']}/process", headers=auth(owner)).status_code == 202
    ai_processing.process_due_jobs(db)
    assert _doc(client, owner, doc["id"])["processing_status"] == "PROCESSED"


def test_permanent_errors_fail_at_once(client, owner, db, fake):
    _consent(client, owner)
    fake.error = ProviderError("ai_declined", retryable=False)
    _, doc = _upload(client, owner)
    ai_processing.process_due_jobs(db)
    ex = client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=auth(owner)).json()
    assert (
        ex["job"]["status"] == "FAILED"
        and ex["job"]["error_code"] == "ai_declined"
        and ex["job"]["attempts"] == 1
    )
    assert ex["extraction"] is None


def test_withdrawing_consent_cancels_queued_work(client, owner, db, fake):
    _consent(client, owner)
    _, doc = _upload(client, owner)
    res = client.delete("/api/v1/ai/consent", headers=auth(owner))
    assert res.status_code == 200 and "1 queued document" in res.json()["message"]
    assert ai_processing.process_due_jobs(db) == 0
    assert fake.calls == []
    assert _doc(client, owner, doc["id"])["processing_status"] == "UPLOADED"
    assert client.get("/api/v1/ai/status", headers=auth(owner)).json()["consent"] is None
    assert client.delete("/api/v1/ai/consent", headers=auth(owner)).status_code == 409


def test_consent_withdrawn_while_running_is_rechecked(client, owner, db, fake):
    _consent(client, owner)
    _upload(client, owner)
    job = ai_processing.claim_next(db)
    client.delete("/api/v1/ai/consent", headers=auth(owner))
    ai_processing.run_job(db, job)
    assert fake.calls == []
    db.refresh(job)
    assert job.status == JobStatus.CANCELLED and job.error_code == "consent_withdrawn"


def test_new_version_replaces_queued_job(client, owner, db, fake):
    _consent(client, owner)
    _, doc = _upload(client, owner)
    res = client.post(
        f"/api/v1/documents/{doc['id']}/versions",
        headers=auth(owner),
        files={"file": ("invoice-v2.pdf", PDF + b"% v2\n", "application/pdf")},
    )
    assert res.status_code == 201
    assert ai_processing.process_due_jobs(db) == 1
    assert fake.calls[0]["data"] == PDF + b"% v2\n"
    statuses = sorted(j.status for j in db.scalars(select(DocumentProcessingJob)))
    assert statuses == [JobStatus.CANCELLED, JobStatus.SUCCEEDED]


def test_type_suggestion_when_ai_sees_a_different_document(client, owner, db, fake):
    _consent(client, owner)
    fake.result.detected_type = "PACKING_LIST"
    _, doc = _upload(client, owner)
    ai_processing.process_due_jobs(db)
    ex = client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=auth(owner)).json()
    assert ex["extraction"]["suggested_type"] == {"code": "PACKING_LIST", "name": "Detailed Packing List"}


def test_extraction_is_isolated_between_companies(client, owner, db, fake):
    _consent(client, owner)
    _, doc = _upload(client, owner)
    other = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    assert client.get(f"/api/v1/documents/{doc['id']}/extraction", headers=auth(other)).status_code == 404
    assert client.post(f"/api/v1/documents/{doc['id']}/process", headers=auth(other)).status_code == 404
    # Another company's consent does not cover this one.
    assert client.get("/api/v1/ai/status", headers=auth(other)).json()["consent"] is None


def test_already_queued_is_rejected(client, owner, fake):
    _consent(client, owner)
    _, doc = _upload(client, owner)
    res = client.post(f"/api/v1/documents/{doc['id']}/process", headers=auth(owner))
    assert res.status_code == 409 and res.json()["error"]["code"] == "already_queued"


def test_parse_payload_is_defensive():
    result = parse_payload(
        {
            "detected_type": "OTHER",
            "readability": "weird",
            "fields": [
                {"key": "document_number", "value": " A1 ", "page": 0, "quote": None},
                {"key": "document_number", "value": "duplicate", "page": 1, "quote": None},
                {"key": "not_a_field", "value": "x", "page": 1, "quote": None},
                {"key": "currency", "value": "", "page": 1, "quote": None},
            ],
            "notes": ["n"] * 20,
        },
        model="m",
        request_id=None,
    )
    assert result.detected_type is None and result.readability == "PARTLY_READABLE"
    assert [(f.key, f.value, f.page) for f in result.fields] == [("document_number", "A1", None)]
    assert len(result.notes) == 10
