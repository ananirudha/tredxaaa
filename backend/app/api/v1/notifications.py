import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.deps import DbSession, Principal, require
from app.core.pagination import Page, clamp_limit
from app.core.permissions import Permission
from app.schemas.notifications import MarkedRead, NotificationOut, SearchResponse, UnreadCount
from app.services import notifications as service
from app.services import search as search_service

router = APIRouter(tags=["notifications and search"])

# Notifications belong to the signed-in person, whatever their role.
Me = Annotated[Principal, Depends(require(Permission.PROFILE_MANAGE))]
Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]


@router.get("/notifications", response_model=Page[NotificationOut])
def list_notifications(
    principal: Me,
    db: DbSession,
    unread_only: bool = False,
    cursor: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=100),
):
    """Your notifications in the current company, newest first."""
    return service.list_notifications(
        db, principal, unread_only=unread_only, limit=clamp_limit(limit), cursor=cursor
    )


@router.get("/notifications/unread-count", response_model=UnreadCount)
def unread_count(principal: Me, db: DbSession) -> UnreadCount:
    return UnreadCount(unread=service.unread_count(db, principal))


@router.post("/notifications/read-all", response_model=MarkedRead)
def read_all(principal: Me, db: DbSession) -> MarkedRead:
    return MarkedRead(marked=service.mark_all_read(db, principal))


@router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def read_one(notification_id: uuid.UUID, principal: Me, db: DbSession):
    return service.mark_read(db, principal, notification_id)


@router.get("/search", response_model=SearchResponse)
def search(principal: Reader, db: DbSession, q: str = Query(min_length=2, max_length=100)) -> SearchResponse:
    """Find shipments, orders, import requests, documents and clearances by reference or name."""
    return search_service.search(db, principal, q)
