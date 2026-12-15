from fastapi import APIRouter, Request, Response, status

from app.core.config import get_settings
from app.core.deps import CurrentPrincipal, DbSession, Meta
from app.core.errors import AppError
from app.models import Company
from app.schemas.auth import (
    AcceptInvitationRequest,
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LoginRequest,
    MessageResponse,
    RegisterRequest,
    ResetPasswordRequest,
    TokenResponse,
)
from app.services import audit
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE_PATH = "/api/v1/auth"
CSRF_HEADER = "x-requested-with"


def _require_app_header(request: Request) -> None:
    # Endpoints that read the refresh cookie must be called by our frontend, not by a cross-site form.
    if request.headers.get(CSRF_HEADER) != "tradexa":
        raise AppError(403, "csrf_check_failed", "Missing request header.")


def _set_refresh_cookie(response: Response, issued: auth_service.IssuedSession) -> None:
    settings = get_settings()
    max_age = (
        int((issued.refresh_expires_at - auth_service.now()).total_seconds()) if issued.persistent else None
    )
    response.set_cookie(
        settings.refresh_cookie_name,
        issued.refresh_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        settings.refresh_cookie_name,
        path=COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


def _token_response(db: DbSession, response: Response, user, membership, issued) -> TokenResponse:
    _set_refresh_cookie(response, issued)
    company = db.get(Company, membership.company_id)
    return TokenResponse(
        access_token=issued.access_token,
        expires_in=issued.expires_in,
        user=auth_service.build_me(user, membership, company),
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, response: Response, db: DbSession, meta: Meta) -> TokenResponse:
    """Create an importer account. The new user becomes the owner of a new importer company."""
    user, membership, issued = auth_service.register_importer(
        db,
        first_name=body.first_name,
        last_name=body.last_name,
        email=body.email,
        password=body.password,
        company_name=body.company_name,
        meta=meta,
    )
    return _token_response(db, response, user, membership, issued)


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, response: Response, db: DbSession, meta: Meta) -> TokenResponse:
    user, membership, issued = auth_service.login_with_password(
        db, email=body.email, password=body.password, remember_me=body.remember_me, meta=meta
    )
    return _token_response(db, response, user, membership, issued)


@router.post("/google", response_model=TokenResponse)
def google_login(body: GoogleLoginRequest, response: Response, db: DbSession, meta: Meta) -> TokenResponse:
    """Verify a Google ID token server-side, then sign in (creating an importer account if new)."""
    user, membership, issued = auth_service.login_with_google(db, credential=body.credential, meta=meta)
    return _token_response(db, response, user, membership, issued)


@router.post("/refresh", response_model=TokenResponse)
def refresh(request: Request, response: Response, db: DbSession, meta: Meta) -> TokenResponse:
    _require_app_header(request)
    token = request.cookies.get(get_settings().refresh_cookie_name)
    try:
        user, membership, issued = auth_service.refresh_session(db, token, meta)
    except AppError:
        _clear_refresh_cookie(response)
        raise
    return _token_response(db, response, user, membership, issued)


@router.post("/logout", response_model=MessageResponse)
def logout(
    request: Request, response: Response, principal: CurrentPrincipal, db: DbSession, meta: Meta
) -> MessageResponse:
    _require_app_header(request)
    auth_service.revoke_session(db, principal.session_id, "logout")
    audit.record(
        db,
        "auth.logout",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="session",
        target_id=principal.session_id,
    )
    db.commit()
    _clear_refresh_cookie(response)
    return MessageResponse(message="Signed out.")


@router.post("/password/forgot", response_model=MessageResponse, status_code=status.HTTP_202_ACCEPTED)
def forgot_password(body: ForgotPasswordRequest, db: DbSession, meta: Meta) -> MessageResponse:
    auth_service.request_password_reset(db, body.email, meta)
    return MessageResponse(message="If an account exists for that email, we have sent a reset link and code.")


@router.post("/password/reset", response_model=MessageResponse)
def reset_password(body: ResetPasswordRequest, db: DbSession, meta: Meta) -> MessageResponse:
    auth_service.reset_password(db, body.token, body.new_password, meta)
    return MessageResponse(message="Your password has been reset. Please sign in.")


@router.post("/invitations/accept", response_model=TokenResponse)
def accept_invitation(
    body: AcceptInvitationRequest, response: Response, db: DbSession, meta: Meta
) -> TokenResponse:
    user, membership, issued = auth_service.accept_invitation(
        db,
        token=body.token,
        first_name=body.first_name,
        last_name=body.last_name,
        password=body.password,
        meta=meta,
    )
    return _token_response(db, response, user, membership, issued)
