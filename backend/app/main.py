import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.errors import install_error_handlers


def create_app() -> FastAPI:
    settings = get_settings()
    settings.signing_secret()  # Fail fast in production when JWT_SECRET is missing.
    logging.basicConfig(level=logging.INFO)

    app = FastAPI(
        title="Tradexa API",
        version="0.1.0",
        description="Importer workspace API. AI checks assist review; they are not customs decisions.",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
    )
    install_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
