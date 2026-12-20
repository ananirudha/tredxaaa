"""Human document checking endpoints.

- /human-checks/*             the requester (an approved Importer or Exporter)
- /human-check-assignments/*  the C&F agent the administrator assigned
- /admin/human-checks/*       administrators

Permissions are enforced in human_check_service; anything a caller may not see is a 404.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Header, Query, Response, UploadFile, status

from app.core.deps import Administrator, Client, DbSession, VerifiedBusiness
from app.core.rate_limit import enforce
from app.core.responses import attachment
from app.schemas.common import role_from_display
from app.schemas.human_check import (
    AcceptIn,
    AdminRequestDetail,
    AdminRequestPage,
    AgentAssignmentOut,
    AssignIn,
    EligibleAgentOut,
    HumanCheckConfigOut,
    HumanCheckDocumentsIn,
    HumanCheckQuoteOut,
    HumanCheckRequestOut,
    HumanCheckSubmissionOut,
    HumanCheckSubmitIn,
    ReasonIn,
)
from app.services import human_check_service as service

router = APIRouter(tags=["human-checks"])


def _file(result: tuple[bytes, str, str]) -> Response:
    data, content_type, filename = result
    return attachment(data, content_type, filename)


# ---- requester -----------------------------------------------------------------------------


@router.get("/human-checks/config", response_model=HumanCheckConfigOut)
async def get_config(user: VerifiedBusiness) -> HumanCheckConfigOut:
    return service.config()


@router.post("/human-checks/quote", response_model=HumanCheckQuoteOut)
async def quote(
    data: HumanCheckDocumentsIn, user: VerifiedBusiness, db: DbSession
) -> HumanCheckQuoteOut:
    return await service.quote(db, user, data)


@router.post(
    "/human-checks", response_model=HumanCheckSubmissionOut, status_code=status.HTTP_201_CREATED
)
async def submit(
    data: HumanCheckSubmitIn,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> HumanCheckSubmissionOut:
    enforce("human_check_submit", ["10/minute", "60/hour"], f"user:{user.id}")
    submission = await service.submit(db, user, data, idempotency_key, client.ip)
    await db.flush()
    return await service.submission_out(db, submission)


@router.get("/human-checks", response_model=list[HumanCheckRequestOut])
async def list_mine(
    user: VerifiedBusiness,
    db: DbSession,
    import_request_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[HumanCheckRequestOut]:
    return await service.list_mine(db, user, import_request_id)


@router.get("/human-checks/{request_id}", response_model=HumanCheckRequestOut)
async def get_mine(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> HumanCheckRequestOut:
    return await service.get_mine(db, user, request_id)


@router.get("/human-checks/{request_id}/original", response_class=Response)
async def requester_original(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    return _file(await service.requester_original(db, user, request_id, client.ip))


@router.get("/human-checks/{request_id}/corrected", response_class=Response)
async def requester_corrected(
    request_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    return _file(await service.requester_corrected(db, user, request_id, client.ip))


# ---- assigned C&F agent ----------------------------------------------------------------------


@router.get("/human-check-assignments", response_model=list[AgentAssignmentOut])
async def agent_list(user: VerifiedBusiness, db: DbSession) -> list[AgentAssignmentOut]:
    return await service.agent_list(db, user)


@router.get("/human-check-assignments/{assignment_id}", response_model=AgentAssignmentOut)
async def agent_get(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession
) -> AgentAssignmentOut:
    return await service.agent_get(db, user, assignment_id)


@router.post("/human-check-assignments/{assignment_id}/start", response_model=AgentAssignmentOut)
async def agent_start(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> AgentAssignmentOut:
    return await service.agent_start(db, user, assignment_id, client.ip)


@router.get("/human-check-assignments/{assignment_id}/original", response_class=Response)
async def agent_original(
    assignment_id: uuid.UUID, user: VerifiedBusiness, db: DbSession, client: Client
) -> Response:
    return _file(await service.agent_original(db, user, assignment_id, client.ip))


@router.post("/human-check-assignments/{assignment_id}/returns", response_model=AgentAssignmentOut)
async def agent_submit(
    assignment_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    notes: Annotated[str, Form(max_length=4000)],
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> AgentAssignmentOut:
    enforce("human_check_return", ["20/minute"], f"user:{user.id}")
    return await service.agent_submit(db, user, assignment_id, file, notes, client.ip)


@router.get(
    "/human-check-assignments/{assignment_id}/returns/{return_id}/file", response_class=Response
)
async def agent_return_file(
    assignment_id: uuid.UUID,
    return_id: uuid.UUID,
    user: VerifiedBusiness,
    db: DbSession,
    client: Client,
) -> Response:
    return _file(await service.agent_return_file(db, user, assignment_id, return_id, client.ip))


# ---- administrator ---------------------------------------------------------------------------


@router.get("/admin/human-checks", response_model=AdminRequestPage)
async def admin_list(
    admin: Administrator,
    db: DbSession,
    status_filter: Annotated[str | None, Query(alias="status", max_length=32)] = None,
    role: Annotated[str | None, Query(max_length=32)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> AdminRequestPage:
    role_value = None
    if role:
        try:
            role_value = role_from_display(role)
        except (KeyError, ValueError):
            role_value = None
    return await service.admin_list(
        db, status=service.parse_status(status_filter), role=role_value, q=q, page=page, size=size
    )


@router.get("/admin/human-checks/{request_id}", response_model=AdminRequestDetail)
async def admin_detail(
    request_id: uuid.UUID, admin: Administrator, db: DbSession
) -> AdminRequestDetail:
    return await service.admin_detail(db, request_id)


@router.get("/admin/human-checks/{request_id}/original", response_class=Response)
async def admin_original(
    request_id: uuid.UUID, admin: Administrator, db: DbSession, client: Client
) -> Response:
    return _file(await service.admin_original(db, admin, request_id, client.ip))


@router.get("/admin/human-checks/{request_id}/returns/{return_id}/file", response_class=Response)
async def admin_return_file(
    request_id: uuid.UUID,
    return_id: uuid.UUID,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> Response:
    return _file(await service.admin_return_file(db, admin, request_id, return_id, client.ip))


@router.get(
    "/admin/human-checks/{request_id}/eligible-agents", response_model=list[EligibleAgentOut]
)
async def eligible_agents(
    request_id: uuid.UUID, admin: Administrator, db: DbSession
) -> list[EligibleAgentOut]:
    return await service.eligible_agents(db, request_id)


@router.post("/admin/human-checks/{request_id}/assign", response_model=AdminRequestDetail)
async def assign(
    request_id: uuid.UUID, data: AssignIn, admin: Administrator, db: DbSession, client: Client
) -> AdminRequestDetail:
    return await service.assign(db, admin, request_id, data, client.ip)


@router.post("/admin/human-checks/{request_id}/unassign", response_model=AdminRequestDetail)
async def unassign(
    request_id: uuid.UUID, data: ReasonIn, admin: Administrator, db: DbSession, client: Client
) -> AdminRequestDetail:
    return await service.unassign(db, admin, request_id, data.reason, client.ip)


@router.post(
    "/admin/human-checks/{request_id}/returns/{return_id}/accept", response_model=AdminRequestDetail
)
async def accept(
    request_id: uuid.UUID,
    return_id: uuid.UUID,
    data: AcceptIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> AdminRequestDetail:
    return await service.accept(db, admin, request_id, return_id, data, client.ip)


@router.post(
    "/admin/human-checks/{request_id}/returns/{return_id}/request-revision",
    response_model=AdminRequestDetail,
)
async def request_revision(
    request_id: uuid.UUID,
    return_id: uuid.UUID,
    data: ReasonIn,
    admin: Administrator,
    db: DbSession,
    client: Client,
) -> AdminRequestDetail:
    return await service.request_revision(db, admin, request_id, return_id, data.reason, client.ip)
