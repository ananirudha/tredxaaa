"""Official carrier / Customs updates: off until configured, HMAC-signed with a replay window,
matched to exactly one shipment, recorded as verified OFFICIAL events, idempotent on retry."""

import hashlib
import hmac
import json
import time
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Notification, ShipmentEvent, ShipmentEventSource
from tests.trade_helpers import accepted_assignment, confirm_exporter, create_request, setup_parties

SECRET = "official-updates-test-secret-0123456789abcdef"
URL = "/api/integrations/official-updates"


def _signed(body: dict[str, Any], *, secret: str = SECRET, at: int | None = None) -> dict[str, Any]:
    raw = json.dumps(body).encode()
    stamp = str(at if at is not None else int(time.time()))
    digest = hmac.new(secret.encode(), stamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return {
        "content": raw,
        "headers": {
            "Content-Type": "application/json",
            "X-Tradexa-Timestamp": stamp,
            "X-Tradexa-Signature": f"sha256={digest}",
        },
    }


def _event(**overrides: Any) -> dict[str, Any]:
    return {
        "external_id": "evt-1",
        "bill_of_lading_number": "MAEU998877",
        "milestone": "ARRIVED_AT_PORT",
        "occurred_at": "2026-12-18T06:30:00+06:00",
        "description": "Vessel berthed",
        "location": "Chattogram",
        **overrides,
    }


async def test_endpoint_is_off_until_configured(client: httpx.AsyncClient) -> None:
    response = await client.post(URL, **_signed({"source": "CARRIER", "events": [_event()]}))
    assert response.status_code == 404


async def test_signed_updates_are_recorded_as_verified(
    client: httpx.AsyncClient, db: AsyncSession, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OFFICIAL_UPDATES_SECRET", SecretStr(SECRET))
    p = await setup_parties(client, db)
    request = await create_request(client, p.importer_h)
    await confirm_exporter(client, p, request["id"])
    await accepted_assignment(client, p, request["id"])
    saved = await client.put(
        f"/api/import-requests/{request['id']}/shipment",
        json={
            "carrier": "Maersk Line",
            "bill_of_lading_number": "MAEU998877",
            "container_numbers": ["MSKU1234567"],
        },
        headers=p.exporter_h,
    )
    assert saved.status_code == 200, saved.text
    body = {"source": "CARRIER", "events": [_event()]}

    # Wrong secret, stale timestamp and missing headers are refused before anything is read.
    assert (await client.post(URL, **_signed(body, secret="x" * 40))).status_code == 401
    stale = _signed(body, at=int(time.time()) - 3600)
    assert (await client.post(URL, **stale)).status_code == 401
    bare = await client.post(
        URL, content=json.dumps(body), headers={"Content-Type": "application/json"}
    )
    assert bare.status_code == 401
    # A body changed after signing fails too.
    tampered = _signed(body)
    tampered["content"] = tampered["content"].replace(b"berthed", b"released")
    assert (await client.post(URL, **tampered)).status_code == 401

    ok = await client.post(URL, **_signed(body))
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"accepted": ["evt-1"], "duplicates": [], "unmatched": []}
    event = await db.scalar(
        select(ShipmentEvent).where(ShipmentEvent.source == ShipmentEventSource.OFFICIAL)
    )
    assert event is not None and event.verified and event.reported_by is None

    # Retried delivery: recorded once. Unknown B/L: reported back, not guessed.
    again = await client.post(
        URL,
        **_signed(
            {
                "source": "CARRIER",
                "events": [
                    _event(),
                    _event(external_id="evt-2", bill_of_lading_number="UNKNOWN1"),
                ],
            }
        ),
    )
    assert again.json() == {"accepted": [], "duplicates": ["evt-1"], "unmatched": ["evt-2"]}

    # Customs release matched by container; every party sees it as verified.
    released = await client.post(
        URL,
        **_signed(
            {
                "source": "CUSTOMS",
                "events": [
                    _event(
                        external_id="cus-1",
                        bill_of_lading_number=None,
                        container_number="MSKU1234567",
                        milestone="RELEASED",
                        occurred_at="2026-12-19T10:00:00+06:00",
                        description="Release order issued",
                    )
                ],
            }
        ),
    )
    assert released.json()["accepted"] == ["cus-1"]
    detail = (
        await client.get(f"/api/import-requests/{request['id']}/shipment", headers=p.agent_h)
    ).json()
    official = [i for i in detail["timeline"] if i["source"] == "OFFICIAL"]
    assert len(official) == 2 and all(i["verified"] for i in official)
    assert detail["tracking"]["connected"] is True
    notified = set(
        await db.scalars(
            select(Notification.recipient_id).where(
                Notification.kind == "shipment_update", Notification.title.contains("(verified)")
            )
        )
    )
    assert notified == {p.importer.id, p.exporter.id, p.agent.id}

    # Bad input is a 422 with field errors, not a crash.
    invalid = await client.post(
        URL, **_signed({"source": "CARRIER", "events": [_event(occurred_at="2026-12-18T06:30:00")]})
    )
    assert invalid.status_code == 422
