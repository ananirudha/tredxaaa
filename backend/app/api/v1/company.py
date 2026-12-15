import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from app.core.deps import DbSession, Meta, Principal, require
from app.core.errors import AppError, not_found
from app.core.permissions import OWNER_INVITABLE_ROLES, Permission
from app.models import CompanyMember, Invitation, MemberRole, MembershipStatus, User
from app.schemas.auth import CompanyOut, MessageResponse
from app.schemas.company import (
    CreateInvitationRequest,
    InvitationOut,
    MemberOut,
    UpdateCompanyRequest,
    UpdateMemberRequest,
)
from app.services import audit
from app.services import auth as auth_service

router = APIRouter(prefix="/company", tags=["company"])


@router.get("", response_model=CompanyOut)
def get_company(principal: Principal = Depends(require(Permission.COMPANY_READ))) -> CompanyOut:
    return CompanyOut.model_validate(principal.company)


@router.patch("", response_model=CompanyOut)
def update_company(
    body: UpdateCompanyRequest,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.COMPANY_MANAGE)),
) -> CompanyOut:
    company = principal.company
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(company, field, value if value != "" else None)
    db.add(company)
    audit.record(
        db,
        "company.updated",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=company.id,
        target_type="company",
        target_id=company.id,
        details={"fields": sorted(changes)},
    )
    db.commit()
    return CompanyOut.model_validate(company)


@router.get("/members", response_model=list[MemberOut])
def list_members(
    db: DbSession, principal: Principal = Depends(require(Permission.MEMBERS_READ))
) -> list[MemberOut]:
    rows = db.execute(
        select(CompanyMember, User)
        .join(User, User.id == CompanyMember.user_id)
        .where(
            CompanyMember.company_id == principal.company_id, CompanyMember.status == MembershipStatus.ACTIVE
        )
        .order_by(CompanyMember.created_at)
    ).all()
    return [
        MemberOut(
            id=m.id, user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, joined_at=m.created_at
        )
        for m, u in rows
    ]


def _active_owners(db, company_id: uuid.UUID) -> int:
    return len(
        db.scalars(
            select(CompanyMember.id).where(
                CompanyMember.company_id == company_id,
                CompanyMember.role == MemberRole.IMPORTER_OWNER,
                CompanyMember.status == MembershipStatus.ACTIVE,
            )
        ).all()
    )


@router.patch("/members/{member_id}", response_model=MemberOut)
def update_member(
    member_id: uuid.UUID,
    body: UpdateMemberRequest,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.MEMBERS_MANAGE)),
) -> MemberOut:
    """Change a colleague between owner and staff. Takes effect on their next request."""
    row = db.execute(
        select(CompanyMember, User)
        .join(User, User.id == CompanyMember.user_id)
        .where(
            CompanyMember.id == member_id,
            CompanyMember.company_id == principal.company_id,
            CompanyMember.status == MembershipStatus.ACTIVE,
        )
    ).first()
    if row is None:
        raise not_found("Member")
    member, user = row
    if body.role not in OWNER_INVITABLE_ROLES:
        raise AppError(403, "forbidden_role", "You cannot give someone this role.")
    if member.id == principal.membership.id:
        raise AppError(400, "cannot_change_self", "Ask another owner to change your role.")
    if member.role == body.role:
        raise AppError(409, "no_change", "This person already has that role.")
    if member.role == MemberRole.IMPORTER_OWNER and _active_owners(db, principal.company_id) <= 1:
        raise AppError(400, "last_owner", "A company must keep at least one owner.")
    previous = member.role
    member.role = body.role
    audit.record(
        db,
        "company.member_role_changed",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="company_member",
        target_id=member.id,
        details={"from": previous.value, "to": body.role.value},
    )
    db.commit()
    return MemberOut(
        id=member.id,
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=member.role,
        joined_at=member.created_at,
    )


@router.delete("/members/{member_id}", response_model=MessageResponse)
def remove_member(
    member_id: uuid.UUID,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.MEMBERS_MANAGE)),
) -> MessageResponse:
    member = db.scalar(
        select(CompanyMember).where(
            CompanyMember.id == member_id,
            CompanyMember.company_id == principal.company_id,
            CompanyMember.status == MembershipStatus.ACTIVE,
        )
    )
    if member is None:
        raise not_found("Member")
    if member.id == principal.membership.id:
        raise AppError(400, "cannot_remove_self", "You cannot remove yourself.")
    if member.role == MemberRole.IMPORTER_OWNER:
        owners = db.scalars(
            select(CompanyMember).where(
                CompanyMember.company_id == principal.company_id,
                CompanyMember.role == MemberRole.IMPORTER_OWNER,
                CompanyMember.status == MembershipStatus.ACTIVE,
            )
        ).all()
        if len(owners) <= 1:
            raise AppError(400, "last_owner", "A company must keep at least one owner.")
    member.status = MembershipStatus.REMOVED
    member.removed_at = auth_service.now()
    auth_service.revoke_user_sessions(db, member.user_id, "membership_removed")
    audit.record(
        db,
        "company.member_removed",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="company_member",
        target_id=member.id,
    )
    db.commit()
    return MessageResponse(message="Member removed.")


def _invitation_out(db, invitation: Invitation, email_sent: bool | None = None) -> InvitationOut:
    if invitation.accepted_at is not None:
        state = "ACCEPTED"
    elif invitation.expires_at <= auth_service.now():
        state = "EXPIRED"
    else:
        state = "PENDING"
    inviter = db.get(User, invitation.invited_by_user_id) if invitation.invited_by_user_id else None
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        expires_at=invitation.expires_at,
        accepted_at=invitation.accepted_at,
        status=state,
        invited_by_name=(inviter.full_name or inviter.email) if inviter else None,
        created_at=invitation.created_at,
        email_sent=email_sent,
    )


def _owned_invitation(db, principal: Principal, invitation_id: uuid.UUID) -> Invitation:
    invitation = db.scalar(
        select(Invitation).where(
            Invitation.id == invitation_id,
            Invitation.company_id == principal.company_id,
            Invitation.revoked_at.is_(None),
        )
    )
    if invitation is None:
        raise not_found("Invitation")
    return invitation


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(
    db: DbSession, principal: Principal = Depends(require(Permission.MEMBERS_MANAGE))
) -> list[InvitationOut]:
    """Invitations not revoked, newest first: pending, expired and accepted."""
    invitations = db.scalars(
        select(Invitation)
        .where(Invitation.company_id == principal.company_id, Invitation.revoked_at.is_(None))
        .order_by(Invitation.created_at.desc())
        .limit(100)
    ).all()
    return [_invitation_out(db, i) for i in invitations]


@router.post("/invitations", response_model=InvitationOut, status_code=status.HTTP_201_CREATED)
def create_invitation(
    body: CreateInvitationRequest,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.MEMBERS_MANAGE)),
) -> InvitationOut:
    """Invite a colleague into your importer company. Reviewer and admin roles cannot be granted here.

    A new invitation for the same email replaces any pending one."""
    if body.role not in OWNER_INVITABLE_ROLES:
        raise AppError(403, "forbidden_role", "You cannot invite someone with this role.")
    invitation, token = auth_service.create_invitation(
        db, company=principal.company, email=body.email, role=body.role, invited_by=principal.user, meta=meta
    )
    sent = auth_service.send_invitation_email(principal.company, invitation, token)
    return _invitation_out(db, invitation, email_sent=sent)


@router.post("/invitations/{invitation_id}/resend", response_model=InvitationOut)
def resend_invitation(
    invitation_id: uuid.UUID,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.MEMBERS_MANAGE)),
) -> InvitationOut:
    """Send a fresh link (the old one stops working) with a new expiry date."""
    old = _owned_invitation(db, principal, invitation_id)
    if old.accepted_at is not None:
        raise AppError(409, "already_accepted", "This invitation was already accepted.")
    invitation, token = auth_service.create_invitation(
        db, company=principal.company, email=old.email, role=old.role, invited_by=principal.user, meta=meta
    )
    sent = auth_service.send_invitation_email(principal.company, invitation, token)
    return _invitation_out(db, invitation, email_sent=sent)


@router.delete("/invitations/{invitation_id}", response_model=MessageResponse)
def revoke_invitation(
    invitation_id: uuid.UUID,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.MEMBERS_MANAGE)),
) -> MessageResponse:
    invitation = _owned_invitation(db, principal, invitation_id)
    if invitation.accepted_at is not None:
        raise AppError(
            409, "already_accepted", "This invitation was already accepted. Remove the member instead."
        )
    invitation.revoked_at = auth_service.now()
    audit.record(
        db,
        "company.invitation_revoked",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="invitation",
        target_id=invitation.id,
    )
    db.commit()
    return MessageResponse(message="Invitation revoked.")
