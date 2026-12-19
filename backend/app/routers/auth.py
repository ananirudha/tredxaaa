import uuid
from typing import Annotated

from fastapi import APIRouter, Cookie, Response, status

from app.config import get_settings
from app.core.deps import Client, CurrentUser, DbSession
from app.core.rate_limit import enforce
from app.core.security import (
    REFRESH_COOKIE,
    clear_refresh_cookie,
    hash_refresh_token,
    now_utc,
    set_refresh_cookie,
)
from app.schemas.auth import (
    ChangePasswordIn,
    EmailVerificationOut,
    ForgotPasswordIn,
    GoogleIn,
    GoogleTokenOut,
    LoginIn,
    LoginOtpIn,
    OtpRequiredOut,
    RegisterIn,
    ResetPasswordIn,
    SendOtpIn,
    TokenOut,
    VerifyEmailOtpIn,
)
from app.schemas.common import MessageOut
from app.schemas.notification import SessionOut
from app.schemas.user import UserOut
from app.services import auth_service, google_auth
from app.services.auth_service import OtpRequired, Session

router = APIRouter(prefix="/auth", tags=["auth"])

RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]

# Rate limits (slowapi storage). Keys are lower-cased.
OTP_SEND_LIMITS = ["3/minute", "10/hour"]


def _token_out(response: Response, session: Session) -> TokenOut:
    set_refresh_cookie(
        response,
        session.refresh_token,
        persistent=session.persistent,
        max_age=int((session.refresh_expires_at - now_utc()).total_seconds()),
    )
    return TokenOut(
        access_token=session.access_token,
        expires_in=session.expires_in,
        user=UserOut.from_user(session.user),
    )


def _login_out(response: Response, result: Session | OtpRequired) -> TokenOut | OtpRequiredOut:
    if isinstance(result, OtpRequired):
        return OtpRequiredOut(email=result.email)
    return _token_out(response, result)


@router.post("/email/send-otp", response_model=MessageOut)
async def send_email_otp(data: SendOtpIn, db: DbSession, client: Client) -> MessageOut:
    enforce("email_otp_send", OTP_SEND_LIMITS, data.email, f"ip:{client.ip}")
    await auth_service.send_registration_otp(db, data.email)
    return MessageOut(message="If the address can receive email, a 6-digit code is on its way.")


@router.post("/email/verify-otp", response_model=EmailVerificationOut)
async def verify_email_otp(
    data: VerifyEmailOtpIn, db: DbSession, client: Client
) -> EmailVerificationOut:
    enforce("email_otp_verify", ["10/minute"], f"{client.ip}:{data.email}")
    token = await auth_service.verify_registration_otp(db, data.email, data.code)
    return EmailVerificationOut(
        email_verification_token=token,
        expires_in=get_settings().EMAIL_VERIFICATION_TOKEN_MINUTES * 60,
    )


@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
async def register(data: RegisterIn, response: Response, db: DbSession, client: Client) -> TokenOut:
    enforce("register", ["5/minute", "20/hour"], f"ip:{client.ip}")
    return _token_out(response, await auth_service.register(db, data, client))


@router.post("/login", response_model=TokenOut | OtpRequiredOut)
async def login(
    data: LoginIn, response: Response, db: DbSession, client: Client
) -> TokenOut | OtpRequiredOut:
    enforce("login", ["5/minute"], f"{client.ip}:{data.email}")
    enforce("login_ip", ["30/minute"], f"ip:{client.ip}")
    return _login_out(response, await auth_service.login(db, data, client))


@router.post("/login/verify-otp", response_model=TokenOut)
async def login_verify_otp(
    data: LoginOtpIn, response: Response, db: DbSession, client: Client
) -> TokenOut:
    enforce("login_otp", ["5/minute"], f"{client.ip}:{data.email}")
    session = await auth_service.verify_login_otp(
        db, data.email, data.code, data.remember_me, client
    )
    return _token_out(response, session)


@router.post("/google", response_model=GoogleTokenOut | OtpRequiredOut)
async def google(
    data: GoogleIn, response: Response, db: DbSession, client: Client
) -> GoogleTokenOut | OtpRequiredOut:
    enforce("google", ["10/minute"], f"ip:{client.ip}")
    claims = await google_auth.verify(data.credential)
    result = await auth_service.google_login(
        db, claims, remember_me=data.remember_me, client=client
    )
    out = _login_out(response, result)
    if isinstance(out, OtpRequiredOut):
        return out
    return GoogleTokenOut(
        **out.model_dump(), name=out.user.name, email=out.user.email, role=out.user.role
    )


@router.post("/refresh", response_model=TokenOut)
async def refresh(
    response: Response, db: DbSession, client: Client, token: RefreshCookie = None
) -> TokenOut:
    enforce("refresh", ["30/minute"], f"ip:{client.ip}")
    return _token_out(response, await auth_service.refresh(db, token, client))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(db: DbSession, client: Client, token: RefreshCookie = None) -> Response:
    await auth_service.logout(db, token, client)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(user: CurrentUser, db: DbSession, client: Client) -> Response:
    await auth_service.logout_all(db, user, client)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_refresh_cookie(response)
    return response


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.from_user(user)


@router.post("/password/forgot", response_model=MessageOut)
async def forgot_password(data: ForgotPasswordIn, db: DbSession, client: Client) -> MessageOut:
    enforce("password_forgot", OTP_SEND_LIMITS, data.email, f"ip:{client.ip}")
    await auth_service.forgot_password(db, data.email, client)
    return MessageOut(message=auth_service.FORGOT_MESSAGE)


@router.post("/password/reset", response_model=MessageOut)
async def reset_password(data: ResetPasswordIn, db: DbSession, client: Client) -> MessageOut:
    enforce("password_reset", ["5/minute"], f"{client.ip}:{data.email}")
    await auth_service.reset_password(db, data.email, data.code, data.new_password, client)
    return MessageOut(message="Your password has been reset. You can now log in.")


@router.post("/password/change", response_model=UserOut)
async def change_password(
    data: ChangePasswordIn,
    user: CurrentUser,
    db: DbSession,
    client: Client,
    token: RefreshCookie = None,
) -> UserOut:
    enforce("password_change", ["5/minute"], f"user:{user.id}")
    await auth_service.change_password(
        db, user, data.current_password, data.new_password, current_refresh=token, client=client
    )
    return UserOut.from_user(user)


@router.get("/sessions", response_model=list[SessionOut])
async def sessions(
    user: CurrentUser, db: DbSession, token: RefreshCookie = None
) -> list[SessionOut]:
    """The caller's signed-in devices (one entry per refresh-token family)."""
    current_hash = hash_refresh_token(token) if token else None
    tokens = await auth_service.list_sessions(db, user)
    started = await auth_service.first_login_times(db, [t.family_id for t in tokens])
    current_family = None
    if current_hash:
        current_family = next((t.family_id for t in tokens if t.token_hash == current_hash), None)
    return [
        SessionOut.from_token(t, started.get(t.family_id), t.family_id == current_family)
        for t in tokens
    ]


@router.delete("/sessions/{family_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    family_id: uuid.UUID, user: CurrentUser, db: DbSession, client: Client
) -> Response:
    await auth_service.revoke_session(db, user, family_id, client)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
