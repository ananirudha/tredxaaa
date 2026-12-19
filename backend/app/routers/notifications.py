import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from app.core.deps import CurrentUser, DbSession
from app.schemas.notification import NotificationOut, NotificationPage, UnreadCountOut
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=NotificationPage)
async def list_notifications(
    user: CurrentUser,
    db: DbSession,
    unread: bool | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> NotificationPage:
    rows, total = await notification_service.list_for(db, user, unread=unread, page=page, size=size)
    return NotificationPage(
        items=[NotificationOut.from_row(n) for n in rows],
        total=total,
        unread=await notification_service.unread_count(db, user),
        page=page,
        size=size,
    )


@router.get("/unread-count", response_model=UnreadCountOut)
async def unread_count(user: CurrentUser, db: DbSession) -> UnreadCountOut:
    return UnreadCountOut(unread=await notification_service.unread_count(db, user))


@router.post("/read-all", response_model=UnreadCountOut)
async def read_all(user: CurrentUser, db: DbSession) -> UnreadCountOut:
    await notification_service.mark_all_read(db, user)
    return UnreadCountOut(unread=0)


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def read_one(notification_id: uuid.UUID, user: CurrentUser, db: DbSession) -> NotificationOut:
    return NotificationOut.from_row(await notification_service.mark_read(db, user, notification_id))
