from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.deps import CurrentUser
from app.core.errors import AppError
from app.core.rate_limit import enforce
from app.services import compliance_assistant as assistant

router = APIRouter(prefix="/compliance", tags=["compliance"])
LIMITS = ["10/minute", "100/day"]


class ChecklistIn(BaseModel):
    direction: Literal["import", "export"] = "import"
    product: str = Field(default="", max_length=200)
    hs_code: str = Field(default="", max_length=20)
    country: str = Field(default="", max_length=80)


class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class RequirementDocument(BaseModel):
    name: str
    issued_by: str
    note: str


class ComplianceAnswer(BaseModel):
    summary: str
    documents: list[RequirementDocument]
    notes: list[str]
    sources: list[str]
    model: str


async def _run(fn, *args: str) -> ComplianceAnswer:  # type: ignore[no-untyped-def]
    try:
        return ComplianceAnswer(**await run_in_threadpool(fn, *args))
    except assistant.AssistantUnavailable as exc:
        raise AppError(503, "AI_UNAVAILABLE", str(exc)) from exc


@router.post("/checklist", response_model=ComplianceAnswer)
async def checklist(data: ChecklistIn, user: CurrentUser) -> ComplianceAnswer:
    if not (data.product.strip() or data.hs_code.strip()):
        raise AppError(422, "VALIDATION_ERROR", "Enter a product or an HS code.")
    enforce("compliance_ai", LIMITS, f"user:{user.id}")
    return await _run(
        assistant.checklist,
        data.direction,
        data.product.strip(),
        data.hs_code.strip(),
        data.country.strip(),
    )


@router.post("/ask", response_model=ComplianceAnswer)
async def ask(data: AskIn, user: CurrentUser) -> ComplianceAnswer:
    enforce("compliance_ai", LIMITS, f"user:{user.id}")
    return await _run(assistant.ask, data.question.strip())
