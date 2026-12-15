import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.deps import DbSession, Meta, Principal, require
from app.core.permissions import Permission
from app.schemas.verification import AcknowledgeRequest, VerificationOut
from app.services import verification as service

router = APIRouter(tags=["verification"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]


@router.get("/shipments/{shipment_id}/verification", response_model=VerificationOut)
def shipment_verification(shipment_id: uuid.UUID, principal: Reader, db: DbSession) -> VerificationOut:
    """The latest cross-document check results, with the values and pages each one compared."""
    return VerificationOut(**service.get_for_shipment(db, principal, shipment_id))


@router.post("/shipments/{shipment_id}/verification", response_model=VerificationOut)
def run_verification(shipment_id: uuid.UUID, principal: Writer, db: DbSession) -> VerificationOut:
    """Run the checks again. They also run on their own whenever a document is read or changed."""
    return VerificationOut(**service.run_manually(db, principal, shipment_id))


@router.post("/verification-findings/{finding_id}/acknowledge", response_model=VerificationOut)
def acknowledge_finding(
    finding_id: uuid.UUID, body: AcknowledgeRequest, principal: Writer, db: DbSession, meta: Meta
) -> VerificationOut:
    """Accept a 'needs a check' result after looking at it, with a note. Mismatches cannot be accepted."""
    return VerificationOut(**service.acknowledge(db, principal, finding_id, body.note, meta))
