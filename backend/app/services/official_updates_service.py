"""Official shipment and Customs updates pushed by an authorized integrator.

A carrier-tracking or Customs integration posts signed events to
POST /api/integrations/official-updates. They are the only events recorded with source
OFFICIAL and verified=true; no user endpoint can create them. The endpoint is off (404)
until OFFICIAL_UPDATES_SECRET is configured.

Signature: X-Tradexa-Timestamp is the Unix time in seconds and X-Tradexa-Signature is
"sha256=" + hex(HMAC-SHA256(secret, "<timestamp>." + raw body)). Requests older or newer than
OFFICIAL_UPDATES_MAX_SKEW_SECONDS are refused, so a captured request can't be replayed later;
an event already recorded (same shipment, milestone and time) is skipped, so retries are safe.
"""

import hashlib
import hmac
import time
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.models import (
    ImportRequest,
    Shipment,
    ShipmentEvent,
    ShipmentEventSource,
    ShipmentMilestone,
)
from app.schemas.common import SHIPMENT_MILESTONE_LABELS, StrictModel
from app.services import audit_service, notification_service

MAX_EVENTS = 100


class OfficialEventIn(StrictModel):
    external_id: str = Field(min_length=1, max_length=100)
    # How the shipment is found: the Tradexa order reference, B/L number or a container number.
    reference: str | None = Field(default=None, max_length=40)
    bill_of_lading_number: str | None = Field(default=None, max_length=100)
    container_number: str | None = Field(default=None, max_length=40)
    milestone: ShipmentMilestone
    occurred_at: datetime
    description: str = Field(min_length=1, max_length=500)
    location: str | None = Field(default=None, max_length=200)

    @field_validator("occurred_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("must include a time zone")
        return value


class OfficialUpdatesIn(StrictModel):
    source: Literal["CARRIER", "CUSTOMS"]
    events: list[OfficialEventIn] = Field(min_length=1, max_length=MAX_EVENTS)


class OfficialUpdatesOut(StrictModel):
    accepted: list[str]
    duplicates: list[str]
    unmatched: list[str]


def verify_signature(raw: bytes, timestamp: str | None, signature: str | None) -> None:
    """404 when the integration is off; 401 for a missing, stale or wrong signature."""
    settings = get_settings()
    secret = settings.OFFICIAL_UPDATES_SECRET
    if secret is None:
        raise AppError(404, "NOT_FOUND", "Not found.")
    invalid = AppError(401, "INVALID_SIGNATURE", "The request signature is not valid.")
    if not timestamp or not signature or not timestamp.isdigit():
        raise invalid
    if abs(time.time() - int(timestamp)) > settings.OFFICIAL_UPDATES_MAX_SKEW_SECONDS:
        raise invalid
    expected = (
        "sha256="
        + hmac.new(
            secret.get_secret_value().encode(), timestamp.encode() + b"." + raw, hashlib.sha256
        ).hexdigest()
    )
    if not hmac.compare_digest(expected.encode(), signature.strip().encode()):
        raise invalid


async def _find_shipment(db: AsyncSession, event: OfficialEventIn) -> Shipment | None:
    """The one shipment the event names; None when nothing or more than one matches."""
    candidates: list[Shipment] = []
    if event.reference:
        request = await db.scalar(
            select(ImportRequest).where(ImportRequest.reference == event.reference.strip())
        )
        if request is not None:
            found = await db.scalar(
                select(Shipment).where(Shipment.import_request_id == request.id)
            )
            candidates = [found] if found else []
    elif event.bill_of_lading_number:
        candidates = list(
            await db.scalars(
                select(Shipment).where(
                    Shipment.bill_of_lading_number == event.bill_of_lading_number.strip()
                )
            )
        )
    elif event.container_number:
        candidates = list(
            await db.scalars(
                select(Shipment).where(
                    Shipment.container_numbers.contains([event.container_number.strip()])
                )
            )
        )
    return candidates[0] if len(candidates) == 1 else None


async def ingest(db: AsyncSession, data: OfficialUpdatesIn, ip: str | None) -> OfficialUpdatesOut:
    from app.services import sharing_service  # imported here: sharing imports trade services

    name = get_settings().OFFICIAL_UPDATES_SOURCE_NAME
    reporter = f"{name} ({'Customs' if data.source == 'CUSTOMS' else 'Carrier'})"[:200]
    accepted: list[str] = []
    duplicates: list[str] = []
    unmatched: list[str] = []
    for event in data.events:
        shipment = await _find_shipment(db, event)
        if shipment is None:
            unmatched.append(event.external_id)
            continue
        already = await db.scalar(
            select(ShipmentEvent.id).where(
                ShipmentEvent.shipment_id == shipment.id,
                ShipmentEvent.source == ShipmentEventSource.OFFICIAL,
                ShipmentEvent.milestone == event.milestone,
                ShipmentEvent.occurred_at == event.occurred_at,
            )
        )
        if already is not None:
            duplicates.append(event.external_id)
            continue
        note = event.description + (f" · {event.location}" if event.location else "")
        record = ShipmentEvent(
            shipment_id=shipment.id,
            milestone=event.milestone,
            occurred_at=event.occurred_at,
            note=note,
            source=ShipmentEventSource.OFFICIAL,
            reported_by=None,
            reporter_company=reporter,
            verified=True,
        )
        db.add(record)
        if event.milestone is ShipmentMilestone.DEPARTED and shipment.atd is None:
            shipment.atd = event.occurred_at
        if event.milestone is ShipmentMilestone.ARRIVED_AT_PORT and shipment.ata is None:
            shipment.ata = event.occurred_at
        await db.flush()
        request = await db.get(ImportRequest, shipment.import_request_id)
        if request is None:  # pragma: no cover - shipments always belong to a request
            continue
        parties = await sharing_service.order_parties(db, request)
        audit_service.record(
            db,
            "trade.shipment_official_update",
            target_user_id=request.importer_id,
            ip=ip,
            entity_type="shipment",
            entity_id=shipment.id,
            details={
                "import_request": request.reference,
                "milestone": event.milestone.value,
                "source": data.source,
                "external_id": event.external_id,
            },
        )
        label = SHIPMENT_MILESTONE_LABELS[event.milestone]
        await notification_service.notify(
            db,
            list(parties.ids),
            "shipment_update",
            f"{request.reference}: {label} (verified)",
            f"Official update from {reporter}: {note}",
            link={"page": "Shipments", "id": str(request.id)},
            entity_type="shipment",
            entity_id=shipment.id,
            event_key=str(record.id),
        )
        accepted.append(event.external_id)
    return OfficialUpdatesOut(accepted=accepted, duplicates=duplicates, unmatched=unmatched)
