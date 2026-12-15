"""The importer's saved exporters and C&F agents.

A company's list is its own: every query is scoped by company_id, and another company's entry is
reported as not found. Orders and clearances keep the names as typed, so usage is worked out by
matching names without regard to case. Entries are archived rather than deleted.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.models import (
    ClearanceCase,
    ClearanceStatus,
    Order,
    OrderStatus,
    PartnerKind,
    Shipment,
    TradePartner,
)
from app.schemas.partners import (
    CreatePartner,
    PartnerDetail,
    PartnerHistoryItem,
    PartnerOut,
    PartnerSuggestion,
    PartnerUsage,
    UpdatePartner,
)
from app.services import activity, audit

KIND_LABEL = {PartnerKind.EXPORTER: "exporter", PartnerKind.CNF_AGENT: "C&F agent"}
AGENT_ONLY = ("license_number", "customs_stations")


def now() -> datetime:
    return datetime.now(UTC)


def _key(name: str) -> str:
    return " ".join(name.split()).lower()


def _record(db, principal, meta, action, partner: TradePartner, description: str) -> None:
    audit.record(
        db,
        f"partner.{action}",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="partner",
        target_id=partner.id,
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type=f"partner.{action}",
        description=description,
        principal=principal,
        target_type="partner",
        target_id=partner.id,
    )


def _owned(db: Session, principal: Principal, partner_id: uuid.UUID, for_update=False) -> TradePartner:
    stmt = select(TradePartner).where(
        TradePartner.id == partner_id, TradePartner.company_id == principal.company_id
    )
    partner = db.scalar(stmt.with_for_update() if for_update else stmt)
    if partner is None:
        raise not_found("Partner")
    return partner


def _order_usage(db: Session, company_id: uuid.UUID) -> dict[str, tuple[int, int, datetime]]:
    name = func.lower(func.trim(Order.exporter_name))
    rows = db.execute(
        select(
            name,
            func.count(),
            func.count(case((Order.status.in_([OrderStatus.DRAFT, OrderStatus.CONFIRMED]), 1))),
            func.max(Order.created_at),
        )
        .where(
            Order.company_id == company_id,
            Order.exporter_name.is_not(None),
            Order.status != OrderStatus.CANCELLED,
        )
        .group_by(name)
    )
    return {_key(r[0]): (r[1], r[2], r[3]) for r in rows if r[0]}


def _clearance_usage(db: Session, company_id: uuid.UUID) -> dict[str, tuple[int, int, datetime]]:
    name = func.lower(func.trim(ClearanceCase.agent_name))
    rows = db.execute(
        select(
            name,
            func.count(),
            func.count(case((ClearanceCase.status == ClearanceStatus.IN_PROGRESS, 1))),
            func.max(ClearanceCase.opened_at),
        )
        .where(ClearanceCase.company_id == company_id, ClearanceCase.status != ClearanceStatus.CANCELLED)
        .group_by(name)
    )
    return {_key(r[0]): (r[1], r[2], r[3]) for r in rows if r[0]}


def _usage(partner: TradePartner, orders: dict, clearances: dict) -> PartnerUsage:
    key = _key(partner.name)
    o = orders.get(key, (0, 0, None)) if partner.kind == PartnerKind.EXPORTER else (0, 0, None)
    c = clearances.get(key, (0, 0, None)) if partner.kind == PartnerKind.CNF_AGENT else (0, 0, None)
    last = max((d for d in (o[2], c[2]) if d is not None), default=None)
    return PartnerUsage(
        orders=o[0], active_orders=o[1], clearances=c[0], open_clearances=c[1], last_used_at=last
    )


def list_partners(
    db: Session, principal: Principal, kind: PartnerKind | None, include_archived: bool
) -> list[PartnerOut]:
    stmt = select(TradePartner).where(TradePartner.company_id == principal.company_id)
    if kind is not None:
        stmt = stmt.where(TradePartner.kind == kind)
    if not include_archived:
        stmt = stmt.where(TradePartner.archived_at.is_(None))
    partners = db.scalars(
        stmt.order_by(TradePartner.preferred.desc(), func.lower(TradePartner.name), TradePartner.id)
    ).all()
    orders = _order_usage(db, principal.company_id)
    clearances = _clearance_usage(db, principal.company_id)
    out = []
    for p in partners:
        item = PartnerOut.model_validate(p)
        item.usage = _usage(p, orders, clearances)
        out.append(item)
    return out


def _history(db: Session, principal: Principal, partner: TradePartner) -> list[PartnerHistoryItem]:
    key = _key(partner.name)
    items: list[PartnerHistoryItem] = []
    if partner.kind == PartnerKind.EXPORTER:
        rows = db.scalars(
            select(Order)
            .where(
                Order.company_id == principal.company_id,
                func.lower(func.trim(Order.exporter_name)) == key,
            )
            .order_by(Order.created_at.desc())
            .limit(10)
        )
        items = [
            PartnerHistoryItem(
                type="order", id=o.id, reference=o.reference, title=o.title, status=o.status, at=o.created_at
            )
            for o in rows
        ]
    else:
        rows = db.execute(
            select(ClearanceCase, Shipment.title)
            .join(Shipment, Shipment.id == ClearanceCase.shipment_id)
            .where(
                ClearanceCase.company_id == principal.company_id,
                func.lower(func.trim(ClearanceCase.agent_name)) == key,
            )
            .order_by(ClearanceCase.opened_at.desc())
            .limit(10)
        )
        items = [
            PartnerHistoryItem(
                type="clearance", id=c.id, reference=c.reference, title=title, status=c.status, at=c.opened_at
            )
            for c, title in rows
        ]
    return items


def get_partner(db: Session, principal: Principal, partner_id: uuid.UUID) -> PartnerDetail:
    partner = _owned(db, principal, partner_id)
    out = PartnerDetail.model_validate({**PartnerOut.model_validate(partner).model_dump(), "history": []})
    out.usage = _usage(
        partner, _order_usage(db, principal.company_id), _clearance_usage(db, principal.company_id)
    )
    out.history = _history(db, principal, partner)
    return out


def _clean(kind: PartnerKind, data: dict) -> dict:
    cleaned = {}
    for key, value in data.items():
        if key == "email" and value:
            value = str(value)
        if key == "name" and value:
            value = " ".join(value.split())
        if key in AGENT_ONLY and kind != PartnerKind.CNF_AGENT and value:
            raise AppError(422, "agent_only_field", "Licence and customs stations are for C&F agents only.")
        cleaned[key] = value if key == "preferred" else (value or None)
    return cleaned


def _duplicate(db: Session, principal: Principal, kind: PartnerKind, name: str, exclude=None) -> None:
    stmt = select(TradePartner.id).where(
        TradePartner.company_id == principal.company_id,
        TradePartner.kind == kind,
        TradePartner.archived_at.is_(None),
        func.lower(TradePartner.name) == _key(name),
    )
    if exclude is not None:
        stmt = stmt.where(TradePartner.id != exclude)
    if db.scalar(stmt) is not None:
        raise AppError(409, "partner_exists", f"You already have a {KIND_LABEL[kind]} saved under this name.")


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:  # two saves of the same name at once
        db.rollback()
        raise AppError(409, "partner_exists", "You already have a partner saved under this name.") from exc


def create_partner(
    db: Session, principal: Principal, body: CreatePartner, meta: RequestMeta
) -> PartnerDetail:
    data = _clean(body.kind, body.model_dump(exclude={"kind"}))
    data["preferred"] = bool(data.get("preferred"))
    _duplicate(db, principal, body.kind, data["name"])
    partner = TradePartner(
        company_id=principal.company_id, kind=body.kind, created_by_user_id=principal.user.id, **data
    )
    db.add(partner)
    db.flush()
    _record(db, principal, meta, "created", partner, f"Saved {KIND_LABEL[partner.kind]} {partner.name}")
    _commit(db)
    return get_partner(db, principal, partner.id)


def update_partner(
    db: Session, principal: Principal, partner_id: uuid.UUID, body: UpdatePartner, meta: RequestMeta
) -> PartnerDetail:
    partner = _owned(db, principal, partner_id, for_update=True)
    if partner.archived_at is not None:
        raise AppError(409, "partner_archived", "Restore this partner before editing it.")
    data = _clean(partner.kind, body.model_dump(exclude_unset=True))
    if "name" in data and not data["name"]:
        data.pop("name")
    if "preferred" in data and data["preferred"] is None:
        data.pop("preferred")
    if not data:
        raise AppError(409, "no_change", "Nothing to change.")
    if "name" in data:
        _duplicate(db, principal, partner.kind, data["name"], exclude=partner.id)
    for key, value in data.items():
        setattr(partner, key, value)
    _record(db, principal, meta, "updated", partner, f"Updated {KIND_LABEL[partner.kind]} {partner.name}")
    _commit(db)
    return get_partner(db, principal, partner.id)


def set_archived(
    db: Session, principal: Principal, partner_id: uuid.UUID, archived: bool, meta: RequestMeta
) -> PartnerDetail:
    partner = _owned(db, principal, partner_id, for_update=True)
    if (partner.archived_at is not None) == archived:
        raise AppError(
            409, "no_change", "This partner is already " + ("archived." if archived else "active.")
        )
    if not archived:
        _duplicate(db, principal, partner.kind, partner.name, exclude=partner.id)
    partner.archived_at = now() if archived else None
    if archived:
        partner.preferred = False
    action = "archived" if archived else "restored"
    _record(
        db,
        principal,
        meta,
        action,
        partner,
        f"{action.capitalize()} {KIND_LABEL[partner.kind]} {partner.name}",
    )
    _commit(db)
    return get_partner(db, principal, partner.id)


def suggestions(db: Session, principal: Principal, kind: PartnerKind) -> list[PartnerSuggestion]:
    """Names typed on orders or clearances that are not saved yet, most used first (up to 10)."""
    saved = {
        _key(n)
        for n in db.scalars(
            select(TradePartner.name).where(
                TradePartner.company_id == principal.company_id,
                TradePartner.kind == kind,
                TradePartner.archived_at.is_(None),
            )
        )
    }
    found: dict[str, PartnerSuggestion] = {}
    if kind == PartnerKind.EXPORTER:
        rows = db.scalars(
            select(Order)
            .where(
                Order.company_id == principal.company_id,
                Order.exporter_name.is_not(None),
                Order.status != OrderStatus.CANCELLED,
            )
            .order_by(Order.created_at.desc())
        )
        for o in rows:
            key = _key(o.exporter_name)
            if not key or key in saved:
                continue
            if key in found:
                found[key].times_used += 1
                continue
            found[key] = PartnerSuggestion(
                kind=kind,
                name=" ".join(o.exporter_name.split()),
                country=o.exporter_country,
                email=o.exporter_contact_email,
                times_used=1,
                last_used_at=o.created_at,
            )
    else:
        rows = db.scalars(
            select(ClearanceCase)
            .where(
                ClearanceCase.company_id == principal.company_id,
                ClearanceCase.status != ClearanceStatus.CANCELLED,
            )
            .order_by(ClearanceCase.opened_at.desc())
        )
        for c in rows:
            key = _key(c.agent_name)
            if not key or key in saved:
                continue
            if key in found:
                found[key].times_used += 1
                continue
            found[key] = PartnerSuggestion(
                kind=kind,
                name=" ".join(c.agent_name.split()),
                contact_name=c.agent_contact_name,
                email=c.agent_email,
                phone=c.agent_phone,
                license_number=c.agent_license_number,
                customs_stations=c.customs_station,
                times_used=1,
                last_used_at=c.opened_at,
            )
    return sorted(found.values(), key=lambda s: (-s.times_used, -s.last_used_at.timestamp()))[:10]
