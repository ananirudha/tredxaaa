"""Exporter workspace endpoints: overview and activity, product catalogue, importer
directory and buyer matches, trade requests (both sides), and the exporter Document Center
with AI Check. Every route requires an approved, active business account; the services
check the role and the relationship (anything not the caller's is 404)."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status

from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.schemas.exporter import (
    AcceptTradeRequestIn,
    ActivityOut,
    AiCheckIn,
    AiCheckRunOut,
    BuyerMatchOut,
    CategoryOut,
    DocumentPatchIn,
    ExporterDocumentListOut,
    ExporterDocumentOut,
    ExporterOverviewOut,
    ImporterOut,
    ImporterPage,
    OrderOut,
    ProductIn,
    ProductOut,
    ProductPage,
    ProductStatusIn,
    RejectTradeRequestIn,
    TradeRequestIn,
    TradeRequestOut,
)
from app.schemas.trade import VerificationOut
from app.services import (
    activity_service,
    directory_service,
    exporter_document_service,
    product_service,
    trade_request_service,
)

router = APIRouter(tags=["exporter"])
WRITE_LIMITS = ["60/minute"]
UPLOAD_LIMITS = ["20/minute"]


# ---- overview / activity ---------------------------------------------------------------------


@router.get("/exporter/overview", response_model=ExporterOverviewOut)
async def overview(user: VerifiedBusiness, db: DbSession) -> ExporterOverviewOut:
    return await directory_service.overview(db, user)


@router.get("/activities", response_model=list[ActivityOut])
async def activities(
    user: VerifiedBusiness, db: DbSession, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[ActivityOut]:
    """Recent trade activity of the signed-in business (exporter or importer)."""
    return await activity_service.recent(db, user, limit)


# ---- products ---------------------------------------------------------------------------------


@router.get("/product-categories", response_model=list[CategoryOut])
async def product_categories() -> list[CategoryOut]:
    return product_service.categories()


@router.get("/exporter/products", response_model=list[ProductOut])
async def list_products(
    user: VerifiedBusiness,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    q: str | None = None,
) -> list[ProductOut]:
    products = await product_service.list_own(db, user, status_filter, q)
    return await product_service.products_out(db, products)


@router.post("/exporter/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(
    data: ProductIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ProductOut:
    enforce("product_write", WRITE_LIMITS, str(user.id))
    product = await product_service.create(db, user, data, client.ip)
    return (await product_service.products_out(db, [product]))[0]


@router.get("/exporter/products/{product_id}", response_model=ProductOut)
async def get_product(product_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> ProductOut:
    product = await product_service.own(db, user, product_id)
    return (await product_service.products_out(db, [product]))[0]


@router.put("/exporter/products/{product_id}", response_model=ProductOut)
async def update_product(
    product_id: uuid.UUID, data: ProductIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ProductOut:
    enforce("product_write", WRITE_LIMITS, str(user.id))
    product = await product_service.update(db, user, product_id, data, client.ip)
    return (await product_service.products_out(db, [product]))[0]


@router.patch("/exporter/products/{product_id}/status", response_model=ProductOut)
async def product_status(
    product_id: uuid.UUID,
    data: ProductStatusIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ProductOut:
    enforce("product_write", WRITE_LIMITS, str(user.id))
    product = await product_service.set_status(db, user, product_id, data.status, client.ip)
    return (await product_service.products_out(db, [product]))[0]


@router.delete("/exporter/products/{product_id}")
async def delete_product(
    product_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> dict[str, bool]:
    """Deletes the product, or archives it when trade requests reference it."""
    enforce("product_write", WRITE_LIMITS, str(user.id))
    archived = await product_service.remove(db, user, product_id, client.ip)
    return {"deleted": True, "archived": archived}


@router.post("/exporter/products/{product_id}/image", response_model=ProductOut)
async def product_image_upload(
    product_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    file: Annotated[UploadFile, File()],
) -> ProductOut:
    enforce("product_upload", UPLOAD_LIMITS, str(user.id))
    product = await product_service.set_image(db, user, product_id, file, client.ip)
    return (await product_service.products_out(db, [product]))[0]


@router.get("/products/{product_id}/image", response_class=Response)
async def product_image(product_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> Response:
    data, content_type = await product_service.image(db, user, product_id)
    return Response(
        data, media_type=content_type, headers={"Cache-Control": "private, max-age=300"}
    )


@router.get("/products", response_model=ProductPage)
async def browse_products(
    user: VerifiedBusiness,
    db: DbSession,
    q: str | None = None,
    category: str | None = None,
    country: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 12,
) -> ProductPage:
    """Active products of verified exporters, for importers' Find Exporters."""
    return await product_service.browse(
        db, q=q, category=category, country=country, page=page, size=size
    )


# ---- importer directory / matching -------------------------------------------------------------


@router.get("/exporter/importers", response_model=ImporterPage)
async def importers(
    user: VerifiedBusiness,
    db: DbSession,
    q: str | None = None,
    country: str | None = None,
    category: str | None = None,
    product: str | None = None,
    business_type: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 10,
) -> ImporterPage:
    return await directory_service.directory(
        db,
        user,
        q=q,
        country=country,
        category=category,
        product=product,
        business_type=business_type,
        page=page,
        size=size,
    )


@router.get("/exporter/importers/{importer_id}", response_model=ImporterOut)
async def importer(importer_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> ImporterOut:
    return await directory_service.importer_profile(db, user, importer_id)


@router.get("/exporter/buyer-matches", response_model=list[BuyerMatchOut])
async def buyer_matches(user: VerifiedBusiness, db: DbSession) -> list[BuyerMatchOut]:
    return await directory_service.buyer_matches(db, user)


# ---- trade requests ----------------------------------------------------------------------------


@router.post(
    "/exporter/trade-requests", response_model=TradeRequestOut, status_code=status.HTTP_201_CREATED
)
async def send_trade_request(
    data: TradeRequestIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> TradeRequestOut:
    enforce("trade_request_write", ["20/minute"], str(user.id))
    trade = await trade_request_service.create(db, user, data, client.ip)
    return (await trade_request_service.requests_out(db, user, [trade]))[0]


@router.get("/exporter/trade-requests", response_model=list[TradeRequestOut])
async def exporter_trade_requests(
    user: VerifiedBusiness,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[TradeRequestOut]:
    product_service.require_exporter(user)
    trades = await trade_request_service.list_for(db, user, status_filter)
    return await trade_request_service.requests_out(db, user, trades)


@router.get("/exporter/trade-requests/{request_id}", response_model=TradeRequestOut)
async def exporter_trade_request(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> TradeRequestOut:
    trade = await trade_request_service.get(db, user, request_id, as_role=user.role)
    return (await trade_request_service.requests_out(db, user, [trade]))[0]


@router.patch("/exporter/trade-requests/{request_id}/cancel", response_model=TradeRequestOut)
async def cancel_trade_request(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> TradeRequestOut:
    trade = await trade_request_service.cancel(db, user, request_id, client.ip)
    return (await trade_request_service.requests_out(db, user, [trade]))[0]


@router.get("/importer/trade-requests", response_model=list[TradeRequestOut])
async def importer_trade_requests(
    user: VerifiedBusiness,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> list[TradeRequestOut]:
    if user.role.value != "IMPORTER":
        return []
    trades = await trade_request_service.list_for(db, user, status_filter)
    return await trade_request_service.requests_out(db, user, trades)


@router.get("/importer/trade-requests/{request_id}", response_model=TradeRequestOut)
async def importer_trade_request(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> TradeRequestOut:
    trade = await trade_request_service.get(db, user, request_id, as_role=user.role)
    return (await trade_request_service.requests_out(db, user, [trade]))[0]


@router.post("/importer/trade-requests/{request_id}/accept", response_model=TradeRequestOut)
async def accept_trade_request(
    request_id: uuid.UUID,
    data: AcceptTradeRequestIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> TradeRequestOut:
    trade = await trade_request_service.accept(db, user, request_id, data.port_of_entry, client.ip)
    return (await trade_request_service.requests_out(db, user, [trade]))[0]


@router.post("/importer/trade-requests/{request_id}/reject", response_model=TradeRequestOut)
async def reject_trade_request(
    request_id: uuid.UUID,
    data: RejectTradeRequestIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> TradeRequestOut:
    trade = await trade_request_service.reject(db, user, request_id, data.reason, client.ip)
    return (await trade_request_service.requests_out(db, user, [trade]))[0]


# ---- exporter Document Center ---------------------------------------------------------------


@router.get("/exporter/orders", response_model=list[OrderOut])
async def exporter_orders(user: VerifiedBusiness, db: DbSession) -> list[OrderOut]:
    return await exporter_document_service.orders(db, user)


@router.get("/exporter/documents", response_model=ExporterDocumentListOut)
async def exporter_documents(
    user: VerifiedBusiness,
    db: DbSession,
    import_request_id: uuid.UUID,
    category: str | None = None,
) -> ExporterDocumentListOut:
    """The selected order's documents; category TRANSACTION or SHIPMENT selects one tab."""
    return await exporter_document_service.document_list(db, user, import_request_id, category)


@router.post(
    "/exporter/documents/upload",
    response_model=ExporterDocumentOut,
    status_code=status.HTTP_201_CREATED,
)
async def exporter_upload(
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    import_request_id: Annotated[uuid.UUID, Form()],
    document_type: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    issuer: Annotated[str | None, Form()] = None,
    issue_date: Annotated[date | None, Form()] = None,
    expiry_date: Annotated[date | None, Form()] = None,
    replace_document_id: Annotated[uuid.UUID | None, Form()] = None,
) -> ExporterDocumentOut:
    enforce("trade_upload", UPLOAD_LIMITS, str(user.id))
    document = await exporter_document_service.upload(
        db,
        user,
        request_id=import_request_id,
        document_type=document_type,
        issuer=issuer,
        issue_date=issue_date,
        expiry_date=expiry_date,
        replace_document_id=replace_document_id,
        file=file,
        ip=client.ip,
    )
    return await exporter_document_service.document_out(db, user, document)


@router.post(
    "/exporter/documents/ai-check",
    response_model=AiCheckRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ai_check(
    data: AiCheckIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> AiCheckRunOut:
    enforce("ai_check", ["10/minute"], str(user.id))
    run = await exporter_document_service.start_check(db, user, data, client.ip)
    return exporter_document_service.run_out(run)


@router.get("/exporter/documents/ai-check", response_model=list[AiCheckRunOut])
async def ai_check_history(
    import_request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> list[AiCheckRunOut]:
    return await exporter_document_service.list_runs(db, user, import_request_id)


@router.get("/exporter/documents/ai-check/{run_id}", response_model=AiCheckRunOut)
async def ai_check_run(run_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> AiCheckRunOut:
    return await exporter_document_service.get_run(db, user, run_id)


@router.get("/exporter/documents/{document_id}", response_model=ExporterDocumentOut)
async def exporter_document(
    document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> ExporterDocumentOut:
    document = await exporter_document_service.own_document(db, user, document_id)
    return await exporter_document_service.document_out(db, user, document)


@router.get("/exporter/documents/{document_id}/download", response_class=Response)
async def exporter_download(
    document_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    version_id: uuid.UUID | None = None,
) -> Response:
    data, version = await exporter_document_service.download(
        db, user, document_id, version_id, client.ip
    )
    return attachment(data, version.content_type, version.original_filename)


@router.patch("/exporter/documents/{document_id}", response_model=ExporterDocumentOut)
async def exporter_patch(
    document_id: uuid.UUID,
    data: DocumentPatchIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> ExporterDocumentOut:
    document = await exporter_document_service.patch(db, user, document_id, data, client.ip)
    return await exporter_document_service.document_out(db, user, document)


@router.delete("/exporter/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def exporter_remove(
    document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    await exporter_document_service.remove(db, user, document_id, client.ip)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/exporter/documents/{document_id}/verification", response_model=list[VerificationOut])
async def exporter_verification(
    document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> list[VerificationOut]:
    return await exporter_document_service.verification_history(db, user, document_id)
