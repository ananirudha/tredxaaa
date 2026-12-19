"""Messaging: who may open which conversation, duplicates, participant-only access, limits,
soft deletion, attachments (uploads and Document Center references) and unread counts."""

from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import reset_rate_limits
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    Conversation,
    Message,
    MessageAttachment,
    Notification,
    Role,
    TradeDocumentVersion,
    VerificationStatus,
)
from tests.conftest import auth_headers, make_user
from tests.trade_helpers import (
    PDF,
    Parties,
    accepted_assignment,
    confirm_exporter,
    create_request,
    setup_parties,
)


async def _open(client: httpx.AsyncClient, headers: dict[str, str], **body: Any) -> httpx.Response:
    return await client.post("/api/conversations", json=body, headers=headers)


async def _send(
    client: httpx.AsyncClient, headers: dict[str, str], cid: str, body: str = "Hello", **extra: Any
) -> httpx.Response:
    return await client.post(
        f"/api/conversations/{cid}/messages", json={"body": body, **extra}, headers=headers
    )


async def _request_conversation(
    client: httpx.AsyncClient, db: AsyncSession
) -> tuple[Parties, str, str]:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await confirm_exporter(client, p, rid)
    opened = await _open(client, p.importer_h, kind="IMPORT_REQUEST", import_request_id=rid)
    assert opened.status_code == 200, opened.text
    return p, rid, opened.json()["id"]


async def test_import_request_conversation_requires_a_confirmed_exporter(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    early = await _open(client, p.importer_h, kind="IMPORT_REQUEST", import_request_id=rid)
    assert early.status_code == 409 and early.json()["error"]["code"] == "EXPORTER_NOT_CONFIRMED"
    # A pending exporter isn't a party yet.
    await client.post(
        f"/api/import-requests/{rid}/exporter",
        json={"exporter_id": str(p.exporter.id)},
        headers=p.importer_h,
    )
    pending = await _open(client, p.exporter_h, kind="IMPORT_REQUEST", import_request_id=rid)
    assert pending.status_code == 409
    await client.post(f"/api/exporter/import-requests/{rid}/confirm", headers=p.exporter_h)

    first = await _open(client, p.importer_h, kind="IMPORT_REQUEST", import_request_id=rid)
    second = await _open(client, p.exporter_h, kind="IMPORT_REQUEST", import_request_id=rid)
    third = await _open(client, p.importer_h, kind="IMPORT_REQUEST", import_request_id=rid)
    assert first.status_code == second.status_code == third.status_code == 200
    assert first.json()["id"] == second.json()["id"] == third.json()["id"]
    assert await db.scalar(select(func.count()).select_from(Conversation)) == 1
    body = first.json()
    assert body["title"] == "Shenzhen Exports Co"
    assert body["counterpart"]["role"] == "Exporter"
    assert body["import_request"]["id"] == rid
    assert {x["company"] for x in body["participants"]} == {
        "Dhaka Imports Ltd",
        "Shenzhen Exports Co",
    }
    # An unrelated agent can't open it.
    assert (
        await _open(client, p.agent_h, kind="IMPORT_REQUEST", import_request_id=rid)
    ).status_code == 404


async def test_assignment_conversation_requires_an_accepted_assignment(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    from tests.trade_helpers import upload_required

    await upload_required(client, p.importer_h, rid)
    assigned = await client.post(
        f"/api/import-requests/{rid}/assignment",
        json={"agent_id": str(p.agent.id)},
        headers=p.importer_h,
    )
    aid = assigned.json()["id"]
    waiting = await _open(client, p.importer_h, kind="ASSIGNMENT", assignment_id=aid)
    assert waiting.status_code == 409 and waiting.json()["error"]["code"] == "ASSIGNMENT_NOT_ACTIVE"
    await client.post(f"/api/assignments/{aid}/accept", headers=p.agent_h)
    a = await _open(client, p.agent_h, kind="ASSIGNMENT", assignment_id=aid)
    b = await _open(client, p.importer_h, kind="ASSIGNMENT", assignment_id=aid)
    assert a.status_code == 200 and a.json()["id"] == b.json()["id"]
    assert a.json()["counterpart"]["company"] == "Dhaka Imports Ltd"
    assert (
        await _open(client, p.exporter_h, kind="ASSIGNMENT", assignment_id=aid)
    ).status_code == 404


async def test_direct_conversations_need_two_verified_businesses(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    one = await _open(client, p.importer_h, kind="DIRECT", user_id=str(p.exporter.id))
    two = await _open(client, p.exporter_h, kind="DIRECT", user_id=str(p.importer.id))
    assert one.status_code == 200 and one.json()["id"] == two.json()["id"]
    assert one.json()["can_reference_documents"] is False
    me = await _open(client, p.importer_h, kind="DIRECT", user_id=str(p.importer.id))
    assert me.status_code == 422
    unverified = await make_user(
        db,
        "pending@example.com",
        role=Role.EXPORTER,
        status=VerificationStatus.PENDING_VERIFICATION,
    )
    assert (
        await _open(client, p.importer_h, kind="DIRECT", user_id=str(unverified.id))
    ).status_code == 404
    assert (
        await _open(client, p.importer_h, kind="DIRECT", user_id=str(p.admin.id))
    ).status_code == 404
    # Unverified callers and administrators have no messaging at all.
    pending_h = await auth_headers(client, unverified.email)
    assert (await client.get("/api/conversations", headers=pending_h)).status_code == 403
    assert (await client.get("/api/conversations", headers=p.admin_h)).status_code == 403
    missing_target = await _open(client, p.importer_h, kind="DIRECT")
    assert missing_target.status_code == 422


async def test_only_participants_can_read(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, _, cid = await _request_conversation(client, db)
    assert (await _send(client, p.importer_h, cid, "Hi there")).status_code == 201
    outsider = await make_user(db, "o@example.com", role=Role.IMPORTER, company_name="Outsider")
    oh = await auth_headers(client, outsider.email)
    for path in ("", "/messages", "/documents"):
        assert (await client.get(f"/api/conversations/{cid}{path}", headers=oh)).status_code == 404
    assert (await _send(client, oh, cid)).status_code == 404
    assert (await client.post(f"/api/conversations/{cid}/read", headers=oh)).status_code == 404
    assert (await client.get(f"/api/conversations/{cid}", headers=p.agent_h)).status_code == 404
    assert (await client.get(f"/api/conversations/{cid}", headers=p.admin_h)).status_code == 403
    assert (await client.get("/api/conversations", headers=oh)).json() == []


async def test_messages_limits_and_plain_text(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, _, cid = await _request_conversation(client, db)
    html = "<script>alert(1)</script> & <b>bold</b>"
    sent = await _send(client, p.importer_h, cid, html)
    assert sent.status_code == 201 and sent.json()["body"] == html  # stored as plain text
    assert (await _send(client, p.importer_h, cid, "x" * 5001)).status_code == 422
    assert (await _send(client, p.importer_h, cid, "x" * 5000)).status_code == 201
    assert (await _send(client, p.importer_h, cid, "   ")).status_code == 422
    terms = await _send(client, p.importer_h, cid, "USD 10/kg", kind="TERMS_PROPOSED")
    assert terms.status_code == 422
    system = await _send(client, p.importer_h, cid, "hi", kind="SYSTEM")
    assert system.status_code == 422


async def test_send_rate_limit(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, _, cid = await _request_conversation(client, db)
    codes = [(await _send(client, p.exporter_h, cid, f"m{i}")).status_code for i in range(31)]
    assert codes[:30] == [201] * 30 and codes[30] == 429


async def test_pagination_unread_and_read(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, _, cid = await _request_conversation(client, db)
    for i in range(35):
        if i == 30:
            reset_rate_limits()  # the 30-per-minute limit has its own test
        assert (await _send(client, p.exporter_h, cid, f"m{i}")).status_code == 201
    listed = (await client.get("/api/conversations", headers=p.importer_h)).json()
    assert listed[0]["unread_count"] == 35
    assert listed[0]["last_message"]["preview"] == "m34"
    assert (await client.get("/api/conversations", headers=p.exporter_h)).json()[0][
        "unread_count"
    ] == 0
    page = (await client.get(f"/api/conversations/{cid}/messages", headers=p.importer_h)).json()
    assert [m["body"] for m in page["items"]] == [f"m{i}" for i in range(5, 35)]
    assert page["has_more"] is True
    older = (
        await client.get(
            f"/api/conversations/{cid}/messages",
            params={"before": page["next_before"]},
            headers=p.importer_h,
        )
    ).json()
    assert [m["body"] for m in older["items"]] == [f"m{i}" for i in range(5)]
    assert older["has_more"] is False
    read = await client.post(f"/api/conversations/{cid}/read", headers=p.importer_h)
    assert read.status_code == 200 and read.json()["unread_count"] == 0
    assert (await client.get("/api/conversations", headers=p.importer_h)).json()[0][
        "unread_count"
    ] == 0
    # The sender can see the message was read.
    me = next(x for x in page["participants"] if x["is_me"])
    assert me["company"] == "Dhaka Imports Ltd"
    after = (await client.get(f"/api/conversations/{cid}/messages", headers=p.exporter_h)).json()
    importer = next(x for x in after["participants"] if not x["is_me"])
    assert importer["last_read_at"] >= after["items"][-1]["created_at"]
    # One notification per unread stretch, not one per message.
    notes = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.kind == "new_message", Notification.recipient_id == p.importer.id)
    )
    assert notes == 1
    assert (await _send(client, p.exporter_h, cid, "after read")).status_code == 201
    notes = await db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.kind == "new_message", Notification.recipient_id == p.importer.id)
    )
    assert notes == 2


async def test_soft_delete_rules(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, _, cid = await _request_conversation(client, db)
    mine = (await _send(client, p.importer_h, cid, "oops")).json()
    theirs = (await _send(client, p.exporter_h, cid, "keep")).json()
    assert mine["can_delete_until"] is not None
    other = await client.delete(
        f"/api/conversations/{cid}/messages/{theirs['id']}", headers=p.importer_h
    )
    assert other.status_code == 403
    gone = await client.delete(
        f"/api/conversations/{cid}/messages/{mine['id']}", headers=p.importer_h
    )
    assert gone.status_code == 200 and gone.json()["deleted"] is True and gone.json()["body"] == ""
    assert (await db.get(Message, mine["id"])) is not None  # kept, only marked deleted
    old = (await _send(client, p.importer_h, cid, "too late")).json()
    await db.execute(
        update(Message)
        .where(Message.id == old["id"])
        .values(created_at=now_utc() - timedelta(minutes=16))
    )
    await db.commit()
    late = await client.delete(
        f"/api/conversations/{cid}/messages/{old['id']}", headers=p.importer_h
    )
    assert late.status_code == 409 and late.json()["error"]["code"] == "DELETE_WINDOW_PASSED"
    page = (await client.get(f"/api/conversations/{cid}/messages", headers=p.exporter_h)).json()
    bodies = [(m["body"], m["deleted"]) for m in page["items"]]
    assert ("", True) in bodies and ("too late", False) in bodies


async def test_uploaded_attachments(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, _, cid = await _request_conversation(client, db)
    up = await client.post(
        f"/api/conversations/{cid}/attachments",
        data={"body": "Corrected invoice"},
        files={"file": ("invoice v3.pdf", PDF, "application/pdf")},
        headers=p.exporter_h,
    )
    assert up.status_code == 201, up.text
    message = up.json()
    assert message["kind"] == "FILE" and message["attachments"][0]["filename"] == "invoice v3.pdf"
    attachment_id = message["attachments"][0]["id"]
    file = await client.get(
        f"/api/conversations/{cid}/attachments/{attachment_id}/file", headers=p.importer_h
    )
    assert file.status_code == 200 and file.content == PDF
    stored = await db.get(MessageAttachment, attachment_id)
    assert stored is not None and stored.storage_key and stored.sha256
    # Same checks as trade documents, 10 MB limit.
    fake = await client.post(
        f"/api/conversations/{cid}/attachments",
        files={"file": ("x.pdf", b"not really a pdf", "application/pdf")},
        headers=p.exporter_h,
    )
    assert fake.status_code == 415
    big = await client.post(
        f"/api/conversations/{cid}/attachments",
        files={"file": ("big.pdf", PDF + b"0" * (10 * 1024 * 1024), "application/pdf")},
        headers=p.exporter_h,
    )
    assert big.status_code == 413
    outsider = await make_user(db, "o2@example.com", role=Role.EXPORTER, company_name="O2")
    refused = await client.get(
        f"/api/conversations/{cid}/attachments/{attachment_id}/file",
        headers=await auth_headers(client, outsider.email),
    )
    assert refused.status_code == 404


async def test_document_references_are_not_copied_and_rechecked(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await confirm_exporter(client, p, rid)
    aid = await accepted_assignment(client, p, rid)
    cid = (await _open(client, p.importer_h, kind="IMPORT_REQUEST", import_request_id=rid)).json()[
        "id"
    ]
    docs = (await client.get(f"/api/conversations/{cid}/documents", headers=p.importer_h)).json()
    assert {d["label"] for d in docs} == {"Commercial Invoice", "Packing List"}
    # The exporter can't read the Document Center, so has nothing to share.
    assert (
        await client.get(f"/api/conversations/{cid}/documents", headers=p.exporter_h)
    ).json() == []
    versions_before = await db.scalar(select(func.count()).select_from(TradeDocumentVersion))
    invoice = next(d for d in docs if d["label"] == "Commercial Invoice")
    shared = await _send(
        client, p.importer_h, cid, "Please check", document_version_ids=[invoice["version_id"]]
    )
    assert shared.status_code == 201, shared.text
    attachment = shared.json()["attachments"][0]
    assert attachment["kind"] == "DOCUMENT" and attachment["document_label"] == "Commercial Invoice"
    stored = await db.get(MessageAttachment, attachment["id"])
    assert stored is not None and stored.storage_key is None and stored.version_id is not None
    assert (
        await db.scalar(select(func.count()).select_from(TradeDocumentVersion)) == versions_before
    )
    path = f"/api/conversations/{cid}/attachments/{attachment['id']}/file"
    assert (await client.get(path, headers=p.exporter_h)).status_code == 200
    # Once the importer removes the document, the shared reference stops working.
    removed = await client.delete(f"/api/documents/{invoice['document_id']}", headers=p.importer_h)
    assert removed.status_code in (200, 204), removed.text
    assert (await client.get(path, headers=p.exporter_h)).status_code == 404
    listed = (await client.get(f"/api/conversations/{cid}/messages", headers=p.exporter_h)).json()
    assert listed["items"][-1]["attachments"][0]["available"] is False
    # Documents of another request, and references in a DIRECT conversation, are refused.
    other = (await create_request(client, p.importer_h))["id"]
    up = await client.post(
        f"/api/import-requests/{other}/documents",
        data={"document_type": "Packing List"},
        files={"file": ("pl.pdf", PDF, "application/pdf")},
        headers=p.importer_h,
    )
    foreign = up.json()["documents"][0]["current_version_id"]
    wrong = await _send(client, p.importer_h, cid, "x", document_version_ids=[foreign])
    assert wrong.status_code == 422
    direct = (await _open(client, p.importer_h, kind="DIRECT", user_id=str(p.exporter.id))).json()
    refused = await _send(client, p.importer_h, direct["id"], "x", document_version_ids=[foreign])
    assert refused.status_code == 422
    # Exporters can't share documents they can't read.
    packing = next(d for d in docs if d["label"] == "Packing List")
    exporter_ref = await _send(
        client, p.exporter_h, cid, "x", document_version_ids=[packing["version_id"]]
    )
    assert exporter_ref.status_code == 422
    del aid


async def test_suspended_counterpart_stops_new_messages(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    cid = (await _open(client, p.importer_h, kind="DIRECT", user_id=str(p.exporter.id))).json()[
        "id"
    ]
    assert (await _send(client, p.exporter_h, cid, "Started")).status_code == 201
    p.exporter.account_status = AccountStatus.SUSPENDED
    await db.commit()
    closed = await _send(client, p.importer_h, cid, "Still here?")
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "CONVERSATION_CLOSED"
    history = await client.get(f"/api/conversations/{cid}/messages", headers=p.importer_h)
    assert history.status_code == 200 and history.json()["items"][0]["body"] == "Started"
    summary = await client.get(f"/api/conversations/{cid}", headers=p.importer_h)
    assert summary.json()["can_send"] is False
