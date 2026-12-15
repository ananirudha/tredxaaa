import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.deps import DbSession, Meta, Principal, require
from app.core.permissions import Permission
from app.models import ImportRequestStatus, OrderStatus
from app.schemas.orders import (
    CancelOrder,
    CloseImportRequest,
    ConfirmOrder,
    CreateImportRequest,
    CreateOrder,
    CreateShipmentFromOrder,
    ImportRequestOut,
    OrderOut,
    UpdateImportRequest,
    UpdateOrder,
)
from app.services import orders as service

router = APIRouter(tags=["import requests and orders"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]


@router.get("/import-requests", response_model=list[ImportRequestOut])
def list_import_requests(
    principal: Reader, db: DbSession, status: ImportRequestStatus | None = None
) -> list[ImportRequestOut]:
    return service.list_requests(db, principal, status)


@router.post("/import-requests", response_model=ImportRequestOut, status_code=status.HTTP_201_CREATED)
def create_import_request(body: CreateImportRequest, principal: Writer, db: DbSession, meta: Meta):
    """Record what you want to import. Exporters cannot see requests yet; this is your own record."""
    return service.create_request(db, principal, body, meta)


@router.get("/import-requests/{request_id}", response_model=ImportRequestOut)
def get_import_request(request_id: uuid.UUID, principal: Reader, db: DbSession):
    return service.get_request(db, principal, request_id)


@router.patch("/import-requests/{request_id}", response_model=ImportRequestOut)
def update_import_request(
    request_id: uuid.UUID, body: UpdateImportRequest, principal: Writer, db: DbSession, meta: Meta
):
    return service.update_request(db, principal, request_id, body, meta)


@router.post("/import-requests/{request_id}/open", response_model=ImportRequestOut)
def open_import_request(request_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta):
    return service.open_request(db, principal, request_id, meta)


@router.post("/import-requests/{request_id}/close", response_model=ImportRequestOut)
def close_import_request(
    request_id: uuid.UUID, body: CloseImportRequest, principal: Writer, db: DbSession, meta: Meta
):
    return service.close_request(db, principal, request_id, body.status, body.reason, meta)


@router.get("/orders", response_model=list[OrderOut])
def list_orders(principal: Reader, db: DbSession, status: OrderStatus | None = None) -> list[OrderOut]:
    return service.list_orders(db, principal, status)


@router.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def create_order(body: CreateOrder, principal: Writer, db: DbSession, meta: Meta) -> OrderOut:
    """Draft an order, on its own or from an import request (whose details fill the gaps)."""
    return service.create_order(db, principal, body, meta)


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: uuid.UUID, principal: Reader, db: DbSession) -> OrderOut:
    return service.get_order(db, principal, order_id)


@router.patch("/orders/{order_id}", response_model=OrderOut)
def update_order(order_id: uuid.UUID, body: UpdateOrder, principal: Writer, db: DbSession, meta: Meta):
    return service.update_order(db, principal, order_id, body, meta)


@router.post("/orders/{order_id}/confirm", response_model=OrderOut)
def confirm_order(order_id: uuid.UUID, body: ConfirmOrder, principal: Writer, db: DbSession, meta: Meta):
    """Confirm the order with the exporter. By default this also creates the shipment that tracks it."""
    return service.confirm_order(db, principal, order_id, body.create_shipment, body.estimated_arrival, meta)


@router.post("/orders/{order_id}/shipment", response_model=OrderOut)
def create_order_shipment(
    order_id: uuid.UUID, body: CreateShipmentFromOrder, principal: Writer, db: DbSession, meta: Meta
):
    return service.create_shipment_for_order(db, principal, order_id, body.estimated_arrival, meta)


@router.post("/orders/{order_id}/complete", response_model=OrderOut)
def complete_order(order_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta) -> OrderOut:
    return service.complete_order(db, principal, order_id, meta)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(order_id: uuid.UUID, body: CancelOrder, principal: Writer, db: DbSession, meta: Meta):
    return service.cancel_order(db, principal, order_id, body.reason, meta)
