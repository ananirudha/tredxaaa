"""Request dependencies: the database session and the signed-in principal."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

import jwt
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import forbidden, unauthorized
from app.core.permissions import Permission, permissions_for
from app.db.session import get_db
from app.models import AuthSession, Company, CompanyMember, MembershipStatus, User

DbSession = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class RequestMeta:
    ip_address: str | None
    user_agent: str | None


def get_request_meta(request: Request) -> RequestMeta:
    ua = request.headers.get("user-agent")
    return RequestMeta(
        ip_address=request.client.host if request.client else None,
        user_agent=ua[:400] if ua else None,
    )


Meta = Annotated[RequestMeta, Depends(get_request_meta)]


@dataclass(frozen=True)
class Principal:
    """Who is calling and which company they are acting for. Every data query is scoped by company_id."""

    user: User
    membership: CompanyMember
    company: Company
    session_id: uuid.UUID
    permissions: frozenset[Permission]

    @property
    def company_id(self) -> uuid.UUID:
        return self.company.id

    def has(self, permission: Permission) -> bool:
        return permission in self.permissions


def get_principal(request: Request, db: DbSession) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise unauthorized()
    try:
        claims = decode_claims(token)
    except jwt.ExpiredSignatureError as exc:
        raise unauthorized("Your session has expired.") from exc
    except (jwt.InvalidTokenError, ValueError) as exc:
        raise unauthorized() from exc

    session = db.get(AuthSession, claims["sid"])
    now = datetime.now(UTC)
    if session is None or session.revoked_at is not None or session.expires_at <= now:
        raise unauthorized("Your session has ended. Please sign in again.")

    row = db.execute(
        select(User, CompanyMember, Company)
        .join(CompanyMember, CompanyMember.user_id == User.id)
        .join(Company, Company.id == CompanyMember.company_id)
        .where(
            User.id == claims["sub"],
            CompanyMember.id == claims["mid"],
            CompanyMember.status == MembershipStatus.ACTIVE,
            User.is_active.is_(True),
            User.deleted_at.is_(None),
            Company.deleted_at.is_(None),
        )
    ).first()
    if row is None:
        raise unauthorized()
    user, membership, company = row
    return Principal(
        user=user,
        membership=membership,
        company=company,
        session_id=session.id,
        permissions=permissions_for(membership.role),
    )


def decode_claims(token: str) -> dict:
    from app.core.security import decode_access_token

    claims = decode_access_token(token)
    return {"sub": uuid.UUID(claims["sub"]), "mid": uuid.UUID(claims["mid"]), "sid": uuid.UUID(claims["sid"])}


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def require(permission: Permission) -> Callable[[Principal], Principal]:
    def _check(principal: CurrentPrincipal) -> Principal:
        if not principal.has(permission):
            raise forbidden()
        return principal

    return _check
