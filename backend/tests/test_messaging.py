from sqlalchemy import update

from app.models import CompanyKind, MemberRole, ReviewAccessGrant
from tests.conftest import auth, register
from tests.test_reviews import _company, _member, _mismatched_shipment, _pay, _request, partner  # noqa: F401
from tests.test_verification import _shipment, fake, owner  # noqa: F401  (fixtures)


def _conv(client, token, **body):
    res = client.post("/api/v1/conversations", headers=auth(token), json=body)
    return res


def _send(client, token, cid, text):
    return client.post(f"/api/v1/conversations/{cid}/messages", headers=auth(token), json={"body": text})


def test_team_thread_unread_and_isolation(client, owner):  # noqa: F811
    s = _shipment(client, owner)
    res = _conv(client, owner, kind="TEAM", subject="Port charges", shipment_id=s["id"])
    assert res.status_code == 201, res.text
    conv = res.json()
    assert conv["counterpart"] == "Your team" and conv["shipment_reference"] == s["reference"]
    assert _send(client, owner, conv["id"], "  ").status_code == 422
    msg = _send(client, owner, conv["id"], "DEV SAMPLE: please check the THC").json()
    assert msg["mine"] is True

    other = register(client, email="other@example.com", company_name="Other Co")["access_token"]
    assert client.get(f"/api/v1/conversations/{conv['id']}", headers=auth(other)).status_code == 404
    assert _send(client, other, conv["id"], "hi").status_code == 404
    assert client.get("/api/v1/conversations", headers=auth(other)).json() == []
    assert _conv(client, other, kind="TEAM", subject="x", shipment_id=s["id"]).status_code == 404
    assert _conv(client, owner, kind="TEAM").status_code == 422
    # The sender's own message is not unread for them.
    assert client.get("/api/v1/conversations/unread-count", headers=auth(owner)).json() == {
        "conversations": 0
    }


def test_review_thread_follows_reviewer_access(client, db, owner, fake, partner):  # noqa: F811
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    review = _request(client, owner, s["id"]).json()
    reviewer = partner["reviewer"]
    conv = _conv(client, owner, kind="REVIEW", review_request_id=review["id"]).json()
    assert conv["subject"] == f"Review {review['reference']}" and conv["counterpart"] == "TEST C&F PARTNER"
    _send(client, owner, conv["id"], "DEV SAMPLE: the invoice quantity is the one to check")
    # Before payment the reviewer has no access: the thread does not exist for them.
    assert client.get("/api/v1/conversations", headers=auth(reviewer)).json() == []
    assert client.get(f"/api/v1/conversations/{conv['id']}", headers=auth(reviewer)).status_code == 404

    _pay(client, partner["admin"], review["id"])
    listed = client.get("/api/v1/conversations", headers=auth(reviewer)).json()
    assert [c["id"] for c in listed] == [conv["id"]] and listed[0]["unread"] == 1 and listed[0]["can_post"]
    assert listed[0]["shipment_id"] is None  # reviewers get no shipment handle
    # Opening again from the reviewer side returns the same thread.
    again = _conv(client, reviewer, kind="REVIEW", review_request_id=review["id"]).json()
    assert again["id"] == conv["id"]
    msgs = client.get(f"/api/v1/conversations/{conv['id']}/messages", headers=auth(reviewer)).json()
    assert msgs[0]["from_my_company"] is False and msgs[0]["sender_company"]
    assert (
        client.post(f"/api/v1/conversations/{conv['id']}/read", headers=auth(reviewer)).json()["unread"] == 0
    )

    # The importer is notified of the reply and the thread shows unread.
    assert _send(client, reviewer, conv["id"], "Noted. Checking now.").status_code == 201
    notes = client.get("/api/v1/notifications", headers=auth(owner)).json()["items"]
    assert notes[0]["kind"] == "message.received" and notes[0]["page"] == "Messages"
    assert "Noted" not in notes[0]["body"]  # notifications never carry the message text
    assert client.get("/api/v1/conversations/unread-count", headers=auth(owner)).json() == {
        "conversations": 1
    }
    client.post(f"/api/v1/conversations/{conv['id']}/read", headers=auth(owner))
    unread = client.get("/api/v1/notifications?unread_only=true", headers=auth(owner)).json()["items"]
    assert all(n["kind"] != "message.received" for n in unread)

    # A reviewer cannot start team threads, and loses posting when access ends.
    assert _conv(client, reviewer, kind="TEAM", subject="x").status_code == 403
    db.execute(update(ReviewAccessGrant).values(revoked_at=ReviewAccessGrant.granted_at))
    db.commit()
    assert client.get(f"/api/v1/conversations/{conv['id']}", headers=auth(reviewer)).status_code == 404


def test_other_partner_cannot_see_review_thread(client, db, owner, fake, partner):  # noqa: F811
    s, _, _ = _mismatched_shipment(client, db, owner, fake)
    review = _request(client, owner, s["id"]).json()
    _pay(client, partner["admin"], review["id"])
    conv = _conv(client, owner, kind="REVIEW", review_request_id=review["id"]).json()
    other_cnf = _company(db, CompanyKind.CNF, "OTHER C&F")
    stranger = _member(client, db, other_cnf, MemberRole.CNF_REVIEWER, "stranger@example.com")
    assert client.get(f"/api/v1/conversations/{conv['id']}", headers=auth(stranger)).status_code == 404
    assert _conv(client, stranger, kind="REVIEW", review_request_id=review["id"]).status_code == 404
    assert client.get("/api/v1/conversations", headers=auth(stranger)).json() == []
