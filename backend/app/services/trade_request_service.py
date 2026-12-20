"""Trade requests: an exporter proposes products, quantities and prices to an importer.

PENDING -> ACCEPTED | REJECTED (the importer, once) or CANCELLED (the exporter). The row is
locked for every decision, so two simultaneous decisions can't both succeed. Accepting creates
the confirmed order: an import request owned by the importer with the exporter already
confirmed, which is what Shipment Tracking, C&F, Messages and the Document Centers work on.
The negotiation conversation moves to that order unchanged.
"""

import uuid
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import VERIFIED_BUSINESS_STATUSES
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    Conversation,
    ExporterLinkStatus,
    ExporterProduct,
    ImportRequest,
    ImportRequestExporter,
    ImportRequestStatus,
    ProductStatus,
    Role,
    TradeRequest,
    TradeRequestItem,
    TradeRequestStatus,
    User,
)
from app.models.exporter import trade_request_reference_seq
from app.models.trade import import_request_reference_seq
from app.schemas.common import port_of_entry
from app.schemas.exporter import (
    LinkedOrderOut,
    PartyOut,
    TradeRequestIn,
    TradeRequestItemOut,
    TradeRequestOut,
)
from app.services import (
    activity_service,
    audit_service,
    business_service,
    catalog,
    messaging_service,
    notification_service,
    trade_service,
)

STATUS_LABELS = messaging_service.TRADE_REQUEST_STATUS_LABELS


def _not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "Trade request not found.")


def _num(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _products_text(names: list[str]) -> str:
    if len(names) <= 2:
        return " and ".join(names)
    return f"{names[0]}, {names[1]} and {len(names) - 2} more"


async def requests_out(
    db: AsyncSession, user: User, trades: list[TradeRequest]
) -> list[TradeRequestOut]:
    if not trades:
        return []
    ids = [t.id for t in trades]
    items: dict[uuid.UUID, list[TradeRequestItem]] = {}
    for item in await db.scalars(
        select(TradeRequestItem)
        .where(TradeRequestItem.trade_request_id.in_(ids))
        .order_by(TradeRequestItem.product_name)
    ):
        items.setdefault(item.trade_request_id, []).append(item)
    order_ids = {t.import_request_id for t in trades if t.import_request_id}
    orders = {
        r.id: r
        for r in (
            await db.scalars(select(ImportRequest).where(ImportRequest.id.in_(order_ids)))
            if order_ids
            else []
        )
    }
    conversations = dict(
        (
            await db.execute(
                select(Conversation.trade_request_id, Conversation.id).where(
                    Conversation.trade_request_id.in_(ids)
                )
            )
        ).all()
    )
    profiles = await business_service.cards(
        db, {t.exporter_id for t in trades} | {t.importer_id for t in trades}
    )
    out = []
    for t in trades:
        lines = items.get(t.id, [])
        total = sum((i.quantity * i.unit_price for i in lines), Decimal(0))
        order = orders.get(t.import_request_id) if t.import_request_id else None
        exporter, importer = profiles.get(t.exporter_id), profiles.get(t.importer_id)
        out.append(
            TradeRequestOut(
                id=t.id,
                reference=t.reference,
                status=t.status.value,
                status_label=STATUS_LABELS[t.status],
                exporter=PartyOut(
                    id=t.exporter_id,
                    company=t.exporter_company,
                    country=exporter.country if exporter else None,
                ),
                importer=PartyOut(
                    id=t.importer_id,
                    company=t.importer_company,
                    country=importer.country if importer else None,
                ),
                currency=t.currency,
                message=t.message,
                items=[
                    TradeRequestItemOut(
                        product_id=i.product_id,
                        product_name=i.product_name,
                        category_label=catalog.BY_CODE[i.category].label
                        if i.category in catalog.BY_CODE
                        else i.category,
                        hs_code=i.hs_code,
                        unit=i.unit,
                        quantity=_num(i.quantity),
                        unit_price=_money(i.unit_price),
                        line_total=_money(i.quantity * i.unit_price),
                    )
                    for i in lines
                ],
                total_value=_money(total),
                created_at=t.created_at,
                decided_at=t.decided_at,
                rejection_reason=t.rejection_reason,
                cancelled_at=t.cancelled_at,
                order=LinkedOrderOut(id=order.id, reference=order.reference, status=order.status)
                if order
                else None,
                conversation_id=conversations.get(t.id),
                can_cancel=t.status is TradeRequestStatus.PENDING and user.id == t.exporter_id,
                can_decide=t.status is TradeRequestStatus.PENDING and user.id == t.importer_id,
            )
        )
    return out


async def create(
    db: AsyncSession, user: User, data: TradeRequestIn, ip: str | None
) -> TradeRequest:
    if user.role is not Role.EXPORTER:
        raise AppError(403, "FORBIDDEN", "Only exporters send trade requests.")
    importer = await db.scalar(
        select(User).where(
            User.id == data.importer_id,
            User.role == Role.IMPORTER,
            User.verification_status.in_(VERIFIED_BUSINESS_STATUSES),
            User.account_status == AccountStatus.ACTIVE,
        )
    )
    if importer is None:
        raise AppError(404, "NOT_FOUND", "Importer not found.")
    products = {
        p.id: p
        for p in await db.scalars(
            select(ExporterProduct).where(
                ExporterProduct.id.in_([i.product_id for i in data.items]),
                ExporterProduct.exporter_id == user.id,
            )
        )
    }
    fields: dict[str, str] = {}
    for index, item in enumerate(data.items):
        product = products.get(item.product_id)
        if product is None or product.status is not ProductStatus.ACTIVE:
            fields[f"items.{index}.product_id"] = "Choose one of your active products."
        elif product.min_order_quantity is not None and item.quantity < product.min_order_quantity:
            fields[f"items.{index}.quantity"] = (
                f"The minimum order for {product.name} is "
                f"{_num(product.min_order_quantity)} {product.unit}."
            )
    if fields:
        raise AppError(422, "VALIDATION_ERROR", next(iter(fields.values())), fields)
    # Serialise proposals between this pair so a double click can't create two.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"trade-request:{user.id}:{importer.id}"},
    )
    duplicate = await db.scalar(
        select(TradeRequest.reference)
        .join(TradeRequestItem, TradeRequestItem.trade_request_id == TradeRequest.id)
        .where(
            TradeRequest.exporter_id == user.id,
            TradeRequest.importer_id == importer.id,
            TradeRequest.status == TradeRequestStatus.PENDING,
            TradeRequestItem.product_id.in_(list(products)),
        )
        .limit(1)
    )
    if duplicate is not None:
        raise AppError(
            409,
            "DUPLICATE_PROPOSAL",
            f"Trade request {duplicate} for this product is still awaiting the importer's "
            "decision. Cancel it or wait for the answer before proposing again.",
        )
    sequence = await db.scalar(select(trade_request_reference_seq.next_value()))
    trade = TradeRequest(
        reference=f"TRQ-{now_utc().year}-{int(sequence or 0):06d}",
        exporter_id=user.id,
        exporter_company=await trade_service.company_of(db, user),
        importer_id=importer.id,
        importer_company=await trade_service.company_of(db, importer),
        status=TradeRequestStatus.PENDING,
        currency=data.currency,
        message=data.message,
    )
    db.add(trade)
    await db.flush()
    for item in data.items:
        product = products[item.product_id]
        db.add(
            TradeRequestItem(
                trade_request_id=trade.id,
                product_id=product.id,
                product_name=product.name,
                category=product.category,
                hs_code=product.hs_code,
                unit=product.unit,
                quantity=item.quantity,
                unit_price=item.unit_price,
            )
        )
    await db.flush()
    names = _products_text([products[i.product_id].name for i in data.items])
    audit_service.record(
        db,
        "trade_request.created",
        actor_id=user.id,
        target_user_id=importer.id,
        ip=ip,
        entity_type="trade_request",
        entity_id=trade.id,
        details={"reference": trade.reference, "items": len(data.items)},
    )
    link = {"page": "TradeRequests", "id": str(trade.id)}
    await notification_service.notify(
        db,
        [importer.id],
        "trade_request_received",
        "New Trade Request Received",
        f"{trade.exporter_company} has sent you a trade request for {names}.",
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
        event_key="created",
    )
    activity_service.record(
        db,
        [user.id],
        "trade_request_sent",
        "Trade request sent",
        f"{names} proposed to {trade.importer_company}.",
        reference=trade.reference,
        status="Pending",
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
    )
    activity_service.record(
        db,
        [importer.id],
        "trade_request_received",
        "Trade request received",
        f"{trade.exporter_company} proposed {names}.",
        reference=trade.reference,
        status="Pending",
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
    )
    return trade


async def list_for(db: AsyncSession, user: User, status: str | None) -> list[TradeRequest]:
    if user.role is Role.EXPORTER:
        stmt = select(TradeRequest).where(TradeRequest.exporter_id == user.id)
    elif user.role is Role.IMPORTER:
        stmt = select(TradeRequest).where(TradeRequest.importer_id == user.id)
    else:
        raise AppError(403, "FORBIDDEN", "Trade requests are between exporters and importers.")
    if status and status.upper() in TradeRequestStatus.__members__:
        stmt = stmt.where(TradeRequest.status == TradeRequestStatus(status.upper()))
    return list(await db.scalars(stmt.order_by(TradeRequest.created_at.desc()).limit(500)))


async def get(
    db: AsyncSession,
    user: User,
    trade_id: uuid.UUID,
    *,
    as_role: Role | None = None,
    for_update: bool = False,
) -> TradeRequest:
    stmt = select(TradeRequest).where(TradeRequest.id == trade_id)
    if for_update:
        stmt = stmt.with_for_update()
    trade = await db.scalar(stmt)
    if trade is None:
        raise _not_found()
    is_exporter, is_importer = trade.exporter_id == user.id, trade.importer_id == user.id
    if as_role is Role.EXPORTER and not is_exporter:
        raise _not_found()
    if as_role is Role.IMPORTER and not is_importer:
        raise _not_found()
    if not (is_exporter or is_importer):
        raise _not_found()
    return trade


def _already_decided(trade: TradeRequest) -> AppError:
    return AppError(
        409,
        "ALREADY_DECIDED",
        f"This trade request is already {STATUS_LABELS[trade.status].lower()}.",
    )


async def cancel(db: AsyncSession, user: User, trade_id: uuid.UUID, ip: str | None) -> TradeRequest:
    trade = await get(db, user, trade_id, as_role=Role.EXPORTER, for_update=True)
    if trade.status is not TradeRequestStatus.PENDING:
        raise _already_decided(trade)
    trade.status = TradeRequestStatus.CANCELLED
    trade.cancelled_at = now_utc()
    audit_service.record(
        db,
        "trade_request.cancelled",
        actor_id=user.id,
        target_user_id=trade.importer_id,
        ip=ip,
        entity_type="trade_request",
        entity_id=trade.id,
        details={"reference": trade.reference},
    )
    link = {"page": "TradeRequests", "id": str(trade.id)}
    await notification_service.notify(
        db,
        [trade.importer_id],
        "trade_request_update",
        "Trade request withdrawn",
        f"{trade.exporter_company} withdrew trade request {trade.reference}.",
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
        event_key="cancelled",
    )
    activity_service.record(
        db,
        [trade.exporter_id, trade.importer_id],
        "trade_request_cancelled",
        "Trade request withdrawn",
        f"{trade.reference} was withdrawn by {trade.exporter_company}.",
        reference=trade.reference,
        status="Cancelled",
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
    )
    return trade


async def accept(
    db: AsyncSession, user: User, trade_id: uuid.UUID, port: str, ip: str | None
) -> TradeRequest:
    trade = await get(db, user, trade_id, as_role=Role.IMPORTER, for_update=True)
    if trade.status is not TradeRequestStatus.PENDING:
        raise _already_decided(trade)
    entry = port_of_entry(port)
    if entry is None:
        message = "Choose the port of entry for this order."
        raise AppError(422, "VALIDATION_ERROR", message, {"port_of_entry": message})
    exporter = await db.get(User, trade.exporter_id)
    if not business_service.is_verified(exporter) or exporter is None:
        raise AppError(
            409,
            "EXPORTER_UNAVAILABLE",
            "The exporter's account isn't active right now, so the order can't be confirmed.",
        )
    items = list(
        await db.scalars(
            select(TradeRequestItem)
            .where(TradeRequestItem.trade_request_id == trade.id)
            .order_by(TradeRequestItem.product_name)
        )
    )
    origin = await db.scalar(
        select(ExporterProduct.origin_country).where(ExporterProduct.id == items[0].product_id)
    )
    single = items[0] if len(items) == 1 else None
    sequence = await db.scalar(select(import_request_reference_seq.next_value()))
    now = now_utc()
    request = ImportRequest(
        reference=f"IR-{now.year}-{int(sequence or 0):06d}",
        importer_id=user.id,
        importer_company=trade.importer_company,
        title=_products_text([i.product_name for i in items])[:300],
        hs_code=next((i.hs_code for i in items if i.hs_code), None),
        quantity=single.quantity if single else None,
        unit=single.unit if single else None,
        origin_country=(origin or await business_service.country_of(db, exporter.id) or "-")[:100],
        port_of_entry=entry,
        exporter_name=trade.exporter_company,
        exporter_country=await business_service.country_of(db, exporter.id),
        status=ImportRequestStatus.OPEN,
    )
    db.add(request)
    await db.flush()
    db.add(
        ImportRequestExporter(
            import_request_id=request.id,
            exporter_id=exporter.id,
            exporter_company=trade.exporter_company,
            status=ExporterLinkStatus.CONFIRMED,
            requested_at=now,
            responded_at=now,
        )
    )
    trade.status = TradeRequestStatus.ACCEPTED
    trade.decided_at = now
    trade.decided_by = user.id
    trade.import_request_id = request.id
    await db.flush()
    await messaging_service.move_to_order(db, trade, request)
    audit_service.record(
        db,
        "trade_request.accepted",
        actor_id=user.id,
        target_user_id=exporter.id,
        ip=ip,
        entity_type="trade_request",
        entity_id=trade.id,
        details={"reference": trade.reference, "import_request": request.reference},
    )
    audit_service.record(
        db,
        "trade.import_request_created",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="import_request",
        entity_id=request.id,
        details={
            "reference": request.reference,
            "port": request.port_of_entry.value,
            "trade_request": trade.reference,
        },
    )
    trade_link = {"page": "TradeRequests", "id": str(trade.id)}
    order_link = {"page": "Documents", "id": str(request.id)}
    await notification_service.notify(
        db,
        [exporter.id],
        "trade_request_answered",
        "Trade Request Accepted",
        f"{trade.importer_company} accepted trade request {trade.reference}.",
        link=trade_link,
        entity_type="trade_request",
        entity_id=trade.id,
        event_key="accepted",
    )
    await notification_service.notify(
        db,
        [exporter.id],
        "order_confirmed",
        "New order confirmed",
        f"Order {request.reference} with {trade.importer_company} is confirmed. Upload its "
        "documents as they become available.",
        link=order_link,
        entity_type="import_request",
        entity_id=request.id,
        event_key="confirmed",
    )
    activity_service.record(
        db,
        [exporter.id, user.id],
        "trade_request_accepted",
        "Trade request accepted",
        f"{trade.importer_company} accepted {trade.reference}.",
        reference=trade.reference,
        status="Accepted",
        link=trade_link,
        entity_type="trade_request",
        entity_id=trade.id,
    )
    activity_service.record(
        db,
        [exporter.id, user.id],
        "order_confirmed",
        "New order confirmed",
        f"{request.title} · {trade.exporter_company} → {trade.importer_company}.",
        reference=request.reference,
        status="Confirmed",
        link=order_link,
        entity_type="import_request",
        entity_id=request.id,
    )
    return trade


async def reject(
    db: AsyncSession, user: User, trade_id: uuid.UUID, reason: str, ip: str | None
) -> TradeRequest:
    trade = await get(db, user, trade_id, as_role=Role.IMPORTER, for_update=True)
    if trade.status is not TradeRequestStatus.PENDING:
        raise _already_decided(trade)
    trade.status = TradeRequestStatus.REJECTED
    trade.decided_at = now_utc()
    trade.decided_by = user.id
    trade.rejection_reason = reason or None
    audit_service.record(
        db,
        "trade_request.rejected",
        actor_id=user.id,
        target_user_id=trade.exporter_id,
        ip=ip,
        entity_type="trade_request",
        entity_id=trade.id,
        details={"reference": trade.reference, "with_reason": bool(reason)},
    )
    link = {"page": "TradeRequests", "id": str(trade.id)}
    await notification_service.notify(
        db,
        [trade.exporter_id],
        "trade_request_answered",
        "Trade Request Rejected",
        f"{trade.importer_company} rejected trade request {trade.reference}"
        + (f": {reason}" if reason else "."),
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
        event_key="rejected",
    )
    activity_service.record(
        db,
        [trade.exporter_id, user.id],
        "trade_request_rejected",
        "Trade request rejected",
        f"{trade.importer_company} rejected {trade.reference}.",
        reference=trade.reference,
        status="Rejected",
        link=link,
        entity_type="trade_request",
        entity_id=trade.id,
    )
    return trade


async def pending_count(db: AsyncSession, user: User) -> int:
    return int(
        await db.scalar(
            select(func.count()).where(
                TradeRequest.importer_id == user.id,
                TradeRequest.status == TradeRequestStatus.PENDING,
            )
        )
        or 0
    )
