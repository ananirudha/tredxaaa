"""Sign-up, sign-in, sessions, password changes and invitations."""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import RequestMeta
from app.core.errors import AppError, unauthorized
from app.core.permissions import ROLE_LABELS, ROLES_BY_COMPANY_KIND, permissions_for
from app.core.rate_limit import limiter
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    needs_rehash,
    new_opaque_token,
    verify_password,
)
from app.models import (
    AuthSession,
    Company,
    CompanyKind,
    CompanyMember,
    Invitation,
    MemberRole,
    MembershipStatus,
    PasswordResetToken,
    User,
)
from app.schemas.auth import CompanyOut, MeResponse
from app.services import audit, mailer

logger = logging.getLogger("tradexa.auth")

INVALID_LOGIN = "The email or password is incorrect."


def now() -> datetime:
    return datetime.now(UTC)


def normalize_email(email: str) -> str:
    return email.strip().lower()


def find_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(
        select(User).where(func.lower(User.email) == normalize_email(email), User.deleted_at.is_(None))
    )


@dataclass
class IssuedSession:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    persistent: bool
    session: AuthSession


def primary_membership(db: Session, user: User) -> CompanyMember | None:
    return db.scalar(
        select(CompanyMember)
        .join(Company, Company.id == CompanyMember.company_id)
        .where(
            CompanyMember.user_id == user.id,
            CompanyMember.status == MembershipStatus.ACTIVE,
            Company.deleted_at.is_(None),
        )
        .order_by(CompanyMember.created_at)
        .limit(1)
    )


def issue_session(
    db: Session, user: User, membership: CompanyMember, meta: RequestMeta, *, persistent: bool
) -> IssuedSession:
    settings = get_settings()
    refresh = new_opaque_token()
    lifetime = timedelta(days=settings.refresh_token_days) if persistent else timedelta(hours=24)
    session = AuthSession(
        user_id=user.id,
        membership_id=membership.id,
        refresh_token_hash=hash_token(refresh),
        user_agent=meta.user_agent,
        ip_address=meta.ip_address,
        last_used_at=now(),
        expires_at=now() + lifetime,
    )
    db.add(session)
    db.flush()
    access, expires_in = create_access_token(user.id, membership.id, session.id)
    return IssuedSession(access, expires_in, refresh, session.expires_at, persistent, session)


def build_me(user: User, membership: CompanyMember, company: Company) -> MeResponse:
    return MeResponse(
        id=user.id,
        email=user.email,
        first_name=user.first_name,
        last_name=user.last_name,
        full_name=user.full_name,
        phone=user.phone,
        role=membership.role,
        role_label=ROLE_LABELS[membership.role],
        permissions=sorted(p.value for p in permissions_for(membership.role)),
        company=CompanyOut.model_validate(company),
    )


def register_importer(
    db: Session,
    *,
    first_name: str,
    last_name: str,
    email: str,
    password: str,
    company_name: str | None,
    meta: RequestMeta,
) -> tuple[User, CompanyMember, IssuedSession]:
    """Self-registration always creates an importer company and makes the person its owner.

    The role cannot be chosen here: reviewer and administrator accounts come only from invitations.
    """
    limiter.hit(f"register:{meta.ip_address}", 20, 3600)
    if find_user_by_email(db, email):
        raise AppError(409, "email_taken", "An account with this email already exists. Try signing in.")
    user = User(
        email=normalize_email(email),
        password_hash=hash_password(password),
        first_name=first_name,
        last_name=last_name,
        last_login_at=now(),
    )
    company = Company(
        kind=CompanyKind.IMPORTER, name=company_name or None, contact_email=normalize_email(email)
    )
    db.add_all([user, company])
    db.flush()
    membership = CompanyMember(company_id=company.id, user_id=user.id, role=MemberRole.IMPORTER_OWNER)
    db.add(membership)
    db.flush()
    issued = issue_session(db, user, membership, meta, persistent=False)
    audit.record(
        db,
        "user.registered",
        meta=meta,
        actor_user_id=user.id,
        company_id=company.id,
        target_type="user",
        target_id=user.id,
    )
    db.commit()
    return user, membership, issued


def login_with_password(
    db: Session, *, email: str, password: str, remember_me: bool, meta: RequestMeta
) -> tuple[User, CompanyMember, IssuedSession]:
    settings = get_settings()
    key = normalize_email(email)
    limiter.hit(f"login:{key}", settings.login_rate_limit, settings.login_rate_window_seconds)
    limiter.hit(
        f"login-ip:{meta.ip_address}", settings.login_rate_limit * 5, settings.login_rate_window_seconds
    )

    user = find_user_by_email(db, email)
    if user is None or not verify_password(password, user.password_hash) or not user.is_active:
        audit.record(
            db,
            "auth.login_failed",
            meta=meta,
            actor_user_id=user.id if user else None,
            details={"reason": "bad_credentials"},
        )
        db.commit()
        raise AppError(401, "invalid_credentials", INVALID_LOGIN)

    membership = primary_membership(db, user)
    if membership is None:
        raise AppError(403, "no_workspace", "This account is not part of any active workspace.")

    if needs_rehash(user.password_hash or ""):
        user.password_hash = hash_password(password)
    user.last_login_at = now()
    issued = issue_session(db, user, membership, meta, persistent=remember_me)
    audit.record(
        db,
        "auth.login",
        meta=meta,
        actor_user_id=user.id,
        company_id=membership.company_id,
        target_type="session",
        target_id=issued.session.id,
    )
    db.commit()
    return user, membership, issued


def login_with_google(
    db: Session, *, credential: str, meta: RequestMeta
) -> tuple[User, CompanyMember, IssuedSession]:
    settings = get_settings()
    if not settings.google_client_id:
        raise AppError(503, "google_not_configured", "Google sign-in is not configured on this server.")
    limiter.hit(f"google-ip:{meta.ip_address}", 30, 900)

    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        info = id_token.verify_oauth2_token(credential, google_requests.Request(), settings.google_client_id)
    except ValueError as exc:
        raise AppError(401, "invalid_google_credential", "Google sign-in could not be verified.") from exc
    if not info.get("email") or not info.get("email_verified"):
        raise AppError(401, "invalid_google_credential", "Your Google account email is not verified.")

    subject = str(info["sub"])
    user = db.scalar(select(User).where(User.google_subject == subject, User.deleted_at.is_(None)))
    if user is None:
        user = find_user_by_email(db, info["email"])
        if user is not None:
            # Google has verified the address, so link it to the existing account.
            user.google_subject = subject
            user.email_verified = True
    if user is None:
        user = User(
            email=normalize_email(info["email"]),
            first_name=(info.get("given_name") or "")[:100],
            last_name=(info.get("family_name") or "")[:100],
            google_subject=subject,
            email_verified=True,
        )
        company = Company(kind=CompanyKind.IMPORTER, contact_email=user.email)
        db.add_all([user, company])
        db.flush()
        db.add(CompanyMember(company_id=company.id, user_id=user.id, role=MemberRole.IMPORTER_OWNER))
        db.flush()
        audit.record(
            db,
            "user.registered",
            meta=meta,
            actor_user_id=user.id,
            company_id=company.id,
            target_type="user",
            target_id=user.id,
            details={"method": "google"},
        )
    if not user.is_active:
        raise AppError(401, "invalid_credentials", INVALID_LOGIN)
    membership = primary_membership(db, user)
    if membership is None:
        raise AppError(403, "no_workspace", "This account is not part of any active workspace.")
    user.last_login_at = now()
    issued = issue_session(db, user, membership, meta, persistent=True)
    audit.record(
        db,
        "auth.login",
        meta=meta,
        actor_user_id=user.id,
        company_id=membership.company_id,
        target_type="session",
        target_id=issued.session.id,
        details={"method": "google"},
    )
    db.commit()
    return user, membership, issued


def refresh_session(
    db: Session, refresh_token: str | None, meta: RequestMeta
) -> tuple[User, CompanyMember, IssuedSession]:
    if not refresh_token:
        raise unauthorized()
    token_hash = hash_token(refresh_token)
    session = db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == token_hash).with_for_update()
    )
    if session is None:
        reused = db.scalar(select(AuthSession).where(AuthSession.previous_token_hash == token_hash))
        if reused is not None and reused.revoked_at is None:
            # An old refresh token came back: it may have been stolen, so end that session.
            reused.revoked_at = now()
            reused.revoked_reason = "refresh_reuse"
            audit.record(
                db,
                "auth.refresh_reuse_detected",
                meta=meta,
                actor_user_id=reused.user_id,
                target_type="session",
                target_id=reused.id,
            )
            db.commit()
        raise unauthorized("Your session has ended. Please sign in again.")
    if session.revoked_at is not None or session.expires_at <= now():
        raise unauthorized("Your session has ended. Please sign in again.")

    membership = db.get(CompanyMember, session.membership_id)
    user = db.get(User, session.user_id)
    if (
        membership is None
        or user is None
        or membership.status != MembershipStatus.ACTIVE
        or not user.is_active
        or user.deleted_at is not None
    ):
        session.revoked_at = now()
        session.revoked_reason = "access_removed"
        db.commit()
        raise unauthorized()

    new_refresh = new_opaque_token()
    session.previous_token_hash = session.refresh_token_hash
    session.refresh_token_hash = hash_token(new_refresh)
    session.last_used_at = now()
    session.ip_address = meta.ip_address
    db.commit()
    access, expires_in = create_access_token(user.id, membership.id, session.id)
    persistent = (session.expires_at - session.created_at) > timedelta(days=1, minutes=5)
    return (
        user,
        membership,
        IssuedSession(access, expires_in, new_refresh, session.expires_at, persistent, session),
    )


def revoke_session(db: Session, session_id: uuid.UUID, reason: str) -> None:
    db.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now(), revoked_reason=reason)
    )


def revoke_user_sessions(
    db: Session, user_id: uuid.UUID, reason: str, *, keep: uuid.UUID | None = None
) -> None:
    stmt = update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    if keep is not None:
        stmt = stmt.where(AuthSession.id != keep)
    db.execute(stmt.values(revoked_at=now(), revoked_reason=reason))


def change_password(
    db: Session, user: User, current: str, new: str, session_id: uuid.UUID, meta: RequestMeta
) -> None:
    limiter.hit(f"change-password:{user.id}", 10, 900)
    if not verify_password(current, user.password_hash):
        raise AppError(400, "invalid_current_password", "Your current password is incorrect.")
    user.password_hash = hash_password(new)
    revoke_user_sessions(db, user.id, "password_changed", keep=session_id)
    audit.record(
        db, "user.password_changed", meta=meta, actor_user_id=user.id, target_type="user", target_id=user.id
    )
    db.commit()


def request_password_reset(db: Session, email: str, meta: RequestMeta) -> None:
    """Always behaves the same whether or not the account exists."""
    settings = get_settings()
    limiter.hit(f"forgot:{normalize_email(email)}", 5, 3600)
    limiter.hit(f"forgot-ip:{meta.ip_address}", 20, 3600)
    user = find_user_by_email(db, email)
    if user is None or not user.is_active:
        return
    token = new_opaque_token()
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now() + timedelta(minutes=settings.password_reset_minutes),
        )
    )
    audit.record(
        db,
        "user.password_reset_requested",
        meta=meta,
        actor_user_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    db.commit()
    link = f"{settings.app_base_url.rstrip('/')}/?reset_token={token}"
    mailer.send_email(
        user.email,
        "Reset your Tradexa password",
        "We received a request to reset your Tradexa password.\n\n"
        f"Open this link to choose a new password:\n{link}\n\n"
        f"Or paste this reset code into the Tradexa sign-in page:\n{token}\n\n"
        f"The link and code expire in {settings.password_reset_minutes} minutes. "
        "If you did not ask for this, you can ignore this email.",
    )


def reset_password(db: Session, token: str, new_password: str, meta: RequestMeta) -> None:
    limiter.hit(f"reset-ip:{meta.ip_address}", 20, 900)
    record = db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(token)).with_for_update()
    )
    if record is None or record.used_at is not None or record.expires_at <= now():
        raise AppError(
            400, "invalid_reset_token", "This reset code is invalid or has expired. Request a new one."
        )
    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise AppError(
            400, "invalid_reset_token", "This reset code is invalid or has expired. Request a new one."
        )
    record.used_at = now()
    user.password_hash = hash_password(new_password)
    revoke_user_sessions(db, user.id, "password_reset")
    audit.record(
        db, "user.password_reset", meta=meta, actor_user_id=user.id, target_type="user", target_id=user.id
    )
    db.commit()


def create_invitation(
    db: Session,
    *,
    company: Company,
    email: str,
    role: MemberRole,
    invited_by: User | None,
    meta: RequestMeta | None,
) -> tuple[Invitation, str]:
    if role not in ROLES_BY_COMPANY_KIND[company.kind]:
        raise AppError(
            400, "invalid_role", f"Role {role.value} cannot be used in a {company.kind.value} company."
        )
    existing_member = db.scalar(
        select(CompanyMember)
        .join(User, User.id == CompanyMember.user_id)
        .where(
            CompanyMember.company_id == company.id,
            CompanyMember.status == MembershipStatus.ACTIVE,
            func.lower(User.email) == normalize_email(email),
        )
    )
    if existing_member:
        raise AppError(409, "already_member", "This person is already a member of the company.")
    # Keep one working link per person: a new invitation replaces any pending one.
    for old in db.scalars(
        select(Invitation).where(
            Invitation.company_id == company.id,
            func.lower(Invitation.email) == normalize_email(email),
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    ):
        old.revoked_at = now()
    token = new_opaque_token()
    invitation = Invitation(
        company_id=company.id,
        email=normalize_email(email),
        role=role,
        token_hash=hash_token(token),
        invited_by_user_id=invited_by.id if invited_by else None,
        expires_at=now() + timedelta(days=get_settings().invitation_days),
    )
    db.add(invitation)
    db.flush()
    audit.record(
        db,
        "company.invitation_created",
        meta=meta,
        actor_user_id=invited_by.id if invited_by else None,
        company_id=company.id,
        target_type="invitation",
        target_id=invitation.id,
        details={"role": role.value},
    )
    db.commit()
    return invitation, token


def send_invitation_email(company: Company, invitation: Invitation, token: str) -> bool:
    settings = get_settings()
    link = f"{settings.app_base_url.rstrip('/')}/?invite_token={token}"
    company_label = company.name or "a Tradexa workspace"
    return mailer.send_email(
        invitation.email,
        f"You're invited to {company_label} on Tradexa",
        f"You have been invited to join {company_label} on Tradexa.\n\n"
        f"Accept the invitation and set your password here:\n{link}\n\n"
        f"Invitation code: {token}\n\nThis invitation expires on {invitation.expires_at:%d %b %Y}.",
    )


def accept_invitation(
    db: Session, *, token: str, first_name: str, last_name: str, password: str, meta: RequestMeta
) -> tuple[User, CompanyMember, IssuedSession]:
    limiter.hit(f"invite-ip:{meta.ip_address}", 20, 900)
    invitation = db.scalar(
        select(Invitation).where(Invitation.token_hash == hash_token(token)).with_for_update()
    )
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= now()
    ):
        raise AppError(400, "invalid_invitation", "This invitation is invalid or has expired.")

    user = find_user_by_email(db, invitation.email)
    if user is None:
        user = User(
            email=invitation.email,
            password_hash=hash_password(password),
            first_name=first_name,
            last_name=last_name,
            email_verified=True,
        )
        db.add(user)
        db.flush()
    elif not verify_password(password, user.password_hash):
        # Existing accounts confirm with their current password instead of setting a new one.
        raise AppError(
            400, "invalid_credentials", "This email already has an account. Enter its current password."
        )

    membership = CompanyMember(company_id=invitation.company_id, user_id=user.id, role=invitation.role)
    db.add(membership)
    invitation.accepted_at = now()
    db.flush()
    user.last_login_at = now()
    issued = issue_session(db, user, membership, meta, persistent=False)
    audit.record(
        db,
        "company.invitation_accepted",
        meta=meta,
        actor_user_id=user.id,
        company_id=invitation.company_id,
        target_type="invitation",
        target_id=invitation.id,
        details={"role": invitation.role.value},
    )
    db.commit()
    return user, membership, issued
