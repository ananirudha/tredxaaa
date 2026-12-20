"""The exporter's product catalogue, and product discovery for importers.

A product referenced by a trade request is never removed: "delete" archives it so the
request history stays readable; otherwise it is deleted with its image."""

import uuid
from decimal import Decimal

from fastapi import UploadFile
from sqlalchemy import Select, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import VERIFIED_BUSINESS_STATUSES
from app.core.errors import AppError
from app.core.security import now_utc
from app.db import after_commit
from app.models import (
    AccountStatus,
    ExporterProduct,
    ProductStatus,
    Role,
    TradeRequestItem,
    User,
)
from app.models.exporter import product_reference_seq
from app.schemas.exporter import (
    CategoryOut,
    ProductIn,
    ProductOut,
    ProductPage,
    PublicProductOut,
    Specification,
)
from app.services import activity_service, audit_service, business_service, catalog
from app.services.storage import get_storage
from app.services.uploads import read_file, store_upload

MAX_IMAGE_BYTES = 5 * 1024 * 1024
STATUS_LABELS = {
    ProductStatus.ACTIVE: "Active",
    ProductStatus.INACTIVE: "Inactive",
    ProductStatus.ARCHIVED: "Archived",
}


def _not_found() -> AppError:
    return AppError(404, "NOT_FOUND", "Product not found.")


def require_exporter(user: User) -> None:
    if user.role is not Role.EXPORTER:
        raise AppError(403, "FORBIDDEN", "Only exporters manage a product catalogue.")


def categories() -> list[CategoryOut]:
    return [CategoryOut(code=c.code, label=c.label) for c in catalog.CATEGORIES]


def _category_code(value: str) -> str:
    found = catalog.category(value)
    if found is None:
        message = "Choose a category from the list."
        raise AppError(422, "VALIDATION_ERROR", message, {"category": message})
    return found.code


def _num(value: Decimal | None) -> str | None:
    return None if value is None else format(value.normalize(), "f")


def _specs(product: ExporterProduct) -> list[Specification]:
    return [
        Specification(name=str(s["name"]), value=str(s["value"])) for s in product.specifications
    ]


def product_out(product: ExporterProduct, request_count: int = 0) -> ProductOut:
    return ProductOut(
        id=product.id,
        reference=product.reference,
        name=product.name,
        category=product.category,
        category_label=catalog.BY_CODE[product.category].label
        if product.category in catalog.BY_CODE
        else product.category,
        description=product.description,
        specifications=_specs(product),
        hs_code=product.hs_code,
        unit=product.unit,
        available_quantity=_num(product.available_quantity),
        unit_price=_num(product.unit_price),
        currency=product.currency,
        min_order_quantity=_num(product.min_order_quantity),
        origin_country=product.origin_country,
        has_image=product.image_key is not None,
        status=product.status.value,
        status_label=STATUS_LABELS[product.status],
        trade_request_count=request_count,
        created_at=product.created_at,
        updated_at=product.updated_at,
    )


async def _request_counts(db: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = await db.execute(
        select(TradeRequestItem.product_id, func.count())
        .where(TradeRequestItem.product_id.in_(ids))
        .group_by(TradeRequestItem.product_id)
    )
    return {pid: int(n) for pid, n in rows}


async def products_out(db: AsyncSession, products: list[ExporterProduct]) -> list[ProductOut]:
    counts = await _request_counts(db, [p.id for p in products])
    return [product_out(p, counts.get(p.id, 0)) for p in products]


def _apply(product: ExporterProduct, data: ProductIn) -> None:
    product.name = data.name
    product.category = _category_code(data.category)
    product.description = data.description
    product.specifications = [{"name": s.name, "value": s.value} for s in data.specifications]
    product.hs_code = data.hs_code
    product.unit = data.unit
    product.available_quantity = data.available_quantity
    product.unit_price = data.unit_price
    product.currency = data.currency
    product.min_order_quantity = data.min_order_quantity
    product.origin_country = data.origin_country


async def create(db: AsyncSession, user: User, data: ProductIn, ip: str | None) -> ExporterProduct:
    require_exporter(user)
    sequence = await db.scalar(select(product_reference_seq.next_value()))
    product = ExporterProduct(
        reference=f"PRD-{int(sequence or 0):06d}",
        exporter_id=user.id,
        status=ProductStatus.ACTIVE,
    )
    _apply(product, data)
    db.add(product)
    await db.flush()
    audit_service.record(
        db,
        "product.created",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="exporter_product",
        entity_id=product.id,
        details={"reference": product.reference, "category": product.category},
    )
    activity_service.record(
        db,
        [user.id],
        "product_added",
        "Product added",
        f"{product.name} was added to your catalogue.",
        reference=product.reference,
        status="Active",
        link={"page": "Products", "id": str(product.id)},
        entity_type="exporter_product",
        entity_id=product.id,
    )
    return product


async def own(
    db: AsyncSession, user: User, product_id: uuid.UUID, *, for_update: bool = False
) -> ExporterProduct:
    require_exporter(user)
    stmt = select(ExporterProduct).where(
        ExporterProduct.id == product_id,
        ExporterProduct.exporter_id == user.id,
        ExporterProduct.status != ProductStatus.ARCHIVED,
    )
    if for_update:
        stmt = stmt.with_for_update()
    product = await db.scalar(stmt)
    if product is None:
        raise _not_found()
    return product


async def list_own(
    db: AsyncSession, user: User, status: str | None, q: str | None
) -> list[ExporterProduct]:
    require_exporter(user)
    stmt = select(ExporterProduct).where(
        ExporterProduct.exporter_id == user.id,
        ExporterProduct.status != ProductStatus.ARCHIVED,
    )
    if status in ("ACTIVE", "INACTIVE"):
        stmt = stmt.where(ExporterProduct.status == ProductStatus(status))
    if q and q.strip():
        pattern = f"%{q.strip().replace('%', '').replace('_', '')}%"
        stmt = stmt.where(
            or_(
                ExporterProduct.name.ilike(pattern),
                ExporterProduct.reference.ilike(pattern),
                ExporterProduct.hs_code.ilike(pattern),
            )
        )
    return list(await db.scalars(stmt.order_by(ExporterProduct.updated_at.desc())))


def _changes(product: ExporterProduct, data: ProductIn) -> list[str]:
    changed = []
    if product.unit_price != data.unit_price or product.currency != data.currency:
        changed.append("price")
    if product.available_quantity != data.available_quantity:
        changed.append("available quantity")
    if product.name != data.name or product.description != data.description:
        changed.append("details")
    return changed


async def update(
    db: AsyncSession, user: User, product_id: uuid.UUID, data: ProductIn, ip: str | None
) -> ExporterProduct:
    product = await own(db, user, product_id, for_update=True)
    changed = _changes(product, data)
    _apply(product, data)
    product.updated_at = now_utc()
    audit_service.record(
        db,
        "product.updated",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="exporter_product",
        entity_id=product.id,
        details={"reference": product.reference},
    )
    activity_service.record(
        db,
        [user.id],
        "product_updated",
        "Product updated",
        f"{product.name}: {', '.join(changed) if changed else 'details'} updated.",
        reference=product.reference,
        status=STATUS_LABELS[product.status],
        link={"page": "Products", "id": str(product.id)},
        entity_type="exporter_product",
        entity_id=product.id,
    )
    return product


async def set_status(
    db: AsyncSession, user: User, product_id: uuid.UUID, status: str, ip: str | None
) -> ExporterProduct:
    product = await own(db, user, product_id, for_update=True)
    new = ProductStatus(status)
    if product.status is new:
        return product
    product.status = new
    product.updated_at = now_utc()
    audit_service.record(
        db,
        "product.status_changed",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="exporter_product",
        entity_id=product.id,
        details={"reference": product.reference, "status": new.value},
    )
    activity_service.record(
        db,
        [user.id],
        "product_updated",
        "Product activated" if new is ProductStatus.ACTIVE else "Product deactivated",
        f"{product.name} is now {STATUS_LABELS[new].lower()}.",
        reference=product.reference,
        status=STATUS_LABELS[new],
        link={"page": "Products", "id": str(product.id)},
        entity_type="exporter_product",
        entity_id=product.id,
    )
    return product


def _delete_file_later(db: AsyncSession, key: str | None) -> None:
    if key is None:
        return

    async def remove() -> None:
        await get_storage().delete(key)

    after_commit(db, remove)


async def remove(db: AsyncSession, user: User, product_id: uuid.UUID, ip: str | None) -> bool:
    """Returns True when the product was archived (it has trade history) instead of deleted."""
    product = await own(db, user, product_id, for_update=True)
    referenced = await db.scalar(
        select(func.count()).where(TradeRequestItem.product_id == product.id)
    )
    archived = bool(referenced)
    if archived:
        product.status = ProductStatus.ARCHIVED
        product.archived_at = now_utc()
    else:
        _delete_file_later(db, product.image_key)
        await db.execute(delete(ExporterProduct).where(ExporterProduct.id == product.id))
    audit_service.record(
        db,
        "product.archived" if archived else "product.deleted",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="exporter_product",
        entity_id=product.id,
        details={"reference": product.reference},
    )
    return archived


async def set_image(
    db: AsyncSession, user: User, product_id: uuid.UUID, upload: UploadFile, ip: str | None
) -> ExporterProduct:
    product = await own(db, user, product_id, for_update=True)
    stored = await store_upload(
        db, upload, key_prefix=f"products/{product.id}/image", max_bytes=MAX_IMAGE_BYTES
    )
    if stored.content_type not in ("image/jpeg", "image/png"):
        message = "Choose a JPG or PNG image."
        raise AppError(415, "UNSUPPORTED_IMAGE_TYPE", message, {"file": message})
    _delete_file_later(db, product.image_key)
    product.image_key = stored.key
    product.image_content_type = stored.content_type
    product.updated_at = now_utc()
    audit_service.record(
        db,
        "product.image_updated",
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="exporter_product",
        entity_id=product.id,
        details={"size": stored.size},
    )
    return product


async def image(db: AsyncSession, user: User, product_id: uuid.UUID) -> tuple[bytes, str]:
    """The owner always; other verified businesses only while the product is discoverable."""
    row = (
        await db.execute(
            select(ExporterProduct, User)
            .join(User, User.id == ExporterProduct.exporter_id)
            .where(ExporterProduct.id == product_id)
        )
    ).first()
    if row is None or row[0].image_key is None:
        raise _not_found()
    product, exporter = row
    visible = product.exporter_id == user.id or (
        product.status is ProductStatus.ACTIVE and business_service.is_verified(exporter)
    )
    if not visible or product.image_key is None:
        raise _not_found()
    return await read_file(product.image_key), product.image_content_type or "image/jpeg"


def _discoverable() -> Select[ExporterProduct, User]:
    return (
        select(ExporterProduct, User)
        .join(User, User.id == ExporterProduct.exporter_id)
        .where(
            ExporterProduct.status == ProductStatus.ACTIVE,
            User.role == Role.EXPORTER,
            User.verification_status.in_(VERIFIED_BUSINESS_STATUSES),
            User.account_status == AccountStatus.ACTIVE,
        )
    )


async def browse(
    db: AsyncSession,
    *,
    q: str | None,
    category: str | None,
    country: str | None,
    page: int,
    size: int,
) -> ProductPage:
    """Active products of verified, active exporters (for importers)."""
    stmt = _discoverable()
    if q and q.strip():
        pattern = f"%{q.strip().replace('%', '').replace('_', '')}%"
        stmt = stmt.where(
            or_(
                ExporterProduct.name.ilike(pattern),
                ExporterProduct.description.ilike(pattern),
                ExporterProduct.hs_code.ilike(pattern),
                User.company_name.ilike(pattern),
            )
        )
    if category:
        found = catalog.category(category)
        if found is not None:
            stmt = stmt.where(ExporterProduct.category == found.code)
    if country and country.strip():
        stmt = stmt.where(ExporterProduct.origin_country.ilike(country.strip()))
    total = int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = (
        await db.execute(
            stmt.order_by(ExporterProduct.updated_at.desc(), ExporterProduct.id)
            .limit(size)
            .offset((page - 1) * size)
        )
    ).all()
    profiles = await business_service.cards(db, {u.id for _, u in rows})
    items = []
    for product, exporter in rows:
        out = product_out(product)
        items.append(
            PublicProductOut(
                **out.model_dump(
                    exclude={
                        "status",
                        "status_label",
                        "trade_request_count",
                        "created_at",
                        "updated_at",
                    }
                ),
                exporter=profiles[exporter.id],
            )
        )
    return ProductPage(items=items, total=total, page=page, size=size)
