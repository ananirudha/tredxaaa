import structlog
from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from app.config import get_settings
from app.core.deps import DbSession

router = APIRouter(tags=["health"])
log = structlog.get_logger(__name__)


class HealthOut(BaseModel):
    status: str
    db: str
    version: str


@router.get("/health", response_model=HealthOut)
async def health(db: DbSession) -> HealthOut:
    try:
        await db.execute(text("SELECT 1"))
        db_state = "ok"
    except Exception as exc:
        log.warning("health_db_unavailable", error_type=type(exc).__name__)
        db_state = "unavailable"
    return HealthOut(
        status="ok" if db_state == "ok" else "degraded",
        db=db_state,
        version=get_settings().APP_VERSION,
    )
