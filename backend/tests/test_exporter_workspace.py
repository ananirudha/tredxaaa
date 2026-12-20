"""Exporter workspace: products and discovery, trade requests (with the negotiation that
moves to the order), the exporter Document Center with AI Check, two-way sharing, overview
statistics and activity, and business-document renewals / re-verification."""

from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ApplicationStatus,
    BusinessApplication,
    Conversation,
    DocumentDownloadLog,
    ImportRequestExporter,
    Message,
    Notification,
    Role,
    TradeActivity,
    TradeDocument,
)
from app.services import renewal_service
from tests.conftest import auth_headers, make_application, make_user
from tests.trade_helpers import (
    INVOICE_LINES,
    PDF,
    Parties,
    create_request,
    make_pdf,
    setup_parties,
    upload,
)

PRODUCT = {
    "name": "Combed cotton yarn",
    "category": "Textiles, yarn & fabric",
    "description": "30s Ne combed cotton yarn for knitting.",
    "specifications": [{"name": "Count", "value": "30s Ne"}],
    "hs_code": "5205.11",
    "unit": "MT",
    "available_quantity": "500",
    "unit_price": "2450.00",
    "currency": "USD",
    "min_order_quantity": "5",
    "origin_country": "China",
}


async def _product(client: httpx.AsyncClient, p: Parties, **overrides: Any) -> dict[str, Any]:
    response = await client.post(
        "/api/exporter/products", json={**PRODUCT, **overrides}, headers=p.exporter_h
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _trade_request(
    client: httpx.AsyncClient, p: Parties, product_id: str, quantity: str = "20"
) -> httpx.Response:
    return await client.post(
        "/api/exporter/trade-requests",
        json={
            "importer_id": str(p.importer.id),
            "items": [{"product_id": product_id, "quantity": quantity, "unit_price": "2400"}],
            "currency": "USD",
            "message": "Shipment within 30 days of LC.",
        },
        headers=p.exporter_h,
    )


async def _order(client: httpx.AsyncClient, p: Parties) -> tuple[str, str]:
    """A product, an accepted trade request: (trade request id, order id)."""
    product = await _product(client, p)
    sent = await _trade_request(client, p, product["id"])
    assert sent.status_code == 201, sent.text
    tid = sent.json()["id"]
    accepted = await client.post(
        f"/api/importer/trade-requests/{tid}/accept",
        json={"port_of_entry": "Chattogram"},
        headers=p.importer_h,
    )
    assert accepted.status_code == 200, accepted.text
    return tid, accepted.json()["order"]["id"]


async def _exporter_upload(
    client: httpx.AsyncClient,
    p: Parties,
    order_id: str,
    document_type: str,
    content: bytes = PDF,
    filename: str = "pi.pdf",
) -> httpx.Response:
    return await client.post(
        "/api/exporter/documents/upload",
        data={"import_request_id": order_id, "document_type": document_type},
        files={"file": (filename, content, "application/pdf")},
        headers=p.exporter_h,
    )


# ---- products ---------------------------------------------------------------------------------


async def test_product_lifecycle_and_discovery(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    product = await _product(client, p)
    assert product["category"] == "TEXTILES" and product["hs_code"] == "520511"
    assert product["status"] == "ACTIVE" and product["reference"].startswith("PRD-")

    # Importers discover active products of verified exporters.
    found = await client.get("/api/products?q=cotton", headers=p.importer_h)
    assert found.json()["total"] == 1
    assert found.json()["items"][0]["exporter"]["company"] == "Shenzhen Exports Co"
    assert "email" not in found.text

    updated = await client.put(
        f"/api/exporter/products/{product['id']}",
        json={**PRODUCT, "unit_price": "2300", "available_quantity": "450"},
        headers=p.exporter_h,
    )
    assert updated.json()["unit_price"] == "2300" and updated.json()["available_quantity"] == "450"

    off = await client.patch(
        f"/api/exporter/products/{product['id']}/status",
        json={"status": "INACTIVE"},
        headers=p.exporter_h,
    )
    assert off.json()["status"] == "INACTIVE"
    assert (await client.get("/api/products", headers=p.importer_h)).json()["total"] == 0

    # Only exporters manage products; another exporter can't see this one.
    assert (
        await client.post("/api/exporter/products", json=PRODUCT, headers=p.importer_h)
    ).status_code == 403
    await make_user(db, "other-exporter@example.com", role=Role.EXPORTER)
    other = await auth_headers(client, "other-exporter@example.com")
    assert (
        await client.get(f"/api/exporter/products/{product['id']}", headers=other)
    ).status_code == 404

    bad = await client.post(
        "/api/exporter/products", json={**PRODUCT, "category": "Spaceships"}, headers=p.exporter_h
    )
    assert bad.status_code == 422 and "category" in bad.json()["error"]["fields"]

    deleted = await client.delete(f"/api/exporter/products/{product['id']}", headers=p.exporter_h)
    assert deleted.json() == {"deleted": True, "archived": False}


async def test_product_with_trade_history_is_archived_not_deleted(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    product = await _product(client, p)
    assert (await _trade_request(client, p, product["id"])).status_code == 201
    deleted = await client.delete(f"/api/exporter/products/{product['id']}", headers=p.exporter_h)
    assert deleted.json() == {"deleted": True, "archived": True}
    listing = await client.get("/api/exporter/products", headers=p.exporter_h)
    assert listing.json() == []
    # The trade request still shows the product it proposed.
    requests = await client.get("/api/exporter/trade-requests", headers=p.exporter_h)
    assert requests.json()[0]["items"][0]["product_name"] == "Combed cotton yarn"


# ---- trade requests -------------------------------------------------------------------------


async def test_trade_request_negotiation_acceptance_and_order(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    product = await _product(client, p)
    sent = await _trade_request(client, p, product["id"])
    assert sent.status_code == 201, sent.text
    trade = sent.json()
    assert trade["status"] == "PENDING" and trade["total_value"] == "48000.00"

    note = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.importer.id,
            Notification.kind == "trade_request_received",
        )
    )
    assert note is not None and note.title == "New Trade Request Received"
    assert note.body == "Shenzhen Exports Co has sent you a trade request for Combed cotton yarn."
    assert note.link == {"page": "TradeRequests", "id": trade["id"]}

    # A second proposal of the same product while the first is pending is refused.
    assert (await _trade_request(client, p, product["id"])).status_code == 409
    # Below the minimum order quantity.
    small = await _trade_request(client, p, product["id"], quantity="1")
    assert small.status_code in (409, 422)

    # Negotiation before confirmation: a TRADE_REQUEST conversation, no order yet.
    opened = await client.post(
        "/api/conversations",
        json={"kind": "TRADE_REQUEST", "trade_request_id": trade["id"]},
        headers=p.importer_h,
    )
    assert opened.status_code == 200, opened.text
    cid = opened.json()["id"]
    assert opened.json()["trade_request"]["reference"] == trade["reference"]
    for body in ("Can you do USD 2,350?", "Yes, for 25 MT."):
        sender = p.importer_h if body.startswith("Can") else p.exporter_h
        sent_message = await client.post(
            f"/api/conversations/{cid}/messages", json={"body": body}, headers=sender
        )
        assert sent_message.status_code == 201, sent_message.text
    assert await db.scalar(select(func.count()).select_from(ImportRequestExporter)) == 0

    # Someone else's importer can't see or decide it.
    await make_user(db, "importer2@example.com", role=Role.IMPORTER)
    stranger = await auth_headers(client, "importer2@example.com")
    assert (
        await client.get(f"/api/importer/trade-requests/{trade['id']}", headers=stranger)
    ).status_code == 404
    assert (
        await client.post(
            f"/api/importer/trade-requests/{trade['id']}/accept",
            json={"port_of_entry": "Chattogram"},
            headers=stranger,
        )
    ).status_code == 404

    incoming = await client.get("/api/importer/trade-requests", headers=p.importer_h)
    assert [t["can_decide"] for t in incoming.json()] == [True]

    accepted = await client.post(
        f"/api/importer/trade-requests/{trade['id']}/accept",
        json={"port_of_entry": "Chattogram"},
        headers=p.importer_h,
    )
    assert accepted.status_code == 200, accepted.text
    order = accepted.json()["order"]
    assert accepted.json()["status"] == "ACCEPTED" and order["reference"].startswith("IR-")

    # No second decision.
    again = await client.post(
        f"/api/importer/trade-requests/{trade['id']}/reject", json={}, headers=p.importer_h
    )
    assert again.status_code == 409

    # The order is an import request with the exporter already confirmed.
    link = await db.scalar(select(ImportRequestExporter))
    assert link is not None and link.status.value == "CONFIRMED"
    assert link.exporter_id == p.exporter.id

    # Same conversation, history preserved, now attached to the order.
    conversation = await db.scalar(select(Conversation).where(Conversation.id == cid))
    assert conversation is not None
    await db.refresh(conversation)
    assert conversation.kind.value == "IMPORT_REQUEST"
    assert str(conversation.import_request_id) == order["id"]
    assert await db.scalar(select(func.count()).select_from(Conversation)) == 1
    bodies = list(
        await db.scalars(
            select(Message.body).where(Message.conversation_id == cid).order_by(Message.created_at)
        )
    )
    assert bodies[:2] == ["Can you do USD 2,350?", "Yes, for 25 MT."] and len(bodies) == 3
    # Opening by order or by trade request returns that same conversation.
    by_order = await client.post(
        "/api/conversations",
        json={"kind": "IMPORT_REQUEST", "import_request_id": order["id"]},
        headers=p.exporter_h,
    )
    by_trade = await client.post(
        "/api/conversations",
        json={"kind": "TRADE_REQUEST", "trade_request_id": trade["id"]},
        headers=p.exporter_h,
    )
    assert by_order.json()["id"] == cid == by_trade.json()["id"]

    kinds = set(
        await db.scalars(
            select(Notification.kind).where(Notification.recipient_id == p.exporter.id)
        )
    )
    assert {"trade_request_answered", "order_confirmed"} <= kinds

    # Shipment tracking works on the confirmed order.
    shipment = await client.get(
        f"/api/import-requests/{order['id']}/shipment", headers=p.exporter_h
    )
    assert shipment.status_code == 200, shipment.text


async def test_reject_and_cancel(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p = await setup_parties(client, db)
    product = await _product(client, p)
    first = (await _trade_request(client, p, product["id"])).json()
    rejected = await client.post(
        f"/api/importer/trade-requests/{first['id']}/reject",
        json={"reason": "Price too high"},
        headers=p.importer_h,
    )
    assert rejected.json()["status"] == "REJECTED"
    assert rejected.json()["rejection_reason"] == "Price too high"
    second = (await _trade_request(client, p, product["id"])).json()
    cancelled = await client.patch(
        f"/api/exporter/trade-requests/{second['id']}/cancel", headers=p.exporter_h
    )
    assert cancelled.json()["status"] == "CANCELLED"
    statuses = [
        t["status"]
        for t in (await client.get("/api/exporter/trade-requests", headers=p.exporter_h)).json()
    ]
    assert sorted(statuses) == ["CANCELLED", "REJECTED"]


# ---- Document Center, AI Check and sharing -------------------------------------------------------


async def test_progressive_documents_are_private_and_ai_check_runs_on_partial_sets(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    _, order_id = await _order(client, p)

    empty = await client.get(
        f"/api/exporter/documents?import_request_id={order_id}", headers=p.exporter_h
    )
    assert empty.json()["documents"] == [] and empty.json()["ai_check_available"] is False
    refused = await client.post(
        "/api/exporter/documents/ai-check",
        json={"import_request_id": order_id},
        headers=p.exporter_h,
    )
    assert refused.status_code == 409

    pi = await _exporter_upload(
        client, p, order_id, "Proforma Invoice (PI)", make_pdf(INVOICE_LINES), "pi.pdf"
    )
    assert pi.status_code == 201, pi.text
    assert pi.json()["category"] == "TRANSACTION" and pi.json()["status"] == "UPLOADED"
    listing = await client.get(
        f"/api/exporter/documents?import_request_id={order_id}&category=TRANSACTION",
        headers=p.exporter_h,
    )
    assert listing.json()["ai_check_available"] is True and listing.json()["eligible_count"] == 1

    # Not visible to the importer or any agent: the importer's list is unchanged.
    importer_docs = await client.get(
        f"/api/import-requests/{order_id}/documents", headers=p.importer_h
    )
    assert importer_docs.json()["documents"] == []
    assert (
        await client.get(f"/api/exporter/documents/{pi.json()['id']}", headers=p.importer_h)
    ).status_code == 403
    assert (
        await client.get(
            f"/api/documents/{pi.json()['id']}/versions/{pi.json()['current_version']['id']}/file",
            headers=p.importer_h,
        )
    ).status_code == 404

    run = await client.post(
        "/api/exporter/documents/ai-check",
        json={"import_request_id": order_id},
        headers=p.exporter_h,
    )
    assert run.status_code == 202, run.text
    result = (
        await client.get(
            f"/api/exporter/documents/ai-check/{run.json()['id']}", headers=p.exporter_h
        )
    ).json()
    assert result["status"] == "COMPLETED"
    assert [i["label"] for i in result["items"]] == ["Proforma Invoice (PI)"]
    assert result["items"][0]["status"] != "PROCESSING"
    # Missing documents are reported as possibly needed, never as defects.
    assert any("Packing List" in m for m in result["possibly_missing"])
    assert "not prove" in result["disclaimer"]

    # A shipment document uploaded later sits in its own tab; a new run keeps the old one.
    later = await _exporter_upload(client, p, order_id, "Packing List", PDF, "packing.pdf")
    assert later.json()["category"] == "SHIPMENT"
    shipment_tab = await client.get(
        f"/api/exporter/documents?import_request_id={order_id}&category=SHIPMENT",
        headers=p.exporter_h,
    )
    assert [d["document_type"] for d in shipment_tab.json()["documents"]] == ["Packing List"]
    second = await client.post(
        "/api/exporter/documents/ai-check",
        json={"import_request_id": order_id},
        headers=p.exporter_h,
    )
    assert second.status_code == 202
    history = await client.get(
        f"/api/exporter/documents/ai-check?import_request_id={order_id}", headers=p.exporter_h
    )
    assert len(history.json()) == 2 and len(history.json()[0]["items"]) == 2

    # Replacing adds a version; the earlier one stays downloadable.
    replaced = await client.post(
        "/api/exporter/documents/upload",
        data={
            "import_request_id": order_id,
            "document_type": "Proforma Invoice (PI)",
            "replace_document_id": pi.json()["id"],
        },
        files={"file": ("pi-v2.pdf", PDF, "application/pdf")},
        headers=p.exporter_h,
    )
    assert [v["version"] for v in replaced.json()["versions"]] == [1, 2]
    first_version = pi.json()["current_version"]["id"]
    old = await client.get(
        f"/api/exporter/documents/{pi.json()['id']}/download?version_id={first_version}",
        headers=p.exporter_h,
    )
    assert old.status_code == 200 and old.content.startswith(b"%PDF")

    # Unrelated exporters can't reach the order.
    await make_user(db, "other-exporter@example.com", role=Role.EXPORTER)
    other = await auth_headers(client, "other-exporter@example.com")
    assert (
        await client.get(f"/api/exporter/documents?import_request_id={order_id}", headers=other)
    ).status_code == 404
    assert (
        await _exporter_upload(
            client, Parties(**{**p.__dict__, "exporter_h": other}), order_id, "Packing List"
        )
    ).status_code == 404


async def test_two_way_sharing_download_and_revocation(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    _, order_id = await _order(client, p)

    # Importer -> exporter: a Purchase Order.
    po_bytes = PDF + b"% purchase order\n"
    po = await upload(client, p.importer_h, order_id, "Purchase Order (PO)", po_bytes, "po.pdf")
    assert po.status_code == 200, po.text
    po_id = next(d["id"] for d in po.json()["documents"])
    shared = await client.post(
        f"/api/documents/{po_id}/share",
        json={"recipient_id": str(p.exporter.id)},
        headers=p.importer_h,
    )
    assert shared.status_code == 201, shared.text
    share = shared.json()
    assert share["sender"]["company"] == "Dhaka Imports Ltd" and share["direction"] == "SENT"
    note = await db.scalar(
        select(Notification).where(
            Notification.recipient_id == p.exporter.id, Notification.kind == "document_shared"
        )
    )
    assert note is not None and note.title == "New Document Shared"
    assert note.body == "Dhaka Imports Ltd has shared Purchase Order (PO) with you."

    # Shared once per version and recipient; only with the other party of the order.
    assert (
        await client.post(
            f"/api/documents/{po_id}/share",
            json={"recipient_id": str(p.exporter.id)},
            headers=p.importer_h,
        )
    ).status_code == 409
    assert (
        await client.post(
            f"/api/documents/{po_id}/share",
            json={"recipient_id": str(p.agent.id)},
            headers=p.importer_h,
        )
    ).status_code == 422

    # The exporter sees it in the Transaction tab, from the importer, and gets the original.
    tab = await client.get(
        f"/api/exporter/documents?import_request_id={order_id}&category=TRANSACTION",
        headers=p.exporter_h,
    )
    received = tab.json()["documents"]
    assert [d["origin"] for d in received] == ["RECEIVED"]
    assert received[0]["source_label"] == "Received from Dhaka Imports Ltd (importer)"
    assert tab.json()["ai_check_available"] is True
    inbox = await client.get("/api/documents/shared/received", headers=p.exporter_h)
    assert inbox.json()[0]["can_download"] is True
    downloaded = await client.get(
        f"/api/documents/shared/{share['id']}/download", headers=p.exporter_h
    )
    assert downloaded.status_code == 200 and downloaded.content == po_bytes
    assert await db.scalar(select(func.count()).select_from(DocumentDownloadLog)) == 1
    # No copy of the file was made: still one document row for the PO.
    assert await db.scalar(select(func.count()).select_from(TradeDocument)) == 1

    # An unrelated importer can't download it.
    await make_user(db, "importer2@example.com", role=Role.IMPORTER)
    stranger = await auth_headers(client, "importer2@example.com")
    assert (
        await client.get(f"/api/documents/shared/{share['id']}/download", headers=stranger)
    ).status_code == 404
    # The recipient can't revoke; the sender can, and downloads stop.
    assert (
        await client.patch(f"/api/documents/shared/{share['id']}/revoke", headers=p.exporter_h)
    ).status_code == 404
    revoked = await client.patch(
        f"/api/documents/shared/{share['id']}/revoke", headers=p.importer_h
    )
    assert revoked.json()["status"] == "REVOKED"
    denied = await client.get(f"/api/documents/shared/{share['id']}/download", headers=p.exporter_h)
    assert denied.status_code == 403
    # The original stays intact for its owner.
    original = await client.get(f"/api/import-requests/{order_id}/documents", headers=p.importer_h)
    assert len(original.json()["documents"]) == 1

    # Exporter -> importer: a Proforma Invoice.
    pi = await _exporter_upload(client, p, order_id, "Proforma Invoice (PI)")
    targets = await client.get("/api/documents/share-targets", headers=p.exporter_h)
    assert targets.json()[0]["counterpart"]["company"] == "Dhaka Imports Ltd"
    back = await client.post(
        f"/api/documents/{pi.json()['id']}/share",
        json={"recipient_id": str(p.importer.id)},
        headers=p.exporter_h,
    )
    assert back.status_code == 201, back.text
    got = await client.get(
        f"/api/documents/shared/{back.json()['id']}/download", headers=p.importer_h
    )
    assert got.status_code == 200 and got.content == PDF
    sent = await client.get("/api/documents/shared/sent", headers=p.exporter_h)
    assert sent.json()[0]["status"] == "DOWNLOADED" and sent.json()[0]["download_count"] == 1

    # A company can share only its own documents.
    assert (
        await client.post(
            f"/api/documents/{po_id}/share",
            json={"recipient_id": str(p.importer.id)},
            headers=p.exporter_h,
        )
    ).status_code == 404


# ---- overview / directory ---------------------------------------------------------------------


async def test_overview_statistics_matches_and_empty_state(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    empty = await client.get("/api/exporter/overview", headers=p.exporter_h)
    assert empty.json()["stats"] == {
        "confirmed_orders": 0,
        "orders_in_transit": 0,
        "completed_orders": 0,
        "pending_trade_requests": 0,
        "buyer_matches": 0,
        "total_products": 0,
    }
    assert (await client.get("/api/activities", headers=p.exporter_h)).json() == []

    # The importer has asked for cotton yarn under HS 5205 before.
    await create_request(client, p.importer_h)
    product = await _product(client, p)
    matches = await client.get("/api/exporter/buyer-matches", headers=p.exporter_h)
    assert [m["importer"]["business"]["company"] for m in matches.json()] == ["Dhaka Imports Ltd"]
    assert matches.json()[0]["score"] >= 50
    assert matches.json()[0]["importer"]["hs_headings"] == ["5205"]
    directory = await client.get("/api/exporter/importers?category=TEXTILES", headers=p.exporter_h)
    assert directory.json()["total"] == 1
    assert "Cotton yarn, 20 tonnes" not in directory.text  # request titles stay private
    none = await client.get("/api/exporter/importers?q=nobody", headers=p.exporter_h)
    assert none.json()["total"] == 0

    sent = await _trade_request(client, p, product["id"])
    stats = (await client.get("/api/exporter/overview", headers=p.exporter_h)).json()["stats"]
    assert stats["pending_trade_requests"] == 1 and stats["total_products"] == 1
    await client.post(
        f"/api/importer/trade-requests/{sent.json()['id']}/accept",
        json={"port_of_entry": "Mongla"},
        headers=p.importer_h,
    )
    stats = (await client.get("/api/exporter/overview", headers=p.exporter_h)).json()["stats"]
    assert stats["confirmed_orders"] == 1 and stats["pending_trade_requests"] == 0
    kinds = [a["kind"] for a in (await client.get("/api/activities", headers=p.exporter_h)).json()]
    assert {
        "product_added",
        "trade_request_sent",
        "trade_request_accepted",
        "order_confirmed",
    } <= set(kinds)
    assert await db.scalar(select(func.count()).where(TradeActivity.user_id == p.importer.id))


# ---- renewals and re-verification ----------------------------------------------------------


async def test_annual_renewal_and_reverification(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    expiry = date.today() + timedelta(days=20)
    await make_application(
        db,
        p.exporter,
        status=ApplicationStatus.APPROVED,
        reference="TRX-2026-920001",
        licence_number="ERC-1234",
        licence_issue_date=date.today() - timedelta(days=345),
        licence_expiry_date=expiry,
    )
    overview = (await client.get("/api/renewals", headers=p.exporter_h)).json()
    licence = next(d for d in overview["documents"] if d["kind"] == "LICENCE")
    assert licence["status"] == "EXPIRING_SOON" and licence["days_remaining"] == 20

    # Reminder: once per interval, never repeated.
    assert await renewal_service.send_reminders(db) == 1
    assert await renewal_service.send_reminders(db) == 0

    new_expiry = expiry + timedelta(days=365)
    created = await client.post(
        "/api/renewals",
        json={
            "document_kind": "LICENCE",
            "document_number": "ERC-1234",
            "issue_date": str(expiry),
            "expiry_date": str(new_expiry),
        },
        headers=p.exporter_h,
    )
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    early = await client.post(f"/api/renewals/{sid}/submit", headers=p.exporter_h)
    assert early.status_code == 409
    uploaded = await client.post(
        f"/api/renewals/{sid}/documents",
        files={"file": ("erc.pdf", PDF, "application/pdf")},
        headers=p.exporter_h,
    )
    assert uploaded.json()["can_pay"] is True and uploaded.json()["can_submit"] is False
    paid = await client.post(
        f"/api/renewals/{sid}/payments", json={"method": "bKash"}, headers=p.exporter_h
    )
    assert paid.json()["status"] == "SUCCEEDED", paid.text
    submitted = await client.post(f"/api/renewals/{sid}/submit", headers=p.exporter_h)
    assert submitted.json()["status"] == "SUBMITTED"
    # Uploading alone renews nothing.
    application = await db.scalar(
        select(BusinessApplication).where(BusinessApplication.user_id == p.exporter.id)
    )
    assert application is not None and application.licence_expiry_date == expiry

    queue = await client.get("/api/admin/renewals?status=SUBMITTED", headers=p.admin_h)
    assert queue.json()["total"] == 1
    await client.post(f"/api/admin/renewals/{sid}/start-review", headers=p.admin_h)
    assert (
        await client.post(f"/api/admin/renewals/{sid}/reject", json={}, headers=p.admin_h)
    ).status_code == 422
    approved = await client.post(
        f"/api/admin/renewals/{sid}/approve", json={"note": ""}, headers=p.admin_h
    )
    assert approved.json()["status_label"] == "Renewed"
    await db.refresh(application)
    assert application.licence_expiry_date == new_expiry
    assert approved.json()["previous_expiry_date"] == str(expiry)
    licence = next(
        d
        for d in (await client.get("/api/renewals", headers=p.exporter_h)).json()["documents"]
        if d["kind"] == "LICENCE"
    )
    assert licence["status"] == "RENEWED"

    # Re-verification asks for one document; the business stays verified.
    asked = await client.post(
        f"/api/admin/users/{p.exporter.id}/reverification",
        json={"document_kind": "BIN", "reason": "Please confirm your current BIN certificate."},
        headers=p.admin_h,
    )
    assert asked.status_code == 200, asked.text
    rid = asked.json()["id"]
    assert asked.json()["status"] == "REQUESTED" and asked.json()["fee"] == 0
    await client.post(
        f"/api/renewals/{rid}/documents",
        files={"file": ("bin.pdf", PDF, "application/pdf")},
        headers=p.exporter_h,
    )
    done = await client.post(f"/api/renewals/{rid}/submit", headers=p.exporter_h)
    assert done.json()["status"] == "SUBMITTED"
    me = await client.get("/api/users/me", headers=p.exporter_h)
    assert me.json()["verification_status"] in ("APPROVED", "VERIFIED")
    # The original registration documents are untouched (none were uploaded here at all).
    assert application.status is ApplicationStatus.APPROVED
