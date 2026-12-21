"""FastAPI app factory."""

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import (
    BodySizeLimitMiddleware,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
    configure_logging,
)
from app.core.rate_limit import limiter
from app.db import engine
from app.routers import (
    admin,
    applications,
    assignments,
    auth,
    cnf,
    compliance,
    exporter,
    health,
    human_checks,
    integrations,
    messages,
    notifications,
    renewals,
    sharing,
    shipments,
    trade,
    users,
)
from app.services.ai.jobs import timeout_stale_jobs
from app.services.messaging_service import MAX_ATTACHMENT_BYTES
from app.services.periodic import periodic_checks
from app.services.product_service import MAX_IMAGE_BYTES


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    log = structlog.get_logger(__name__)
    if settings.STORAGE_BACKEND == "local":
        settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    log.info("startup", env=settings.ENV, storage=settings.STORAGE_BACKEND)
    if settings.is_production and settings.PAYMENT_PROVIDER == "mock":
        log.warning(
            "MOCK_PAYMENTS_IN_PRODUCTION",
            message=(
                "PAYMENT_PROVIDER=mock: registration payments succeed without collecting money. "
                "Configure a real provider before accepting real applications."
            ),
        )
    stale = await timeout_stale_jobs()
    if stale:
        log.warning("ai_jobs_timed_out_at_startup", count=stale)
    checks: asyncio.Task[None] | None = None
    if settings.PERIODIC_CHECKS_ENABLED and settings.ENV != "test":
        checks = asyncio.create_task(periodic_checks(settings.PERIODIC_CHECK_SECONDS))
    yield
    if checks is not None:
        checks.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await checks
    await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()  # fails fast if required secrets are missing or short
    configure_logging(settings.LOG_LEVEL)

    docs = not settings.is_production or settings.ENABLE_API_DOCS
    app = FastAPI(
        title="Tradexa API",
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )
    app.state.limiter = limiter
    register_exception_handlers(app)

    for router in (
        health.router,
        auth.router,
        users.router,
        applications.router,
        admin.router,
        notifications.router,
        trade.router,
        assignments.router,
        shipments.router,
        messages.router,
        exporter.router,
        sharing.router,
        renewals.router,
        cnf.router,
        human_checks.router,
        integrations.router,
        compliance.router,
    ):
        app.include_router(router, prefix="/api")

    # Added last = runs first: request id wraps everything, so even 413s carry an id.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.frontend_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.MAX_BODY_BYTES,
        # Document uploads: the file limit plus room for the multipart envelope.
        overrides=[
            ("POST", "/api/applications/me/documents/", settings.MAX_DOCUMENT_BYTES + 64 * 1024),
            (
                "POST",
                re.compile(
                    r"/api/(import-requests/[^/]+/documents|assignments/[^/]+/clearance-documents)$"
                ),
                settings.MAX_TRADE_DOCUMENT_BYTES + 64 * 1024,
            ),
            (
                "POST",
                re.compile(r"/api/conversations/[^/]+/attachments$"),
                MAX_ATTACHMENT_BYTES + 64 * 1024,
            ),
            (
                "POST",
                re.compile(r"/api/human-check-assignments/[^/]+/returns$"),
                settings.MAX_TRADE_DOCUMENT_BYTES + 64 * 1024,
            ),
            (
                "POST",
                re.compile(r"/api/exporter/documents/upload$"),
                settings.MAX_TRADE_DOCUMENT_BYTES + 64 * 1024,
            ),
            (
                "POST",
                re.compile(r"/api/exporter/products/[^/]+/image$"),
                MAX_IMAGE_BYTES + 64 * 1024,
            ),
            (
                "POST",
                re.compile(r"/api/renewals/[^/]+/documents$"),
                settings.MAX_DOCUMENT_BYTES + 64 * 1024,
            ),
        ],
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.is_production)
    app.add_middleware(RequestContextMiddleware)
    return app


app = create_app()
