"""Import requests and orders for the importer's own company.

Exporters are not on Tradexa yet: an open request is the importer's own record of what they are
looking for, and an order names its exporter as free text. Confirming an order can create the
shipment that tracks it, with the first three timeline stages filled in from the order.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.models import (
    ImportRequest,
    ImportRequestStatus,
    MilestoneStatus,
    Order,
    OrderStatus,
    PartyRole,
    Shipment,
    TimelineStage,
)
from app.models.trade import EventSource
from app.schemas.orders import (
    CreateImportRequest,
    CreateOrder,
    ImportRequestOut,
    OrderOut,
    UpdateImportRequest,
    UpdateOrder,
)
from app.schemas.shipments import CreateShipmentRequest, PartyIn
from app.services import activity, audit
from app.services import shipments as shipment_service

EDITABLE_REQUEST = (ImportRequestStatus.DRAFT, ImportRequestStatus.OPEN)
ACTIVE_ORDER = (OrderStatus.DRAFT, OrderStatus.CONFIRMED)


def now() -> datetime:
    return datetime.now(UTC)


def _record(db, principal, meta, action, target, description, shipment_id=None):
    kind = "import_request" if isinstance(target, ImportRequest) else "order"
    audit.record(
        db,
        f"{kind}.{action}",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type=kind,
        target_id=target.id,
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type=f"{kind}.{action}",
        description=description,
        principal=principal,
        shipment_id=shipment_id,
        target_type=kind,
        target_id=target.id,
    )


# ---------- import requests ----------


def _owned_request(
    db: Session, principal: Principal, request_id: uuid.UUID, for_update=False
) -> ImportRequest:
    stmt = select(ImportRequest).where(
        ImportRequest.id == request_id, ImportRequest.company_id == principal.company_id
    )
    req = db.scalar(stmt.with_for_update() if for_update else stmt)
    if req is None:
        raise not_found("Import request")
    return req


def request_out(db: Session, req: ImportRequest) -> ImportRequestOut:
    out = ImportRequestOut.model_validate(req)
    out.order_ids = list(db.scalars(select(Order.id).where(Order.import_request_id == req.id)))
    return out


def list_requests(
    db: Session, principal: Principal, status: ImportRequestStatus | None
) -> list[ImportRequestOut]:
    stmt = select(ImportRequest).where(ImportRequest.company_id == principal.company_id)
    if status:
        stmt = stmt.where(ImportRequest.status == status)
    rows = db.scalars(stmt.order_by(ImportRequest.created_at.desc()).limit(200)).all()
    return [request_out(db, r) for r in rows]


def get_request(db: Session, principal: Principal, request_id: uuid.UUID) -> ImportRequestOut:
    return request_out(db, _owned_request(db, principal, request_id))


def create_request(db: Session, principal: Principal, body: CreateImportRequest, meta: RequestMeta):
    data = body.model_dump(exclude={"open"})
    req = ImportRequest(
        company_id=principal.company_id,
        reference=shipment_service.next_reference(db, principal.company_id, "IR"),
        created_by_user_id=principal.user.id,
        status=ImportRequestStatus.OPEN if body.open else ImportRequestStatus.DRAFT,
        opened_at=now() if body.open else None,
        **data,
    )
    db.add(req)
    db.flush()
    state = "opened" if body.open else "saved as a draft"
    _record(db, principal, meta, "created", req, f"Import request {req.reference} {state}: {req.title}")
    db.commit()
    return request_out(db, req)


def update_request(db: Session, principal: Principal, request_id: uuid.UUID, body: UpdateImportRequest, meta):
    req = _owned_request(db, principal, request_id, for_update=True)
    if req.status not in EDITABLE_REQUEST:
        raise AppError(409, "request_closed", "This request is no longer open and cannot be changed.")
    changes = body.model_dump(exclude_unset=True)
    if "title" in changes and changes["title"] is None:
        raise AppError(422, "title_required", "A request needs a title.")
    for key, value in changes.items():
        setattr(req, key, value)
    audit.record(
        db,
        "import_request.updated",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="import_request",
        target_id=req.id,
        details={"fields": sorted(changes)},
    )
    db.commit()
    return request_out(db, req)


def open_request(db: Session, principal: Principal, request_id: uuid.UUID, meta: RequestMeta):
    req = _owned_request(db, principal, request_id, for_update=True)
    if req.status != ImportRequestStatus.DRAFT:
        raise AppError(409, "not_draft", "Only a draft can be opened.")
    req.status = ImportRequestStatus.OPEN
    req.opened_at = now()
    _record(db, principal, meta, "opened", req, f"Import request {req.reference} opened: {req.title}")
    db.commit()
    return request_out(db, req)


def close_request(db: Session, principal: Principal, request_id: uuid.UUID, status: str, reason, meta):
    req = _owned_request(db, principal, request_id, for_update=True)
    if req.status not in EDITABLE_REQUEST:
        raise AppError(409, "request_closed", "This request is already closed.")
    req.status = ImportRequestStatus(status)
    req.closed_at = now()
    req.close_reason = (reason or "").strip() or None
    word = "cancelled" if req.status == ImportRequestStatus.CANCELLED else "closed"
    _record(db, principal, meta, word, req, f"Import request {req.reference} {word}")
    db.commit()
    return request_out(db, req)


def count_requests(db: Session, company_id: uuid.UUID) -> dict[str, int]:
    rows = db.execute(
        select(ImportRequest.status, func.count())
        .where(ImportRequest.company_id == company_id)
        .group_by(ImportRequest.status)
    ).all()
    return {status.value: n for status, n in rows}


# ---------- orders ----------


def _owned_order(db: Session, principal: Principal, order_id: uuid.UUID, for_update=False) -> Order:
    stmt = select(Order).where(Order.id == order_id, Order.company_id == principal.company_id)
    order = db.scalar(stmt.with_for_update() if for_update else stmt)
    if order is None:
        raise not_found("Order")
    return order


def _to_minor(amount: Decimal | None) -> int | None:
    return None if amount is None else int((amount * 100).to_integral_value())


def order_out(db: Session, order: Order) -> OrderOut:
    request_ref = (
        db.scalar(select(ImportRequest.reference).where(ImportRequest.id == order.import_request_id))
        if order.import_request_id
        else None
    )
    shipment_ref = (
        db.scalar(select(Shipment.reference).where(Shipment.id == order.shipment_id))
        if order.shipment_id
        else None
    )
    return OrderOut(
        id=order.id,
        reference=order.reference,
        title=order.title,
        hs_code=order.hs_code,
        exporter_name=order.exporter_name,
        exporter_country=order.exporter_country,
        exporter_contact_email=order.exporter_contact_email,
        quantity=order.quantity,
        quantity_unit=order.quantity_unit,
        total_amount=None
        if order.total_amount_minor is None
        else (Decimal(order.total_amount_minor) / 100).quantize(Decimal("0.01")),
        currency=order.currency,
        incoterms=order.incoterms,
        payment_terms=order.payment_terms,
        proforma_number=order.proforma_number,
        port_of_loading=order.port_of_loading,
        port_of_discharge=order.port_of_discharge,
        order_date=order.order_date,
        notes=order.notes,
        status=order.status,
        confirmed_at=order.confirmed_at,
        completed_at=order.completed_at,
        cancelled_at=order.cancelled_at,
        cancel_reason=order.cancel_reason,
        created_at=order.created_at,
        updated_at=order.updated_at,
        import_request_id=order.import_request_id,
        import_request_reference=request_ref,
        shipment_id=order.shipment_id,
        shipment_reference=shipment_ref,
    )


def _apply_order_fields(order: Order, data: dict) -> None:
    if "total_amount" in data:
        order.total_amount_minor = _to_minor(data.pop("total_amount"))
    for key, value in data.items():
        setattr(order, key, value)
    if order.total_amount_minor is not None and not order.currency:
        raise AppError(422, "currency_required", "Choose the currency of the order amount.")


def list_orders(db: Session, principal: Principal, status: OrderStatus | None) -> list[OrderOut]:
    stmt = select(Order).where(Order.company_id == principal.company_id)
    if status:
        stmt = stmt.where(Order.status == status)
    return [order_out(db, o) for o in db.scalars(stmt.order_by(Order.created_at.desc()).limit(200))]


def get_order(db: Session, principal: Principal, order_id: uuid.UUID) -> OrderOut:
    return order_out(db, _owned_order(db, principal, order_id))


def create_order(db: Session, principal: Principal, body: CreateOrder, meta: RequestMeta) -> OrderOut:
    data = body.model_dump(exclude={"import_request_id", "title"}, exclude_none=True)
    req = None
    if body.import_request_id:
        req = _owned_request(db, principal, body.import_request_id, for_update=True)
        if req.status not in EDITABLE_REQUEST:
            raise AppError(409, "request_closed", f"Request {req.reference} is not open.")
        # Fill gaps from the request; what the importer typed for the order wins.
        for field in ("hs_code", "quantity", "quantity_unit", "incoterms", "port_of_discharge"):
            if data.get(field) is None and getattr(req, field) is not None:
                data[field] = getattr(req, field)
        if "exporter_country" not in data and req.preferred_origin_country:
            data["exporter_country"] = req.preferred_origin_country
    title = body.title or (req.title if req else None)
    if not title:
        raise AppError(422, "title_required", "Give the order a title, for example the product.")
    order = Order(
        company_id=principal.company_id,
        reference=shipment_service.next_reference(db, principal.company_id, "ORD"),
        import_request_id=req.id if req else None,
        title=title,
        status=OrderStatus.DRAFT,
        created_by_user_id=principal.user.id,
    )
    _apply_order_fields(order, data)
    db.add(order)
    db.flush()
    if req:
        req.status = ImportRequestStatus.ORDERED
        req.closed_at = now()
    source = f" from {req.reference}" if req else ""
    _record(db, principal, meta, "created", order, f"Order {order.reference} drafted{source}: {order.title}")
    db.commit()
    return order_out(db, order)


def update_order(db: Session, principal: Principal, order_id: uuid.UUID, body: UpdateOrder, meta) -> OrderOut:
    order = _owned_order(db, principal, order_id, for_update=True)
    if order.status not in ACTIVE_ORDER:
        raise AppError(409, "order_closed", "This order is finished and cannot be changed.")
    changes = body.model_dump(exclude_unset=True)
    if "title" in changes and not changes["title"]:
        raise AppError(422, "title_required", "An order needs a title.")
    _apply_order_fields(order, changes)
    audit.record(
        db,
        "order.updated",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="order",
        target_id=order.id,
        details={"fields": sorted(changes)},
    )
    db.commit()
    return order_out(db, order)


def _create_shipment(db: Session, principal: Principal, order: Order, estimated_arrival, meta) -> Shipment:
    parties = []
    if order.exporter_name:
        parties.append(
            PartyIn(
                role=PartyRole.EXPORTER, name=order.exporter_name, contact_email=order.exporter_contact_email
            )
        )
    shipment = shipment_service.create_shipment(
        db,
        principal,
        CreateShipmentRequest(
            title=order.title,
            hs_code=order.hs_code,
            origin_country=order.exporter_country,
            port_of_loading=order.port_of_loading,
            port_of_discharge=order.port_of_discharge,
            destination=order.port_of_discharge,
            incoterms=order.incoterms,
            estimated_arrival=estimated_arrival,
            parties=parties,
        ),
        meta,
    )
    shipment = shipment_service.get_owned(db, principal, shipment.id, for_update=True)
    order.shipment_id = shipment.id
    stamp = now()
    notes = {
        TimelineStage.REQUEST_CREATED: (
            f"From import request {db.get(ImportRequest, order.import_request_id).reference}"
            if order.import_request_id
            else None
        ),
        TimelineStage.EXPORTER_MATCHED: f"Exporter: {order.exporter_name}",
        TimelineStage.ORDER_CONFIRMED: f"Order {order.reference} confirmed",
    }
    for milestone in shipment.milestones:
        if milestone.stage not in notes:
            continue
        note = notes[milestone.stage]
        if milestone.stage == TimelineStage.REQUEST_CREATED and note is None:
            status, note = MilestoneStatus.NOT_APPLICABLE, "Ordered without an import request"
        else:
            status = MilestoneStatus.COMPLETED
        shipment_service._set_milestone(
            db,
            milestone,
            status,
            note=note,
            source=EventSource.USER,
            actor_user_id=principal.user.id,
            occurred_at=stamp,
        )
    return shipment


def confirm_order(db: Session, principal: Principal, order_id: uuid.UUID, create_shipment: bool, eta, meta):
    order = _owned_order(db, principal, order_id, for_update=True)
    if order.status != OrderStatus.DRAFT:
        raise AppError(409, "not_draft", "Only a draft order can be confirmed.")
    if not order.exporter_name:
        raise AppError(422, "exporter_required", "Add the exporter's name before confirming the order.")
    order.status = OrderStatus.CONFIRMED
    order.confirmed_at = now()
    if order.order_date is None:
        order.order_date = order.confirmed_at.date()
    shipment = _create_shipment(db, principal, order, eta, meta) if create_shipment else None
    extra = f"; shipment {shipment.reference} created" if shipment else ""
    _record(
        db,
        principal,
        meta,
        "confirmed",
        order,
        f"Order {order.reference} confirmed with {order.exporter_name}{extra}",
        shipment_id=shipment.id if shipment else None,
    )
    db.commit()
    return order_out(db, order)


def create_shipment_for_order(db: Session, principal: Principal, order_id: uuid.UUID, eta, meta) -> OrderOut:
    order = _owned_order(db, principal, order_id, for_update=True)
    if order.status != OrderStatus.CONFIRMED:
        raise AppError(409, "not_confirmed", "Confirm the order before creating its shipment.")
    if order.shipment_id:
        raise AppError(409, "shipment_exists", "This order already has a shipment.")
    shipment = _create_shipment(db, principal, order, eta, meta)
    _record(
        db,
        principal,
        meta,
        "shipment_created",
        order,
        f"Shipment {shipment.reference} created for order {order.reference}",
        shipment_id=shipment.id,
    )
    db.commit()
    return order_out(db, order)


def complete_order(db: Session, principal: Principal, order_id: uuid.UUID, meta) -> OrderOut:
    order = _owned_order(db, principal, order_id, for_update=True)
    if order.status != OrderStatus.CONFIRMED:
        raise AppError(409, "not_confirmed", "Only a confirmed order can be completed.")
    order.status = OrderStatus.COMPLETED
    order.completed_at = now()
    _record(db, principal, meta, "completed", order, f"Order {order.reference} completed", order.shipment_id)
    db.commit()
    return order_out(db, order)


def cancel_order(db: Session, principal: Principal, order_id: uuid.UUID, reason, meta) -> OrderOut:
    order = _owned_order(db, principal, order_id, for_update=True)
    if order.status not in ACTIVE_ORDER:
        raise AppError(409, "order_closed", "This order is already finished.")
    order.status = OrderStatus.CANCELLED
    order.cancelled_at = now()
    order.cancel_reason = (reason or "").strip() or None
    if order.import_request_id:
        req = db.get(ImportRequest, order.import_request_id)
        others = db.scalar(
            select(func.count())
            .select_from(Order)
            .where(Order.import_request_id == req.id, Order.id != order.id, Order.status.in_(ACTIVE_ORDER))
        )
        if req and req.status == ImportRequestStatus.ORDERED and not others:
            # The need is still there; the request goes back to open.
            req.status = ImportRequestStatus.OPEN
            req.closed_at = None
    _record(db, principal, meta, "cancelled", order, f"Order {order.reference} cancelled", order.shipment_id)
    db.commit()
    return order_out(db, order)
