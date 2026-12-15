from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import Company, CompanyKind, MemberRole, ReviewAccessGrant
from app.services import auth as auth_service
from app.services import mailer
from app.services import reviews as review_service
from tests.conftest import APP_HEADERS, auth, register
from tests.test_verification import _shipment, _upload, fake, owner  # noqa: F401  (fixtures)

MISMATCH = {
    "COMMERCIAL_INVOICE": {"total_quantity": "98,500 kg"},
    "PACKING_LIST": {"total_quantity": "100,000 kg"},
}


def _member(client, db, company, role, email):
    _, token = auth_service.create_invitation(
        db, company=company, email=email, role=role, invited_by=None, meta=None
    )
    db.commit()
    res = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token, "first_name": "Test", "last_name": "Member", "password": "member-pass-1"},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _company(db, kind, name):
    company = Company(kind=kind, name=name, country="BD")
    db.add(company)
    db.commit()
    return company


@pytest.fixture
def partner(client, db):
    """A configured review partner with one reviewer, and a platform admin. Test values only."""
    cnf = _company(db, CompanyKind.CNF, "TEST C&F PARTNER")
    reviewer = _member(client, db, cnf, MemberRole.CNF_REVIEWER, "reviewer@example.com")
    platform = _company(db, CompanyKind.PLATFORM, "TEST PLATFORM")
    admin = _member(client, db, platform, MemberRole.PLATFORM_ADMIN, "admin@example.com")
    review_service.configure(
        db,
        partner_company_id=cnf.id,
        price_per_document_minor=11_100,
        price_full_set_minor=55_500,
        payment_instructions="TEST: pay to the account shown on your invoice.",
        access_days=7,
    )
    return {"company": cnf, "reviewer": reviewer, "admin": admin}


def _mismatched_shipment(client, db, token, fake):  # noqa: F811
    fake.fields = MISMATCH
    s = _shipment(client, token)
    ci = _upload(client, db, token, s["id"], "COMMERCIAL_INVOICE")
    pl = _upload(client, db, token, s["id"], "PACKING_LIST")
    return s, ci, pl


def _request(client, token, shipment_id, **body):
    payload = {"scope": "FULL_SET", "share_consent": True, **body}
    return client.post(f"/api/v1/shipments/{shipment_id}/reviews", headers=auth(token), json=payload)


def _pay(client, admin, review_id):
    res = client.post(
        f"/api/v1/admin/reviews/{review_id}/confirm-payment",
        headers=auth(admin),
        json={"payment_reference": "TEST-RECEIPT-1"},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_review_is_unavailable_until_configured(client, db, owner, fake):  # noqa: F811
    offer = client.get("/api/v1/reviews/offer", headers=auth(owner)).json()
    assert offer["available"] is False and offer["reason"] == "Human review is not set up yet."
    assert offer["per_document"] is None and offer["full_set"] is None
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    res = _request(client, owner, s["id"])
    assert res.status_code == 409 and res.json()["error"]["code"] == "review_unavailable"


def test_partner_without_reviewers_is_not_offered(client, db, owner):  # noqa: F811
    cnf = _company(db, CompanyKind.CNF, "TEST EMPTY PARTNER")
    review_service.configure(db, partner_company_id=cnf.id, price_full_set_minor=100)
    offer = client.get("/api/v1/reviews/offer", headers=auth(owner)).json()
    assert offer["available"] is False and "no active reviewers" in offer["reason"]


def test_full_review_flow_clears_mismatch_only_through_the_reviewer(client, db, owner, fake, partner):  # noqa: F811
    s, ci, pl = _mismatched_shipment(client, db, owner, fake)
    offer = client.get("/api/v1/reviews/offer", headers=auth(owner)).json()
    assert offer["available"] and offer["partner_name"] == "TEST C&F PARTNER"
    assert offer["per_document"] == {"amount_minor": 11_100, "currency": "BDT"}

    assert _request(client, owner, s["id"], share_consent=False).status_code == 422
    res = _request(client, owner, s["id"], scope="DOCUMENTS", document_ids=[ci["id"], pl["id"]], note="Qty?")
    assert res.status_code == 201, res.text
    review = res.json()
    assert review["status"] == "PAYMENT_PENDING" and review["reference"].startswith("REV-")
    assert review["price"] == {"amount_minor": 22_200, "currency": "BDT"}
    assert review["payment_instructions"].startswith("TEST:")
    assert {d["document_id"] for d in review["documents"]} == {ci["id"], pl["id"]}
    assert _request(client, owner, s["id"]).json()["error"]["code"] == "review_already_open"

    # Nobody at the partner sees anything before payment.
    reviewer = partner["reviewer"]
    assert client.get("/api/v1/review-queue", headers=auth(reviewer)).json() == []
    assert client.get(f"/api/v1/review-queue/{review['id']}", headers=auth(reviewer)).status_code == 404

    mailer.outbox.clear()
    paid = _pay(client, partner["admin"], review["id"])
    assert paid["status"] == "SUBMITTED" and paid["payment_instructions"] is None
    assert [m["To"] for m in mailer.outbox] == ["reviewer@example.com"]
    assert "98,500" not in mailer.outbox[0].get_content()  # no document content in email

    queue = client.get("/api/v1/review-queue", headers=auth(reviewer)).json()
    assert [(q["reference"], q["document_count"], q["open_findings"]) for q in queue] == [
        (review["reference"], 2, 1)
    ]
    task = client.get(f"/api/v1/review-queue/{review['id']}", headers=auth(reviewer)).json()
    assert task["importer_note"] == "Qty?"
    assert {f["value"] for d in task["documents"] for f in d["fields"]} == {"98,500 kg", "100,000 kg"}
    mismatch = next(f for f in task["findings"] if f["severity"] == "MISMATCH")

    # Reviewer can download pinned versions only.
    version_id = task["documents"][0]["document_version_id"]
    link = client.post(
        f"/api/v1/review-queue/{review['id']}/documents/{version_id}/download", headers=auth(reviewer)
    )
    assert link.status_code == 200 and link.json()["url"].startswith("/api/v1/files/")
    stray = client.post(
        f"/api/v1/review-queue/{review['id']}/documents/{review['id']}/download", headers=auth(reviewer)
    )
    assert stray.status_code == 404

    # Importers have no reviewer access; reviewers have no importer access.
    assert client.get("/api/v1/review-queue", headers=auth(owner)).status_code == 403
    assert client.get(f"/api/v1/shipments/{s['id']}", headers=auth(reviewer)).status_code == 403
    assert client.get(f"/api/v1/documents/{ci['id']}", headers=auth(reviewer)).status_code == 403

    started = client.post(f"/api/v1/review-queue/{review['id']}/start", headers=auth(reviewer)).json()
    assert started["status"] == "IN_REVIEW" and started["assigned_to_me"]

    body = {
        "outcome": "NO_ISSUES",
        "summary": "Packing list includes packaging weight; invoice is net.",
        "items": [{"kind": "FINDING", "finding_id": mismatch["id"], "decision": "ACCEPTABLE"}],
    }
    res = client.post(f"/api/v1/review-queue/{review['id']}/complete", headers=auth(reviewer), json=body)
    assert res.status_code == 422 and res.json()["error"]["code"] == "comment_required"
    body["items"][0]["comment"] = "Net vs gross weight; both correct."
    body["items"].append({"kind": "DOCUMENT", "document_id": ci["id"], "decision": "OK"})
    res = client.post(f"/api/v1/review-queue/{review['id']}/complete", headers=auth(reviewer), json=body)
    assert res.status_code == 200, res.text
    done = res.json()
    assert done["status"] == "COMPLETED" and done["documents"] == [] and done["findings"] == []

    # Access ends with the review.
    again = client.post(
        f"/api/v1/review-queue/{review['id']}/documents/{version_id}/download", headers=auth(reviewer)
    )
    assert again.status_code == 409

    # The importer sees the verdict, and the mismatch is now accepted in the review.
    mine = client.get(f"/api/v1/reviews/{review['id']}", headers=auth(owner)).json()
    assert mine["outcome"] == "NO_ISSUES" and len(mine["items"]) == 2
    v = client.get(f"/api/v1/shipments/{s['id']}/verification", headers=auth(owner)).json()
    qty = next(f for f in v["findings"] if f["check_code"] == "ci_pl_quantity")
    assert qty["acknowledged"] and qty["accepted_in_review"] == review["reference"]
    assert "Net vs gross" in qty["accepted_note"]
    for doc in (ci, pl):
        status = client.get(f"/api/v1/documents/{doc['id']}", headers=auth(owner)).json()[
            "verification_status"
        ]
        assert status == "VERIFIED"
    feed = [e["event_type"] for e in client.get("/api/v1/activity", headers=auth(owner)).json()["items"]]
    for event in ("review.requested", "review.submitted", "review.started", "review.completed"):
        assert event in feed


def test_problem_needs_issues_found(client, db, owner, fake, partner):  # noqa: F811
    s, ci, _ = _mismatched_shipment(client, db, owner, fake)
    review = _request(client, owner, s["id"]).json()
    _pay(client, partner["admin"], review["id"])
    body = {
        "outcome": "NO_ISSUES",
        "summary": "x",
        "items": [{"kind": "DOCUMENT", "document_id": ci["id"], "decision": "PROBLEM", "comment": "wrong"}],
    }
    url = f"/api/v1/review-queue/{review['id']}/complete"
    res = client.post(url, headers=auth(partner["reviewer"]), json=body)
    assert res.status_code == 422 and res.json()["error"]["code"] == "outcome_conflict"
    body["outcome"] = "ISSUES_FOUND"
    assert client.post(url, headers=auth(partner["reviewer"]), json=body).status_code == 200
    v = client.get(f"/api/v1/shipments/{s['id']}/verification", headers=auth(owner)).json()
    assert any(f["severity"] == "MISMATCH" and not f["acknowledged"] for f in v["findings"])


def test_cancel_only_before_payment(client, db, owner, fake, partner):  # noqa: F811
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    first = _request(client, owner, s["id"]).json()
    items = client.get("/api/v1/dashboard/summary", headers=auth(owner)).json()["attention"]
    pay = next(i for i in items if i["kind"] == "review_payment")
    assert pay["detail"].endswith("৳555")
    res = client.post(f"/api/v1/reviews/{first['id']}/cancel", headers=auth(owner), json={})
    assert res.status_code == 200 and res.json()["status"] == "CANCELLED"
    second = _request(client, owner, s["id"]).json()
    _pay(client, partner["admin"], second["id"])
    res = client.post(f"/api/v1/reviews/{second['id']}/cancel", headers=auth(owner), json={})
    assert res.status_code == 409


def test_reviews_are_isolated(client, db, owner, fake, partner):  # noqa: F811
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    review = _request(client, owner, s["id"]).json()
    _pay(client, partner["admin"], review["id"])

    other_importer = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    assert client.get(f"/api/v1/reviews/{review['id']}", headers=auth(other_importer)).status_code == 404
    assert client.get("/api/v1/reviews", headers=auth(other_importer)).json() == []

    other_cnf = _company(db, CompanyKind.CNF, "TEST OTHER C&F")
    outsider = _member(client, db, other_cnf, MemberRole.CNF_REVIEWER, "outsider@example.com")
    assert client.get("/api/v1/review-queue", headers=auth(outsider)).json() == []
    assert client.get(f"/api/v1/review-queue/{review['id']}", headers=auth(outsider)).status_code == 404

    # Only platform admins record payments.
    res = client.post(
        f"/api/v1/admin/reviews/{review['id']}/confirm-payment",
        headers=auth(owner),
        json={"payment_reference": "x"},
    )
    assert res.status_code == 403


def test_expired_grant_hides_the_request(client, db, owner, fake, partner):  # noqa: F811
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    review = _request(client, owner, s["id"]).json()
    _pay(client, partner["admin"], review["id"])
    grant = db.scalar(select(ReviewAccessGrant))
    grant.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.commit()
    assert client.get("/api/v1/review-queue", headers=auth(partner["reviewer"])).json() == []
    res = client.get(f"/api/v1/review-queue/{review['id']}", headers=auth(partner["reviewer"]))
    assert res.status_code == 404


def test_importer_still_cannot_accept_a_mismatch(client, db, owner, fake):  # noqa: F811
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    v = client.get(f"/api/v1/shipments/{s['id']}/verification", headers=auth(owner)).json()
    qty = next(f for f in v["findings"] if f["severity"] == "MISMATCH")
    res = client.post(
        f"/api/v1/verification-findings/{qty['id']}/acknowledge", headers=auth(owner), json={"note": "fine"}
    )
    assert res.status_code == 409


def test_review_endpoints_need_sign_in(client):
    assert client.get("/api/v1/review-queue", headers=APP_HEADERS).status_code == 401
