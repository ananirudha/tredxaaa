from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.deps import DbSession, Principal, require
from app.core.permissions import Permission
from app.schemas.dashboard import DashboardSummary
from app.services import dashboard as dashboard_service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]


@router.get("/summary", response_model=DashboardSummary)
def dashboard_summary(principal: Reader, db: DbSession) -> DashboardSummary:
    """Overview numbers, the priority shipment and the items that need action, for your company only."""
    return dashboard_service.summary(db, principal)
