"""Importer discovery for exporters, deterministic buyer matching, and the exporter Overview.

An importer's interests are derived from its own (non-cancelled) import requests and shown
only as product categories and 4-digit HS headings: titles, quantities and references stay
private. Matching compares the exporter's active products with those requests; an importer
with no overlapping product, HS code or keyword is never suggested.
"""

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import Select, and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import VERIFIED_BUSINESS_STATUSES
from app.core.errors import AppError
from app.models import (
    AccountStatus,
    BusinessApplication,
    DocumentParty,
    DocumentShare,
    DocumentVerification,
    ExporterLinkStatus,
    ExporterProduct,
    ImportRequest,
    ImportRequestExporter,
    ImportRequestStatus,
    ProductStatus,
    Role,
    ShareStatus,
    Shipment,
    ShipmentEvent,
    ShipmentMilestone,
    TradeDocument,
    TradeRequest,
    TradeRequestStatus,
    User,
    VerificationResult,
)
from app.schemas.exporter import (
    AttentionItem,
    BuyerMatchOut,
    ExporterOverviewOut,
    ImporterOut,
    ImporterPage,
    MatchedProduct,
    OverviewStats,
)
from app.services import business_service, catalog, product_service

MAX_MATCHES = 20


def _importers() -> Select[User, BusinessApplication]:
    return (
        select(User, BusinessApplication)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .where(
            User.role == Role.IMPORTER,
            User.verification_status.in_(VERIFIED_BUSINESS_STATUSES),
            User.account_status == AccountStatus.ACTIVE,
        )
    )


def _pattern(text: str) -> str:
    return f"%{text.strip().replace('%', '').replace('_', '')}%"


@dataclass
class Signals:
    hs_codes: set[str] = field(default_factory=set)
    words: set[str] = field(default_factory=set)
    categories: set[str] = field(default_factory=set)
    origins: set[str] = field(default_factory=set)
    requests: list[tuple[str | None, str]] = field(default_factory=list)


async def _signals(db: AsyncSession, importer_ids: list[uuid.UUID]) -> dict[uuid.UUID, Signals]:
    out: dict[uuid.UUID, Signals] = {i: Signals() for i in importer_ids}
    if not importer_ids:
        return out
    rows = await db.execute(
        select(
            ImportRequest.importer_id,
            ImportRequest.hs_code,
            ImportRequest.title,
            ImportRequest.origin_country,
        ).where(
            ImportRequest.importer_id.in_(importer_ids),
            ImportRequest.status != ImportRequestStatus.CANCELLED,
        )
    )
    for importer_id, hs_code, title, origin in rows:
        signals = out[importer_id]
        digits = re.sub(r"\D", "", hs_code or "")
        if len(digits) >= 4:
            signals.hs_codes.add(digits)
        signals.words |= catalog.tokens(title)
        found = catalog.category_for(hs_code, title)
        if found is not None and found.code != "OTHER":
            signals.categories.add(found.code)
        if origin:
            signals.origins.add(origin.strip().lower())
        signals.requests.append((digits or None, title or ""))
    return out


def _importer_out(
    user: User, application: BusinessApplication | None, signals: Signals
) -> ImporterOut:
    return ImporterOut(
        business=business_service.card(user, application),
        interests=sorted(catalog.BY_CODE[c].label for c in signals.categories),
        hs_headings=sorted({h[:4] for h in signals.hs_codes})[:8],
    )


async def _open_requests(
    db: AsyncSession, exporter_id: uuid.UUID, importer_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    if not importer_ids:
        return {}
    rows = await db.execute(
        select(TradeRequest.importer_id, TradeRequest.reference).where(
            TradeRequest.exporter_id == exporter_id,
            TradeRequest.importer_id.in_(importer_ids),
            TradeRequest.status == TradeRequestStatus.PENDING,
        )
    )
    return dict(rows.all())


def _category_condition(code: str) -> object:
    found = catalog.BY_CODE[code]
    clauses = [ImportRequest.title.ilike(f"%{k}%") for k in found.keywords]
    if found.chapters:
        clauses.append(
            func.substr(ImportRequest.hs_code, 1, 2).in_([f"{c:02d}" for c in found.chapters])
        )
    return or_(*clauses) if clauses else False


async def directory(
    db: AsyncSession,
    user: User,
    *,
    q: str | None,
    country: str | None,
    category: str | None,
    product: str | None,
    business_type: str | None,
    page: int,
    size: int,
) -> ImporterPage:
    product_service.require_exporter(user)
    stmt = _importers()
    if q and q.strip():
        stmt = stmt.where(
            or_(
                BusinessApplication.company_name.ilike(_pattern(q)),
                User.company_name.ilike(_pattern(q)),
            )
        )
    if country and country.strip():
        stmt = stmt.where(BusinessApplication.country.ilike(_pattern(country)))
    if business_type and business_type.strip():
        stmt = stmt.where(BusinessApplication.business_type.ilike(_pattern(business_type)))
    request_filters = []
    if category:
        found = catalog.category(category)
        if found is not None and found.code != "OTHER":
            request_filters.append(_category_condition(found.code))
    if product and product.strip():
        request_filters.append(
            or_(
                ImportRequest.title.ilike(_pattern(product)),
                ImportRequest.hs_code.ilike(_pattern(re.sub(r"[\s.]", "", product)) or "%"),
            )
        )
    if request_filters:
        stmt = stmt.where(
            exists().where(
                ImportRequest.importer_id == User.id,
                ImportRequest.status != ImportRequestStatus.CANCELLED,
                and_(*request_filters),  # type: ignore[arg-type]
            )
        )
    total = int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = (
        await db.execute(
            stmt.order_by(
                func.coalesce(BusinessApplication.company_name, User.company_name), User.id
            )
            .limit(size)
            .offset((page - 1) * size)
        )
    ).all()
    ids = [u.id for u, _ in rows]
    signals = await _signals(db, ids)
    open_requests = await _open_requests(db, user.id, ids)
    items = []
    for u, application in rows:
        item = _importer_out(u, application, signals[u.id])
        item.open_trade_request = open_requests.get(u.id)
        items.append(item)
    return ImporterPage(items=items, total=total, page=page, size=size)


async def importer_profile(db: AsyncSession, user: User, importer_id: uuid.UUID) -> ImporterOut:
    product_service.require_exporter(user)
    row = (await db.execute(_importers().where(User.id == importer_id))).first()
    if row is None:
        raise AppError(404, "NOT_FOUND", "Importer not found.")
    importer, application = row
    signals = await _signals(db, [importer.id])
    out = _importer_out(importer, application, signals[importer.id])
    out.open_trade_request = (await _open_requests(db, user.id, [importer.id])).get(importer.id)
    return out


def _pair_score(product: ExporterProduct, hs: str | None, title: str) -> tuple[int, str]:
    reason = ""
    score = 0
    product_hs = re.sub(r"\D", "", product.hs_code or "")
    if product_hs and hs:
        if len(product_hs) >= 6 and len(hs) >= 6 and product_hs[:6] == hs[:6]:
            score, reason = 50, f"imports under HS {hs[:6]}, the same code as your {product.name}"
        elif product_hs[:4] == hs[:4]:
            score, reason = 40, f"imports under HS heading {hs[:4]}, matching your {product.name}"
        elif product_hs[:2] == hs[:2]:
            score, reason = 20, f"imports goods in HS chapter {hs[:2]}, like your {product.name}"
    shared = catalog.tokens(product.name) & catalog.tokens(title)
    if shared and score < 30:
        word = sorted(shared)[0]
        score, reason = 30, f"has asked for {word}, which matches your {product.name}"
    found = catalog.category_for(hs, title)
    if found is not None and found.code == product.category and score < 20:
        score, reason = 20, f"imports {found.label.lower()}, the category of your {product.name}"
    return score, reason


async def buyer_matches(db: AsyncSession, user: User) -> list[BuyerMatchOut]:
    product_service.require_exporter(user)
    products = list(
        await db.scalars(
            select(ExporterProduct).where(
                ExporterProduct.exporter_id == user.id,
                ExporterProduct.status == ProductStatus.ACTIVE,
            )
        )
    )
    if not products:
        return []
    candidates = (
        await db.execute(
            _importers().where(
                exists().where(
                    ImportRequest.importer_id == User.id,
                    ImportRequest.status != ImportRequestStatus.CANCELLED,
                )
            )
        )
    ).all()
    if not candidates:
        return []
    ids = [u.id for u, _ in candidates]
    signals = await _signals(db, ids)
    origins = {p.origin_country.strip().lower() for p in products} | {
        (await business_service.country_of(db, user.id) or "").strip().lower()
    }
    origins.discard("")
    matches: list[BuyerMatchOut] = []
    for importer, application in candidates:
        signal = signals[importer.id]
        best: dict[uuid.UUID, tuple[int, str]] = {}
        for product in products:
            for hs, title in signal.requests:
                score, reason = _pair_score(product, hs, title)
                if score > best.get(product.id, (0, ""))[0]:
                    best[product.id] = (score, reason)
        matched = [(p, best[p.id]) for p in products if p.id in best and best[p.id][0] >= 20]
        if not matched:
            continue
        matched.sort(key=lambda item: -item[1][0])
        score = matched[0][1][0] + min(15, 5 * (len(matched) - 1))
        reasons = [f"This importer {matched[0][1][1]}."]
        if len(matched) > 1:
            reasons.append(f"{len(matched)} of your active products are relevant to its requests.")
        common = sorted(signal.origins & origins)
        if common:
            score += 15
            reasons.append(f"It has sourced goods from {common[0].title()} before.")
        matches.append(
            BuyerMatchOut(
                importer=_importer_out(importer, application, signal),
                score=min(score, 100),
                reasons=reasons,
                matched_products=[MatchedProduct(id=p.id, name=p.name) for p, _ in matched[:5]],
            )
        )
    matches.sort(key=lambda m: (-m.score, m.importer.business.company.lower()))
    open_requests = await _open_requests(db, user.id, [m.importer.business.id for m in matches])
    for m in matches:
        m.importer.open_trade_request = open_requests.get(m.importer.business.id)
    return matches[:MAX_MATCHES]


# ---- overview ---------------------------------------------------------------------------------


async def overview(db: AsyncSession, user: User) -> ExporterOverviewOut:
    product_service.require_exporter(user)
    confirmed = (
        select(ImportRequest.id, ImportRequest.status)
        .join(ImportRequestExporter, ImportRequestExporter.import_request_id == ImportRequest.id)
        .where(
            ImportRequestExporter.exporter_id == user.id,
            ImportRequestExporter.status == ExporterLinkStatus.CONFIRMED,
            ImportRequest.status != ImportRequestStatus.CANCELLED,
        )
        .subquery()
    )
    confirmed_count = int(await db.scalar(select(func.count()).select_from(confirmed)) or 0)
    delivered = exists().where(
        ShipmentEvent.shipment_id == Shipment.id,
        ShipmentEvent.milestone == ShipmentMilestone.DELIVERED,
    )
    completed = int(
        await db.scalar(
            select(func.count())
            .select_from(confirmed)
            .outerjoin(Shipment, Shipment.import_request_id == confirmed.c.id)
            .where(or_(confirmed.c.status == ImportRequestStatus.COMPLETED, delivered))
        )
        or 0
    )
    in_transit = int(
        await db.scalar(
            select(func.count())
            .select_from(confirmed)
            .join(Shipment, Shipment.import_request_id == confirmed.c.id)
            .where(
                Shipment.atd.is_not(None),
                Shipment.ata.is_(None),
                confirmed.c.status != ImportRequestStatus.COMPLETED,
                ~delivered,
            )
        )
        or 0
    )
    pending = int(
        await db.scalar(
            select(func.count()).where(
                TradeRequest.exporter_id == user.id,
                TradeRequest.status == TradeRequestStatus.PENDING,
            )
        )
        or 0
    )
    products = int(
        await db.scalar(
            select(func.count()).where(
                ExporterProduct.exporter_id == user.id,
                ExporterProduct.status == ProductStatus.ACTIVE,
            )
        )
        or 0
    )
    matches = await buyer_matches(db, user)
    return ExporterOverviewOut(
        stats=OverviewStats(
            confirmed_orders=confirmed_count,
            orders_in_transit=in_transit,
            completed_orders=completed,
            pending_trade_requests=pending,
            buyer_matches=len(matches),
            total_products=products,
        ),
        matches=matches[:3],
        attention=await _attention(db, user),
    )


async def _attention(db: AsyncSession, user: User) -> list[AttentionItem]:
    from app.services import renewal_service  # avoids an import cycle at module load

    items: list[AttentionItem] = []
    links = int(
        await db.scalar(
            select(func.count())
            .select_from(ImportRequestExporter)
            .join(ImportRequest, ImportRequest.id == ImportRequestExporter.import_request_id)
            .where(
                ImportRequestExporter.exporter_id == user.id,
                ImportRequestExporter.status == ExporterLinkStatus.PENDING_CONFIRMATION,
                ImportRequest.status != ImportRequestStatus.CANCELLED,
            )
        )
        or 0
    )
    if links:
        items.append(
            AttentionItem(
                priority="high",
                title=f"Answer {links} buyer request{'s' if links != 1 else ''}",
                detail="Importers named you as the exporter on their import requests.",
                page="BuyerRequests",
            )
        )
    latest = (
        select(DocumentVerification.status)
        .where(DocumentVerification.version_id == TradeDocument.current_version_id)
        .order_by(DocumentVerification.recorded_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    discrepancies = int(
        await db.scalar(
            select(func.count()).where(
                TradeDocument.owner_id == user.id,
                TradeDocument.party == DocumentParty.EXPORTER,
                TradeDocument.removed_at.is_(None),
                latest == VerificationResult.ISSUES_FOUND,
            )
        )
        or 0
    )
    if discrepancies:
        items.append(
            AttentionItem(
                priority="high",
                title="Resolve document discrepancies",
                detail=f"{discrepancies} document{'s' if discrepancies != 1 else ''} with "
                "findings from the last AI Check.",
                page="Documents",
            )
        )
    unread = int(
        await db.scalar(
            select(func.count()).where(
                DocumentShare.recipient_id == user.id,
                DocumentShare.status == ShareStatus.SHARED,
            )
        )
        or 0
    )
    if unread:
        items.append(
            AttentionItem(
                priority="medium",
                title=f"{unread} shared document{'s' if unread != 1 else ''} not opened yet",
                detail="Received from your importers in Share Documents.",
                page="Documents",
            )
        )
    for document in await renewal_service.expiring_documents(db, user):
        items.append(
            AttentionItem(
                priority="high" if document.status == "EXPIRED" else "medium",
                title=f"Renew your {document.label}",
                detail=document.status_label,
                page="Renewal",
            )
        )
    return items[:4]
