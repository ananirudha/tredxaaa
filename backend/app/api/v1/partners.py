import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.deps import DbSession, Meta, Principal, require
from app.core.permissions import Permission
from app.models import PartnerKind
from app.schemas.partners import CreatePartner, PartnerDetail, PartnerOut, PartnerSuggestion, UpdatePartner
from app.services import partners as service

router = APIRouter(prefix="/partners", tags=["partners"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]


@router.get("", response_model=list[PartnerOut])
def list_partners(
    principal: Reader, db: DbSession, kind: PartnerKind | None = None, include_archived: bool = False
):
    """Your saved exporters and C&F agents, with how often your orders and clearances name them."""
    return service.list_partners(db, principal, kind, include_archived)


@router.get("/suggestions", response_model=list[PartnerSuggestion])
def partner_suggestions(principal: Reader, db: DbSession, kind: PartnerKind):
    """Names typed on your orders or clearances that you have not saved yet."""
    return service.suggestions(db, principal, kind)


@router.post("", response_model=PartnerDetail, status_code=status.HTTP_201_CREATED)
def create_partner(body: CreatePartner, principal: Writer, db: DbSession, meta: Meta):
    return service.create_partner(db, principal, body, meta)


@router.get("/{partner_id}", response_model=PartnerDetail)
def get_partner(partner_id: uuid.UUID, principal: Reader, db: DbSession):
    return service.get_partner(db, principal, partner_id)


@router.patch("/{partner_id}", response_model=PartnerDetail)
def update_partner(partner_id: uuid.UUID, body: UpdatePartner, principal: Writer, db: DbSession, meta: Meta):
    return service.update_partner(db, principal, partner_id, body, meta)


@router.post("/{partner_id}/archive", response_model=PartnerDetail)
def archive_partner(partner_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta):
    return service.set_archived(db, principal, partner_id, True, meta)


@router.post("/{partner_id}/restore", response_model=PartnerDetail)
def restore_partner(partner_id: uuid.UUID, principal: Writer, db: DbSession, meta: Meta):
    return service.set_archived(db, principal, partner_id, False, meta)
