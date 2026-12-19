"""Request dependencies: the current user, role checks and status checks."""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.rate_limit import client_ip
from app.core.security import TokenError, decode_access_token
from app.db import get_db
from app.models import User
from app.models.enums import (
    SELF_REGISTER_ROLES,
    STAFF_ROLES,
    AccountStatus,
    VerificationStatus,
)
from app.schemas.common import RoleDisplay, role_from_display
from app.services.auth_service import ClientInfo

# scope="function": commit (and its after-commit hooks) before the response is sent, so a
# client never sees 200 for data that is not committed yet, and commit errors reach it.
DbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]

_bearer = HTTPBearer(auto_error=False)

SUSPENDED_MESSAGE = "Your account has been suspended. Contact support."
DEACTIVATED_MESSAGE = "This account has been deactivated. Contact support to restore it."


def _unauthorized(message: str = "Please log in to continue.") -> AppError:
    return AppError(
        401, "UNAUTHORIZED", message, headers={"WWW-Authenticate": 'Bearer realm="api"'}
    )


async def get_current_user(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(str(claims["sub"]))
    except (TokenError, ValueError):
        raise _unauthorized("Your session has expired. Please log in again.") from None
    user = await db.get(User, user_id)
    if user is None:
        raise _unauthorized("Your session has expired. Please log in again.")
    # Checked on every request, so suspending an account stops its access tokens at once.
    if user.account_status is AccountStatus.SUSPENDED:
        raise AppError(
            401,
            "ACCOUNT_SUSPENDED",
            SUSPENDED_MESSAGE,
            headers={"WWW-Authenticate": 'Bearer realm="api"'},
        )
    if user.account_status is not AccountStatus.ACTIVE:
        raise _unauthorized("Your session has expired. Please log in again.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: RoleDisplay) -> Callable[[User], Awaitable[User]]:
    allowed = {role_from_display(r) for r in roles}

    async def checker(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise AppError(403, "FORBIDDEN", "You do not have permission to do this.")
        return user

    return checker


def require_status(*statuses: VerificationStatus) -> Callable[[User], Awaitable[User]]:
    allowed = set(statuses)

    async def checker(user: CurrentUser) -> User:
        if user.role in STAFF_ROLES or user.verification_status in allowed:
            return user
        raise AppError(
            403, "ACCOUNT_NOT_VERIFIED", "Your account must be verified before you can do this."
        )

    return checker


require_verified = require_status(VerificationStatus.VERIFIED)

VERIFIED_BUSINESS_STATUSES = frozenset({VerificationStatus.APPROVED, VerificationStatus.VERIFIED})


async def require_verified_business(user: CurrentUser) -> User:
    """Every trade endpoint uses this: an approved, active Importer, Exporter or C&F agent."""
    if user.role not in SELF_REGISTER_ROLES:
        raise AppError(403, "FORBIDDEN", "Trade features are for business accounts.")
    if user.verification_status not in VERIFIED_BUSINESS_STATUSES:
        raise AppError(
            403,
            "BUSINESS_NOT_VERIFIED",
            "Your business account must be verified before you can use trade features.",
        )
    return user


VerifiedBusiness = Annotated[User, Depends(require_verified_business)]
Administrator = Annotated[User, Depends(require_roles("Administrator"))]


def get_client_info(request: Request) -> ClientInfo:
    return ClientInfo(ip=client_ip(request), user_agent=request.headers.get("user-agent"))


Client = Annotated[ClientInfo, Depends(get_client_info)]
