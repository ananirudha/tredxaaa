import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.deps import DbSession, Meta, Principal, require
from app.core.permissions import Permission
from app.models import ClearanceStatus, ClearanceStepKey
from app.schemas.clearance import (
    CancelClearance,
    ClearanceCandidate,
    ClearanceOut,
    CreateClearance,
    UpdateClearance,
    UpdateStep,
)
from app.services import clearance as service

router = APIRouter(prefix="/clearances", tags=["clearance"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]


@router.get("", response_model=list[ClearanceOut])
def list_clearances(principal: Reader, db: DbSession, status: ClearanceStatus | None = None):
    return service.list_cases(db, principal, status)


@router.get("/candidates", response_model=list[ClearanceCandidate])
def clearance_candidates(principal: Reader, db: DbSession):
    """Active shipments without a clearance, for the "Start clearance" picker."""
    return service.candidates(db, principal)


@router.post("", response_model=ClearanceOut, status_code=status.HTTP_201_CREATED)
def open_clearance(body: CreateClearance, principal: Writer, db: DbSession, meta: Meta):
    """Open customs clearance for a shipment with your C&F agent. Sets C&F clearance to in progress."""
    return service.create_case(db, principal, body, meta)


@router.get("/{case_id}", response_model=ClearanceOut)
def get_clearance(case_id: uuid.UUID, principal: Reader, db: DbSession):
    return service.get_case(db, principal, case_id)


@router.patch("/{case_id}", response_model=ClearanceOut)
def update_clearance(case_id: uuid.UUID, body: UpdateClearance, principal: Writer, db: DbSession, meta: Meta):
    return service.update_case(db, principal, case_id, body, meta)


@router.post("/{case_id}/steps/{key}", response_model=ClearanceOut)
def update_clearance_step(
    case_id: uuid.UUID, key: ClearanceStepKey, body: UpdateStep, principal: Writer, db: DbSession, meta: Meta
):
    """Record a step as your agent reports it. Steps go in order; the release order needs the owner."""
    return service.update_step(db, principal, case_id, key, body, meta)


@router.post("/{case_id}/cancel", response_model=ClearanceOut)
def cancel_clearance(case_id: uuid.UUID, body: CancelClearance, principal: Writer, db: DbSession, meta: Meta):
    return service.cancel_case(db, principal, case_id, body.reason, meta)
