"""Shipment tracking: access, role permissions, append-only events, the clearance timeline,
the tracking provider and the PDF report."""

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pypdf import PdfReader
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification, Role, Shipment, ShipmentEvent
from app.schemas.common import CLEARANCE_REPORTED_BY_AGENT, NO_TRACKING_SOURCE
from tests.conftest import auth_headers, make_user
from tests.trade_helpers import (
    PDF,
    Parties,
    accepted_assignment,
    confirm_exporter,
    create_request,
    setup_parties,
)


def _iso(delta_hours: float = 0) -> str:
    return (datetime.now(UTC) + timedelta(hours=delta_hours)).isoformat()


async def _event(
    client: httpx.AsyncClient, headers: dict[str, str], rid: str, milestone: str, **extra: Any
) -> httpx.Response:
    body = {"milestone": milestone, "occurred_at": _iso(-1), **extra}
    return await client.post(
        f"/api/import-requests/{rid}/shipment/events", json=body, headers=headers
    )


async def _ready(client: httpx.AsyncClient, db: AsyncSession) -> tuple[Parties, str, str]:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await confirm_exporter(client, p, rid)
    aid = await accepted_assignment(client, p, rid)
    return p, rid, aid


async def test_parties_and_permissions(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, rid, aid = await _ready(client, db)

    # Nothing yet: honest empty state, no tracking source.
    empty = await client.get(f"/api/import-requests/{rid}/shipment", headers=p.importer_h)
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert body["shipment"] is None and body["timeline"] == []
    assert body["tracking"] == {"connected": False, "provider": None, "message": NO_TRACKING_SOURCE}
    assert body["agent"]["company"] == "Eastern C&F"
    assert body["agent"]["customs_station"] == "Chattogram Custom House"
    assert body["permissions"] == {"can_edit_details": False, "milestones": ["Delivery received"]}

    # The exporter enters details and reports departure.
    details = {
        "carrier": "Maersk Line",
        "bill_of_lading_number": "MAEU123456",
        "vessel_name": "Maersk Kowloon",
        "voyage_number": "245W",
        "container_numbers": ["MSKU 1234567", "mscu-7654321", "MSKU1234567"],
        "port_of_loading": "Ningbo",
        "port_of_discharge": "Chattogram",
        "etd": _iso(-48),
        "eta": _iso(240),
    }
    saved = await client.put(
        f"/api/import-requests/{rid}/shipment", json=details, headers=p.exporter_h
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["shipment"]["container_numbers"] == ["MSKU1234567", "MSCU7654321"]
    assert saved.json()["agent"] is None  # the exporter doesn't see the clearance side
    departed = await _event(client, p.exporter_h, rid, "Departed port of loading", note="On board")
    assert departed.status_code == 200, departed.text
    assert departed.json()["shipment"]["atd"] is not None  # filled from the first departure

    # Only the exporter edits details; importers and agents can't.
    for headers in (p.importer_h, p.agent_h):
        refused = await client.put(
            f"/api/import-requests/{rid}/shipment", json=details, headers=headers
        )
        assert refused.status_code == 403

    # Each party reports only its own milestones.
    assert (await _event(client, p.importer_h, rid, "DEPARTED")).status_code == 403
    assert (await _event(client, p.exporter_h, rid, "Delivery received")).status_code == 403
    assert (await _event(client, p.agent_h, rid, "In transit")).status_code == 403
    clearance = await _event(client, p.agent_h, rid, "CUSTOMS_CLEARANCE")
    assert clearance.status_code == 403
    assert "clearance workflow" in clearance.json()["error"]["message"]
    arrived = await _event(client, p.agent_h, rid, "ARRIVED_AT_PORT")
    assert arrived.status_code == 200, arrived.text
    assert (await _event(client, p.agent_h, rid, "Released from port")).status_code == 200
    delivered = await _event(client, p.importer_h, rid, "DELIVERED")
    assert delivered.status_code == 200
    again = await _event(client, p.importer_h, rid, "DELIVERED")
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_REPORTED"

    # Never verified, never OFFICIAL, and clients can't ask for either.
    forged = await _event(client, p.exporter_h, rid, "OTHER", verified=True, source="OFFICIAL")
    assert forged.status_code == 422
    events = list(await db.scalars(select(ShipmentEvent)))
    assert len(events) == 4
    assert all(not e.verified and e.source.value != "OFFICIAL" for e in events)
    assert {e.source.value for e in events} == {"EXPORTER", "CNF_AGENT", "IMPORTER"}

    # Future times and documents from other requests are refused.
    future = await _event(client, p.exporter_h, rid, "OTHER", occurred_at=_iso(5))
    assert future.status_code == 422
    other = (await create_request(client, p.importer_h))["id"]
    up = await client.post(
        f"/api/import-requests/{other}/documents",
        data={"document_type": "Bill of Lading (B/L)"},
        files={"file": ("bl.pdf", PDF, "application/pdf")},
        headers=p.importer_h,
    )
    foreign_doc = up.json()["documents"][0]["id"]
    wrong_doc = await _event(client, p.agent_h, rid, "OTHER", document_id=foreign_doc)
    assert wrong_doc.status_code == 422

    # Others are notified of a report, the reporter isn't.
    notes = list(
        await db.scalars(select(Notification).where(Notification.kind == "shipment_update"))
    )
    assert notes and all(n.link and n.link["page"] == "Shipments" for n in notes)
    del aid


async def test_outsiders_get_404(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, rid, _ = await _ready(client, db)
    stranger = await make_user(
        db, "other-importer@example.com", role=Role.IMPORTER, company_name="Other Ltd"
    )
    other_exporter = await make_user(
        db, "other-exporter@example.com", role=Role.EXPORTER, company_name="Nope Co"
    )
    for user in (stranger, other_exporter):
        headers = await auth_headers(client, user.email)
        assert (
            await client.get(f"/api/import-requests/{rid}/shipment", headers=headers)
        ).status_code == 404
        assert (await _event(client, headers, rid, "DELIVERED")).status_code == 404
        listed = await client.get("/api/shipments", headers=headers)
        assert listed.status_code == 200 and listed.json() == []
    # Administrators have no trade access at all.
    admin = await client.get(f"/api/import-requests/{rid}/shipment", headers=p.admin_h)
    assert admin.status_code == 403
    # A pending (unconfirmed) exporter can't see the shipment either.
    rid2 = (await create_request(client, p.importer_h))["id"]
    await client.post(
        f"/api/import-requests/{rid2}/exporter",
        json={"exporter_id": str(p.exporter.id)},
        headers=p.importer_h,
    )
    pending = await client.get(f"/api/import-requests/{rid2}/shipment", headers=p.exporter_h)
    assert pending.status_code == 404


async def test_clearance_updates_join_the_timeline_without_copies(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p, rid, aid = await _ready(client, db)
    assert (await _event(client, p.exporter_h, rid, "BOOKED")).status_code == 200
    stage = await client.post(
        f"/api/assignments/{aid}/status-updates",
        json={"stage": "Physical inspection", "note": "Container opened"},
        headers=p.agent_h,
    )
    assert stage.status_code == 200, stage.text

    importer_view = (
        await client.get(f"/api/import-requests/{rid}/shipment", headers=p.importer_h)
    ).json()
    kinds = [(i["kind"], i["title"]) for i in importer_view["timeline"]]
    assert ("clearance", "Physical inspection") in kinds
    assert ("shipment_event", "Shipment booked") in kinds
    clearance = next(i for i in importer_view["timeline"] if i["kind"] == "clearance")
    assert clearance["reported_by_label"] == CLEARANCE_REPORTED_BY_AGENT
    assert clearance["reporter"] == "Eastern C&F" and clearance["verified"] is False
    times = [i["at"] for i in importer_view["timeline"]]
    assert times == sorted(times)
    # Not copied: only the booking is a shipment event.
    assert await db.scalar(select(func.count()).select_from(ShipmentEvent)) == 1
    # The exporter sees shipment events only.
    exporter_view = (
        await client.get(f"/api/import-requests/{rid}/shipment", headers=p.exporter_h)
    ).json()
    assert [i["kind"] for i in exporter_view["timeline"]] == ["shipment_event"]


async def test_events_are_append_only(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, rid, _ = await _ready(client, db)
    assert (await _event(client, p.exporter_h, rid, "BOOKED")).status_code == 200
    with pytest.raises(DBAPIError, match="append-only"):
        await db.execute(text("UPDATE shipment_events SET note = 'changed'"))
    await db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        await db.execute(text("DELETE FROM shipment_events"))
    await db.rollback()
    # No route edits or deletes an event.
    event_id = (await db.scalars(select(ShipmentEvent.id))).one()
    for method in ("PUT", "PATCH", "DELETE"):
        response = await client.request(
            method, f"/api/import-requests/{rid}/shipment/events/{event_id}", headers=p.exporter_h
        )
        assert response.status_code in (404, 405)


async def test_one_shipment_per_request(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, rid, _ = await _ready(client, db)
    # Tests share one connection, so calls run one after another; concurrent creates are
    # handled by INSERT ... ON CONFLICT DO NOTHING on the unique key checked below.
    for i in range(3):
        response = await _event(client, p.exporter_h, rid, "OTHER", note=f"n{i}")
        assert response.status_code == 200, response.text
    assert await db.scalar(select(func.count()).select_from(Shipment)) == 1
    existing = (await db.scalars(select(Shipment))).one()
    db.add(Shipment(import_request_id=existing.import_request_id, container_numbers=[]))
    with pytest.raises(IntegrityError):
        await db.flush()
    await db.rollback()


async def test_list_and_report(client: httpx.AsyncClient, db: AsyncSession) -> None:
    p, rid, _ = await _ready(client, db)
    await client.put(
        f"/api/import-requests/{rid}/shipment",
        json={"carrier": "Maersk Line", "port_of_loading": "Ningbo", "eta": _iso(100)},
        headers=p.exporter_h,
    )
    assert (await _event(client, p.exporter_h, rid, "IN_TRANSIT")).status_code == 200
    for headers in (p.importer_h, p.exporter_h, p.agent_h):
        listed = (await client.get("/api/shipments", headers=headers)).json()
        assert [x["request"]["id"] for x in listed] == [rid]
        assert listed[0]["latest_milestone"] == "In transit"
        assert listed[0]["shipment"]["carrier"] == "Maersk Line"

    report = await client.get(f"/api/import-requests/{rid}/shipment/report", headers=p.importer_h)
    assert report.status_code == 200
    assert report.headers["content-type"] == "application/pdf"
    assert report.content.startswith(b"%PDF-")
    import io

    pdf_text = "\n".join(
        page.extract_text() for page in PdfReader(io.BytesIO(report.content)).pages
    )
    assert "Maersk Line" in pdf_text and "In transit" in pdf_text
    assert "No official tracking source connected." in pdf_text
    assert "not verified" in pdf_text
    stranger = await make_user(db, "x@example.com", role=Role.IMPORTER, company_name="X")
    refused = await client.get(
        f"/api/import-requests/{rid}/shipment/report",
        headers=await auth_headers(client, stranger.email),
    )
    assert refused.status_code == 404


async def test_cancelled_requests_are_read_only(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    p = await setup_parties(client, db)
    rid = (await create_request(client, p.importer_h))["id"]
    await confirm_exporter(client, p, rid)
    cancelled = await client.post(
        f"/api/import-requests/{rid}/cancel",
        json={"reason": "Order withdrawn"},
        headers=p.importer_h,
    )
    assert cancelled.status_code == 200, cancelled.text
    refused = await _event(client, p.exporter_h, rid, "BOOKED")
    assert refused.status_code == 409
    view = (await client.get(f"/api/import-requests/{rid}/shipment", headers=p.exporter_h)).json()
    assert view["permissions"] == {"can_edit_details": False, "milestones": []}
