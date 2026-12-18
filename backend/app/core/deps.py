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
from app.models.enums import STAFF_ROLES, VerificationStatus
from app.schemas.common import RoleDisplay, role_from_display
from app.services.auth_service import ClientInfo

# scope="function": commit (and its after-commit hooks) before the response is sent, so a
# client never sees 200 for data that is not committed yet, and commit errors reach it.
DbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]

_bearer = HTTPBearer(auto_error=False)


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
    if user is None or not user.is_active:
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


def get_client_info(request: Request) -> ClientInfo:
    return ClientInfo(ip=client_ip(request), user_agent=request.headers.get("user-agent"))


Client = Annotated[ClientInfo, Depends(get_client_info)]
