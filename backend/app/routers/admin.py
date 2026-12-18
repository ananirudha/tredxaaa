import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.core.deps import Client, DbSession, require_roles
from app.models import User
from app.schemas.user import AdminListQuery, AdminUserOut, AdminUserPage, RejectIn
from app.services import admin_service, user_service

router = APIRouter(prefix="/admin", tags=["admin"])

Admin = Annotated[User, Depends(require_roles("Administrator"))]


@router.get("/users", response_model=AdminUserPage)
async def list_users(
    _: Admin, db: DbSession, query: Annotated[AdminListQuery, Query()]
) -> AdminUserPage:
    users, total = await user_service.list_users(db, query)
    return AdminUserPage(
        items=[AdminUserOut.from_user(u) for u in users],
        total=total,
        page=query.page,
        size=query.size,
    )


@router.post("/users/{user_id}/approve", response_model=AdminUserOut)
async def approve(user_id: uuid.UUID, admin: Admin, db: DbSession, client: Client) -> AdminUserOut:
    return AdminUserOut.from_user(await admin_service.approve(db, admin, user_id, client.ip))


@router.post("/users/{user_id}/reject", response_model=AdminUserOut)
async def reject(
    user_id: uuid.UUID, data: RejectIn, admin: Admin, db: DbSession, client: Client
) -> AdminUserOut:
    user = await admin_service.reject(db, admin, user_id, data.reason, client.ip)
    return AdminUserOut.from_user(user)
