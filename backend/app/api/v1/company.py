import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from app.core.deps import DbSession, Meta, Principal, require
from app.core.errors import AppError, not_found
from app.core.permissions import OWNER_INVITABLE_ROLES, Permission
from app.models import CompanyMember, Invitation, MemberRole, MembershipStatus, User
from app.schemas.auth import CompanyOut, MessageResponse
from app.schemas.company import CreateInvitationRequest, InvitationOut, MemberOut, UpdateCompanyRequest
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


@router.get("/invitations", response_model=list[InvitationOut])
def list_invitations(
    db: DbSession, principal: Principal = Depends(require(Permission.MEMBERS_MANAGE))
) -> list[InvitationOut]:
    invitations = db.scalars(
        select(Invitation)
        .where(Invitation.company_id == principal.company_id, Invitation.revoked_at.is_(None))
        .order_by(Invitation.created_at.desc())
    ).all()
    return [
        InvitationOut(id=i.id, email=i.email, role=i.role, expires_at=i.expires_at, accepted_at=i.accepted_at)
        for i in invitations
    ]


@router.post("/invitations", response_model=InvitationOut, status_code=status.HTTP_201_CREATED)
def create_invitation(
    body: CreateInvitationRequest,
    db: DbSession,
    meta: Meta,
    principal: Principal = Depends(require(Permission.MEMBERS_MANAGE)),
) -> InvitationOut:
    """Invite a colleague into your importer company. Reviewer and admin roles cannot be granted here."""
    if body.role not in OWNER_INVITABLE_ROLES:
        raise AppError(403, "forbidden_role", "You cannot invite someone with this role.")
    invitation, token = auth_service.create_invitation(
        db, company=principal.company, email=body.email, role=body.role, invited_by=principal.user, meta=meta
    )
    auth_service.send_invitation_email(principal.company, invitation, token)
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        expires_at=invitation.expires_at,
        accepted_at=None,
    )
