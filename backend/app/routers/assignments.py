"""C&F assignments: shared by the importer who authorized it and the agent who works it."""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status

from app.core.deps import Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.models import AssignmentStatus
from app.schemas.trade import (
    AssignmentDetailOut,
    AssignmentOut,
    AuthorizeIn,
    CancelIn,
    DocumentListOut,
    DraftIn,
    DraftOut,
    JobOut,
    ReasonIn,
    ReviewIn,
    ReviewOut,
    StatusUpdateIn,
    TimelineEvent,
)
from app.services import assignment_service, feedback_service

router = APIRouter(tags=["assignments"])


async def _detail(
    db: DbSession, user: VerifiedBusiness, assignment_id: uuid.UUID
) -> AssignmentDetailOut:
    assignment = await assignment_service.party_assignment(db, user, assignment_id)
    return await assignment_service.assignment_detail(
        db, assignment, for_agent=assignment.agent_id == user.id
    )


@router.post("/import-requests/{request_id}/assignment", response_model=AssignmentOut)
async def authorize(
    request_id: uuid.UUID, data: AuthorizeIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> AssignmentOut:
    assignment, existing = await assignment_service.authorize(
        db, user, request_id, data.agent_id, client.ip
    )
    out = (await assignment_service.assignments_out(db, [assignment]))[0]
    out.existing = existing
    return out


@router.get("/assignments", response_model=list[AssignmentOut])
async def list_assignments(
    user: VerifiedBusiness,
    db: DbSession,
    status_filter: Annotated[AssignmentStatus | None, Query(alias="status")] = None,
    import_request_id: uuid.UUID | None = None,
) -> list[AssignmentOut]:
    return await assignment_service.list_for(db, user, status_filter, import_request_id)


@router.get("/assignments/{assignment_id}", response_model=AssignmentDetailOut)
async def get_assignment(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> AssignmentDetailOut:
    return await _detail(db, user, assignment_id)


@router.post("/assignments/{assignment_id}/accept", response_model=AssignmentDetailOut)
async def accept(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> AssignmentDetailOut:
    await assignment_service.accept(db, user, assignment_id, client.ip)
    return await _detail(db, user, assignment_id)


@router.post("/assignments/{assignment_id}/decline", response_model=AssignmentDetailOut)
async def decline(
    assignment_id: uuid.UUID, data: ReasonIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> AssignmentDetailOut:
    await assignment_service.decline(db, user, assignment_id, data.reason, client.ip)
    return await _detail(db, user, assignment_id)


@router.post("/assignments/{assignment_id}/cancel", response_model=AssignmentDetailOut)
async def cancel(
    assignment_id: uuid.UUID, data: CancelIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> AssignmentDetailOut:
    assignment = await assignment_service.importer_assignment(
        db, user, assignment_id, for_update=True
    )
    await assignment_service.cancel(db, user, assignment, data.reason, client.ip)
    return await _detail(db, user, assignment_id)


@router.get("/assignments/{assignment_id}/timeline", response_model=list[TimelineEvent])
async def timeline(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> list[TimelineEvent]:
    assignment = await assignment_service.party_assignment(db, user, assignment_id)
    return await assignment_service.timeline(db, assignment)


@router.get("/assignments/{assignment_id}/documents", response_model=DocumentListOut)
async def documents(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> DocumentListOut:
    return await assignment_service.agent_documents(db, user, assignment_id)


@router.post(
    "/assignments/{assignment_id}/documents/{document_id}/seen",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def seen(
    assignment_id: uuid.UUID, document_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> Response:
    await assignment_service.mark_seen(db, user, assignment_id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/assignments/{assignment_id}/bill-of-entry/ai-draft",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ai_draft(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> JobOut:
    return JobOut.from_job(
        await assignment_service.generate_ai_draft(db, user, assignment_id, client.ip)
    )


@router.post("/assignments/{assignment_id}/bill-of-entry", response_model=list[DraftOut])
async def save_draft(
    assignment_id: uuid.UUID, data: DraftIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> list[DraftOut]:
    await assignment_service.save_draft(db, user, assignment_id, data, client.ip)
    return await assignment_service.drafts(db, user, assignment_id)


@router.post(
    "/assignments/{assignment_id}/bill-of-entry/{version}/finalize", response_model=list[DraftOut]
)
async def finalize(
    assignment_id: uuid.UUID, version: int, user: VerifiedBusiness, db: DbSession, client: Client
) -> list[DraftOut]:
    await assignment_service.finalize_draft(db, user, assignment_id, version, client.ip)
    return await assignment_service.drafts(db, user, assignment_id)


@router.get("/assignments/{assignment_id}/bill-of-entry", response_model=list[DraftOut])
async def list_drafts(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> list[DraftOut]:
    return await assignment_service.drafts(db, user, assignment_id)


@router.post("/assignments/{assignment_id}/clearance-documents", response_model=AssignmentDetailOut)
async def upload_clearance_document(
    assignment_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    document_type: Annotated[str, Form(max_length=100)],
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> AssignmentDetailOut:
    enforce("trade_upload", ["20/minute"], f"user:{user.id}")
    await assignment_service.upload_clearance_document(
        db, user, assignment_id, document_type, file, client.ip
    )
    await db.flush()
    return await _detail(db, user, assignment_id)


@router.get(
    "/assignments/{assignment_id}/clearance-documents/{document_id}/file", response_class=Response
)
async def download_clearance_document(
    assignment_id: uuid.UUID,
    document_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> Response:
    data, document = await assignment_service.read_clearance_document(
        db, user, assignment_id, document_id, client.ip
    )
    return attachment(data, document.content_type, document.original_filename)


@router.post("/assignments/{assignment_id}/status-updates", response_model=AssignmentDetailOut)
async def status_update(
    assignment_id: uuid.UUID,
    data: StatusUpdateIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> AssignmentDetailOut:
    await assignment_service.record_stage(db, user, assignment_id, data, client.ip)
    return await _detail(db, user, assignment_id)


@router.post(
    "/assignments/{assignment_id}/review",
    response_model=ReviewOut,
    status_code=status.HTTP_201_CREATED,
)
async def review(
    assignment_id: uuid.UUID, data: ReviewIn, user: VerifiedBusiness, db: DbSession, client: Client
) -> ReviewOut:
    created = await feedback_service.create_review(db, user, assignment_id, data, client.ip)
    return assignment_service.review_out(created)
