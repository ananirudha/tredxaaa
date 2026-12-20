"""C&F agent workspace: overview, clearance cases, clients and Document Review. Cases are the
agent's existing assignments; the actions on them (accept, Bill of Entry, clearance stages)
stay on the /assignments endpoints."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.schemas.cnf import (
    CaseOut,
    CasePage,
    ClientDetailOut,
    ClientOut,
    CnfOverviewOut,
    ReviewIn,
    ReviewOut,
    ReviewWorkspaceOut,
)
from app.schemas.trade import JobOut
from app.services import cnf_service, trade_service

router = APIRouter(prefix="/cnf", tags=["C&F workspace"])


@router.get("/overview", response_model=CnfOverviewOut)
async def overview(user: VerifiedBusiness, db: DbSession) -> CnfOverviewOut:
    return await cnf_service.overview(db, user)


@router.get("/cases", response_model=CasePage)
async def cases(
    user: VerifiedBusiness,
    db: DbSession,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status_filter: Annotated[str | None, Query(alias="status", max_length=200)] = None,
    importer_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> CasePage:
    """status: a case status, or ACTIVE, IN_CUSTOMS, RELEASED, PENDING_REVIEW, DRAFT_REVIEW."""
    return await cnf_service.cases(
        db,
        user,
        q=q,
        status=status_filter,
        importer_id=importer_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        size=size,
    )


@router.get("/cases/{assignment_id}", response_model=CaseOut)
async def case(assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> CaseOut:
    return await cnf_service.case(db, user, assignment_id)


@router.get("/cases/{assignment_id}/documents", response_model=ReviewWorkspaceOut)
async def review_workspace(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> ReviewWorkspaceOut:
    return await cnf_service.review_workspace(db, user, assignment_id)


@router.post(
    "/cases/{assignment_id}/reviews",
    response_model=ReviewOut,
    status_code=status.HTTP_201_CREATED,
)
async def add_review(
    assignment_id: uuid.UUID, data: ReviewIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ReviewOut:
    enforce("document_review", ["60/minute"], str(user.id))
    return await cnf_service.add_review(db, user, assignment_id, data, client.ip)


@router.get("/clients", response_model=list[ClientOut])
async def clients(
    user: VerifiedBusiness, db: DbSession, q: Annotated[str | None, Query(max_length=200)] = None
) -> list[ClientOut]:
    return await cnf_service.clients(db, user, q)


@router.get("/clients/{importer_id}", response_model=ClientDetailOut)
async def client(importer_id: uuid.UUID, user: VerifiedBusiness, db: DbSession) -> ClientDetailOut:
    return await cnf_service.client(db, user, importer_id)


@router.post(
    "/documents/{document_id}/ai-check", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED
)
async def ai_check(
    document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> JobOut:
    """AI Check of an importer document in the agent's accepted case."""
    enforce("cnf_ai_check", ["10/minute"], f"user:{user.id}")
    return JobOut.from_job(
        await trade_service.agent_verify_document(db, user, document_id, client.ip)
    )
