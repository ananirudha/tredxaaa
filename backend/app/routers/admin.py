import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.core.deps import Client, DbSession, require_roles
from app.core.errors import AppError
from app.core.responses import attachment
from app.models import User
from app.schemas.application import AdminApplicationOut, parse_document_kind
from app.schemas.user import AdminListQuery, AdminUserOut, AdminUserPage, RejectIn
from app.services import admin_service, user_service

router = APIRouter(prefix="/admin", tags=["admin"])

Admin = Annotated[User, Depends(require_roles("Administrator"))]


@router.get("/users", response_model=AdminUserPage)
async def list_users(
    _: Admin, db: DbSession, query: Annotated[AdminListQuery, Query()]
) -> AdminUserPage:
    rows, total = await user_service.list_users(db, query)
    return AdminUserPage(
        items=[AdminUserOut.from_user(user, status, ref) for user, status, ref in rows],
        total=total,
        page=query.page,
        size=query.size,
    )


@router.post("/users/{user_id}/approve", response_model=AdminUserOut)
async def approve(user_id: uuid.UUID, admin: Admin, db: DbSession, client: Client) -> AdminUserOut:
    user = await admin_service.approve(db, admin, user_id, client.ip)
    return AdminUserOut.from_user(user, *await admin_service.application_summary(db, user.id))


@router.post("/users/{user_id}/reject", response_model=AdminUserOut)
async def reject(
    user_id: uuid.UUID, data: RejectIn, admin: Admin, db: DbSession, client: Client
) -> AdminUserOut:
    user = await admin_service.reject(db, admin, user_id, data.reason, client.ip)
    return AdminUserOut.from_user(user, *await admin_service.application_summary(db, user.id))


@router.get("/users/{user_id}/application", response_model=AdminApplicationOut)
async def get_application(user_id: uuid.UUID, _: Admin, db: DbSession) -> AdminApplicationOut:
    return await admin_service.get_application(db, user_id)


@router.get("/users/{user_id}/application/documents/{kind}", response_class=Response)
async def download_document(
    user_id: uuid.UUID, kind: str, admin: Admin, db: DbSession, client: Client
) -> Response:
    document_kind = parse_document_kind(kind)
    if document_kind is None:
        raise AppError(404, "NOT_FOUND", "Unknown document type.")
    stored = await admin_service.read_document(db, admin, user_id, document_kind, client.ip)
    return attachment(stored.data, stored.content_type, stored.filename)
