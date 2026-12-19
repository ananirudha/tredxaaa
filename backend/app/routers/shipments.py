"""Shipment tracking endpoints. Every route requires an approved, active business account;
the service decides per request whether the caller is its importer, confirmed exporter or
accepted C&F agent (anything else is 404)."""

import uuid

from fastapi import APIRouter, Response

from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.schemas.shipment import (
    ShipmentDetailOut,
    ShipmentEventIn,
    ShipmentIn,
    ShipmentSummaryOut,
)
from app.services import shipment_service

router = APIRouter(tags=["shipments"])


@router.get("/shipments", response_model=list[ShipmentSummaryOut])
async def list_shipments(user: VerifiedBusiness, db: DbSession) -> list[ShipmentSummaryOut]:
    return await shipment_service.list_for(db, user)


@router.get("/import-requests/{request_id}/shipment", response_model=ShipmentDetailOut)
async def get_shipment(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> ShipmentDetailOut:
    return await shipment_service.detail(db, await shipment_service.access(db, user, request_id))


@router.put("/import-requests/{request_id}/shipment", response_model=ShipmentDetailOut)
async def save_shipment(
    request_id: uuid.UUID, data: ShipmentIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ShipmentDetailOut:
    enforce("shipment_write", ["30/minute"], str(user.id))
    return await shipment_service.save_details(db, user, request_id, data, client.ip)


@router.post("/import-requests/{request_id}/shipment/events", response_model=ShipmentDetailOut)
async def report_event(
    request_id: uuid.UUID,
    data: ShipmentEventIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ShipmentDetailOut:
    enforce("shipment_write", ["30/minute"], str(user.id))
    return await shipment_service.report_event(db, user, request_id, data, client.ip)


@router.get("/import-requests/{request_id}/shipment/report", response_class=Response)
async def shipment_report(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    data, name = await shipment_service.report_pdf(db, user, request_id, client.ip)
    return attachment(data, "application/pdf", name)
