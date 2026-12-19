import uuid
from typing import Annotated

from fastapi import APIRouter, File, Response, UploadFile, status

from app.core.deps import Client, CurrentUser, DbSession
from app.core.errors import AppError
from app.core.rate_limit import enforce
from app.core.security import clear_refresh_cookie
from app.models import User
from app.schemas.common import MessageOut
from app.schemas.notification import PreferenceOut, PreferencesIn
from app.schemas.user import (
    DeleteAccountIn,
    EmailChangeConfirmIn,
    EmailChangeIn,
    PhotoOut,
    ProfileUpdateIn,
    UserOut,
    photo_url,
)
from app.services import notification_service, user_service

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut)
async def get_profile(user: CurrentUser) -> UserOut:
    return UserOut.from_user(user)


@router.patch("/me", response_model=UserOut)
async def update_profile(
    data: ProfileUpdateIn, user: CurrentUser, db: DbSession, client: Client
) -> UserOut:
    user_service.update_profile(db, user, data, client.ip)
    await db.flush()
    return UserOut.from_user(user)


@router.post("/me/email", response_model=MessageOut)
async def start_email_change(
    data: EmailChangeIn, user: CurrentUser, db: DbSession, client: Client
) -> MessageOut:
    enforce("email_change", ["3/minute", "10/hour"], f"user:{user.id}")
    await user_service.start_email_change(db, user, data.new_email, data.password, client.ip)
    return MessageOut(message=f"We sent a 6-digit code to {data.new_email}.")


@router.post("/me/email/confirm", response_model=UserOut)
async def confirm_email_change(
    data: EmailChangeConfirmIn, user: CurrentUser, db: DbSession, client: Client
) -> UserOut:
    enforce("email_change_confirm", ["10/minute"], f"user:{user.id}")
    await user_service.confirm_email_change(db, user, data.new_email, data.code, client.ip)
    return UserOut.from_user(user)


@router.post("/me/photo", response_model=PhotoOut)
async def upload_photo(
    file: Annotated[UploadFile, File()], user: CurrentUser, db: DbSession, client: Client
) -> PhotoOut:
    enforce("photo_upload", ["10/minute"], f"user:{user.id}")
    await user_service.save_photo(db, user, file, client.ip)
    url = photo_url(user)
    if url is None:  # pragma: no cover - save_photo always sets a path
        raise AppError(500, "INTERNAL_ERROR", "The photo could not be saved.")
    return PhotoOut(photo_url=url)


@router.get("/{user_id}/photo", response_class=Response)
async def get_photo(user_id: uuid.UUID, _: CurrentUser, db: DbSession) -> Response:
    owner = await db.get(User, user_id)
    photo = await user_service.read_photo(owner) if owner is not None and owner.is_active else None
    if photo is None:
        raise AppError(404, "NOT_FOUND", "No profile photo.")
    data, media_type = photo
    return Response(
        data, media_type=media_type, headers={"Cache-Control": "private, max-age=86400"}
    )


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    data: DeleteAccountIn, user: CurrentUser, db: DbSession, client: Client
) -> Response:
    await user_service.deactivate(db, user, data.password, client.ip)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response


@router.get("/me/notification-preferences", response_model=list[PreferenceOut])
async def notification_preferences(user: CurrentUser, db: DbSession) -> list[PreferenceOut]:
    values = await notification_service.preferences(db, user)
    return [
        PreferenceOut(kind=k, label=notification_service.KINDS[k].label, email=v)
        for k, v in values.items()
    ]


@router.put("/me/notification-preferences", response_model=list[PreferenceOut])
async def set_notification_preferences(
    data: PreferencesIn, user: CurrentUser, db: DbSession
) -> list[PreferenceOut]:
    values = await notification_service.set_preferences(db, user, data.email)
    return [
        PreferenceOut(kind=k, label=notification_service.KINDS[k].label, email=v)
        for k, v in values.items()
    ]
