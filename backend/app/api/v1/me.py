import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.core.deps import CurrentPrincipal, DbSession, Meta, Principal, require
from app.core.errors import not_found
from app.core.permissions import Permission
from app.models import AuthSession
from app.schemas.auth import ChangePasswordRequest, MeResponse, MessageResponse, SessionOut, UpdateMeRequest
from app.services import audit
from app.services import auth as auth_service

router = APIRouter(prefix="/me", tags=["me"])


@router.get("", response_model=MeResponse)
def get_me(principal: CurrentPrincipal) -> MeResponse:
    return auth_service.build_me(principal.user, principal.membership, principal.company)


@router.patch("", response_model=MeResponse)
def update_me(
    body: UpdateMeRequest,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.PROFILE_MANAGE)),
) -> MeResponse:
    """Update your own name and phone. Email and role cannot be changed here."""
    user = principal.user
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if field == "phone":
            value = value or None
        setattr(user, field, value)
    db.add(user)
    audit.record(
        db,
        "user.profile_updated",
        meta=meta,
        actor_user_id=user.id,
        company_id=principal.company_id,
        target_type="user",
        target_id=user.id,
        details={"fields": sorted(changes)},
    )
    db.commit()
    return auth_service.build_me(user, principal.membership, principal.company)


@router.post("/password", response_model=MessageResponse)
def change_password(
    body: ChangePasswordRequest, principal: CurrentPrincipal, db: DbSession, meta: Meta
) -> MessageResponse:
    """Change your password. Other signed-in devices are signed out."""
    auth_service.change_password(
        db, principal.user, body.current_password, body.new_password, principal.session_id, meta
    )
    return MessageResponse(message="Password changed. Other devices have been signed out.")


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(principal: CurrentPrincipal, db: DbSession) -> list[SessionOut]:
    sessions = db.scalars(
        select(AuthSession)
        .where(
            AuthSession.user_id == principal.user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > auth_service.now(),
        )
        .order_by(AuthSession.last_used_at.desc())
    ).all()
    return [
        SessionOut(
            id=s.id,
            user_agent=s.user_agent,
            ip_address=s.ip_address,
            created_at=s.created_at,
            last_used_at=s.last_used_at,
            current=s.id == principal.session_id,
        )
        for s in sessions
    ]


@router.delete("/sessions/{session_id}", response_model=MessageResponse)
def revoke_session(
    session_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, meta: Meta
) -> MessageResponse:
    session = db.get(AuthSession, session_id)
    if session is None or session.user_id != principal.user.id:
        raise not_found("Session")
    auth_service.revoke_session(db, session_id, "user_revoked")
    audit.record(
        db,
        "auth.session_revoked",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="session",
        target_id=session_id,
    )
    db.commit()
    return MessageResponse(message="Session signed out.")
