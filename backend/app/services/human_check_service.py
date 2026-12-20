"""Human document checking.

Flow: an Importer or an Exporter (their own Document Center files) submits one or more
files -> one payment for the submission through the configured payment provider, the fee
fixed per file on the server -> each file becomes its own request -> the administrator assigns
it to an approved, active C&F agent -> the agent returns a corrected file with notes to the
administrator -> the administrator accepts it (request Completed, requester notified,
corrected file released) or returns it for revision.

Every check is made here, on the server. A caller who may not see a request gets 404, the same
as for a request that doesn't exist, so IDs can't be probed.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from fastapi import UploadFile
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    OPEN_HUMAN_CHECK_STATUSES,
    BusinessApplication,
    DocumentParty,
    HumanCheckAssignment,
    HumanCheckAssignmentStatus,
    HumanCheckEvent,
    HumanCheckRequest,
    HumanCheckReturn,
    HumanCheckReturnDecision,
    HumanCheckStatus,
    HumanCheckSubmission,
    ImportRequest,
    Payment,
    PaymentPurpose,
    PaymentStatus,
    Role,
    TradeDocument,
    TradeDocumentVersion,
    User,
)
from app.models.human_check import (
    human_check_assignment_seq,
    human_check_request_seq,
    human_check_submission_seq,
)
from app.schemas.application import DISPLAY_TO_PAYMENT_METHOD, PAYMENT_METHOD_TO_DISPLAY
from app.schemas.common import PORT_LABELS, TRADE_DOCUMENT_LABELS, role_display
from app.schemas.human_check import (
    AcceptIn,
    AdminAssignmentOut,
    AdminRequestDetail,
    AdminRequestPage,
    AdminRequestRow,
    AgentAssignmentOut,
    AssignIn,
    CorrectedFileOut,
    EligibleAgentOut,
    HumanCheckConfigOut,
    HumanCheckDocumentsIn,
    HumanCheckEventOut,
    HumanCheckQuoteLine,
    HumanCheckQuoteOut,
    HumanCheckRequestOut,
    HumanCheckSubmissionOut,
    HumanCheckSubmitIn,
    OrderOut,
    PaymentOut,
    RequesterOut,
    ReturnOut,
)
from app.services import audit_service, notification_service
from app.services.payments import get_provider
from app.services.trade_service import company_of, readable_document, verified_business
from app.services.uploads import read_file, store_upload

STATUS_LABELS: dict[HumanCheckStatus, str] = {
    HumanCheckStatus.SUBMITTED: "Submitted",
    HumanCheckStatus.AWAITING_ASSIGNMENT: "Awaiting Assignment",
    HumanCheckStatus.ASSIGNED: "Assigned",
    HumanCheckStatus.UNDER_REVIEW: "Under Review",
    HumanCheckStatus.SUBMITTED_TO_ADMIN: "Submitted to Administrator",
    HumanCheckStatus.REVISION_REQUIRED: "Revision Required",
    HumanCheckStatus.COMPLETED: "Completed",
    HumanCheckStatus.CANCELLED: "Cancelled",
}
DECISION_LABELS: dict[HumanCheckReturnDecision, str] = {
    HumanCheckReturnDecision.PENDING: "Awaiting administrator review",
    HumanCheckReturnDecision.ACCEPTED: "Accepted by administrator",
    HumanCheckReturnDecision.REVISION_REQUESTED: "Further correction requested",
}
REQUESTER_ROLES = (Role.IMPORTER, Role.EXPORTER)
# Statuses in which the assigned agent works on the file.
WORKING = (
    HumanCheckStatus.ASSIGNED,
    HumanCheckStatus.UNDER_REVIEW,
    HumanCheckStatus.REVISION_REQUIRED,
)
COMPLETED_MESSAGE = (
    "Your human document checking request has been completed. The document has been reviewed "
    "and corrected. You can now view and download the corrected file from your Document Center."
)


def _not_found(what: str = "Human check request") -> AppError:
    return AppError(404, "NOT_FOUND", f"{what} not found.")


def _conflict(message: str, code: str = "INVALID_STATE") -> AppError:
    return AppError(409, code, message)


async def _next_reference(db: AsyncSession, sequence: object, prefix: str) -> str:
    number = await db.scalar(select(sequence.next_value()))  # type: ignore[attr-defined]
    return f"{prefix}-{now_utc().year}-{int(number or 0):06d}"


def _move(
    db: AsyncSession,
    request: HumanCheckRequest,
    to: HumanCheckStatus,
    actor: User | None,
    note: str = "",
) -> None:
    """Change a request's status and append the event in the same transaction."""
    db.add(
        HumanCheckEvent(
            request_id=request.id,
            actor_id=actor.id if actor else None,
            actor_role=actor.role if actor else None,
            from_status=request.status,
            to_status=to,
            note=note[:2000],
        )
    )
    request.status = to


def _fee() -> tuple[int, str]:
    settings = get_settings()
    return settings.HUMAN_CHECK_FEE_MINOR, settings.HUMAN_CHECK_CURRENCY


def _requester_link(request: HumanCheckRequest) -> dict[str, str]:
    """Where the requester's Document Center shows this request."""
    if request.import_request_id is None:
        return {"page": "Documents"}
    return {"page": "Documents", "id": str(request.import_request_id)}


# ---- configuration and quote ------------------------------------------------------------------


def config() -> HumanCheckConfigOut:
    settings = get_settings()
    fee, currency = _fee()
    provider = get_provider(settings)
    return HumanCheckConfigOut(
        fee_per_file=fee,
        currency=currency,
        max_files=settings.HUMAN_CHECK_MAX_FILES,
        max_file_bytes=settings.MAX_TRADE_DOCUMENT_BYTES,
        payment_test_mode=provider.name == "mock",
        payment_provider=provider.name,
    )


@dataclass(frozen=True)
class _Requestable:
    document: TradeDocument
    version: TradeDocumentVersion
    order: ImportRequest


def _require_requester(user: User) -> None:
    if user.role not in REQUESTER_ROLES:
        raise AppError(
            403, "FORBIDDEN", "Human document checking is available to importers and exporters."
        )


async def _requestable(
    db: AsyncSession, user: User, document_ids: Sequence[uuid.UUID]
) -> list[_Requestable]:
    """The current version of each document the user may send: an importer's own Document
    Center files, or an exporter's own Document Center files."""
    _require_requester(user)
    ids = list(dict.fromkeys(document_ids))
    if len(ids) > get_settings().HUMAN_CHECK_MAX_FILES:
        limit = get_settings().HUMAN_CHECK_MAX_FILES
        raise AppError(400, "TOO_MANY_FILES", f"Send at most {limit} files at a time.")
    found: list[_Requestable] = []
    for document_id in ids:
        document, order = await readable_document(db, user, document_id)
        own = (
            document.party is DocumentParty.IMPORTER and order.importer_id == user.id
            if user.role is Role.IMPORTER
            else document.party is DocumentParty.EXPORTER and document.owner_id == user.id
        )
        if not own or document.removed_at is not None or document.current_version_id is None:
            raise _not_found("Document")
        version = await db.get(TradeDocumentVersion, document.current_version_id)
        if version is None:  # pragma: no cover - FK guarantees it
            raise _not_found("Document")
        found.append(_Requestable(document, version, order))
    open_rows = (
        await db.execute(
            select(HumanCheckRequest.reference, HumanCheckRequest.original_filename).where(
                HumanCheckRequest.requested_by == user.id,
                HumanCheckRequest.document_version_id.in_([f.version.id for f in found]),
                HumanCheckRequest.status.in_(OPEN_HUMAN_CHECK_STATUSES),
            )
        )
    ).all()
    if open_rows:
        names = ", ".join(f"{name} ({ref})" for ref, name in open_rows)
        raise _conflict(
            f"A human check is already open for: {names}. Wait for it to finish or upload a "
            "new version first.",
            "DUPLICATE_HUMAN_CHECK",
        )
    return found


async def quote(db: AsyncSession, user: User, data: HumanCheckDocumentsIn) -> HumanCheckQuoteOut:
    items = await _requestable(db, user, data.document_ids)
    fee, currency = _fee()
    return HumanCheckQuoteOut(
        lines=[
            HumanCheckQuoteLine(
                document_id=i.document.id,
                document_label=TRADE_DOCUMENT_LABELS[i.document.document_type],
                filename=i.version.original_filename,
                import_request_reference=i.order.reference,
                fee=fee,
            )
            for i in items
        ],
        file_count=len(items),
        fee_per_file=fee,
        total=fee * len(items),
        currency=currency,
        payment_test_mode=config().payment_test_mode,
    )


# ---- submission ----------------------------------------------------------------------------


async def submit(
    db: AsyncSession,
    user: User,
    data: HumanCheckSubmitIn,
    idempotency_key: str | None,
    ip: str | None,
) -> HumanCheckSubmission:
    """Create one request per file and take one payment for all of them. A repeated
    Idempotency-Key returns the first submission instead of charging again."""
    from app.services.application_service import _IDEMPOTENCY_KEY

    _require_requester(user)
    if idempotency_key is not None and not _IDEMPOTENCY_KEY.match(idempotency_key):
        message = "The Idempotency-Key header must be 1-64 letters, digits or - _ . :"
        raise AppError(400, "BAD_REQUEST", message)
    settings = get_settings()
    if data.simulate_failure and settings.PAYMENT_PROVIDER != "mock":
        raise AppError(400, "BAD_REQUEST", "simulate_failure is only available in test mode.")
    # Serialise this user's submissions so two quick clicks can't both pass the duplicate check.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    if idempotency_key is not None:
        repeated = await db.scalar(
            select(HumanCheckSubmission).where(
                HumanCheckSubmission.requested_by == user.id,
                HumanCheckSubmission.idempotency_key == idempotency_key,
            )
        )
        if repeated is not None:
            return repeated
    items = await _requestable(db, user, data.document_ids)
    fee, currency = _fee()
    total = fee * len(items)
    if data.expected_total != total:
        raise _conflict(
            f"The fee is {fee // 100:,} {currency} per file: {total // 100:,} {currency} for "
            f"{len(items)} file{'s' if len(items) != 1 else ''}. Review the total and confirm "
            "again.",
            "FEE_MISMATCH",
        )
    company = await company_of(db, user)
    submission = HumanCheckSubmission(
        reference=await _next_reference(db, human_check_submission_seq, "HCS"),
        requested_by=user.id,
        file_count=len(items),
        fee_per_file_minor=fee,
        total_fee_minor=total,
        currency=currency,
        payment_status=PaymentStatus.PENDING,
        idempotency_key=idempotency_key,
    )
    db.add(submission)
    await db.flush()
    requests: list[HumanCheckRequest] = []
    try:
        for item in items:
            request = HumanCheckRequest(
                reference=await _next_reference(db, human_check_request_seq, "HCR"),
                submission_id=submission.id,
                requested_by=user.id,
                requester_role=user.role,
                requester_company=company,
                import_request_id=item.order.id,
                document_id=item.document.id,
                document_version_id=item.version.id,
                document_label=TRADE_DOCUMENT_LABELS[item.document.document_type],
                original_filename=item.version.original_filename,
                fee_minor=fee,
                currency=currency,
                status=HumanCheckStatus.SUBMITTED,
            )
            db.add(request)
            await db.flush()
            db.add(
                HumanCheckEvent(
                    request_id=request.id,
                    actor_id=user.id,
                    actor_role=user.role,
                    from_status=None,
                    to_status=HumanCheckStatus.SUBMITTED,
                    note="Human check requested.",
                )
            )
            requests.append(request)
        await db.flush()
    except IntegrityError:  # a concurrent submission of the same file won the race
        raise _conflict(
            "A human check is already open for one of these files.", "DUPLICATE_HUMAN_CHECK"
        ) from None

    provider = get_provider(settings, simulate_failure=data.simulate_failure)
    payment = Payment(
        purpose=PaymentPurpose.HUMAN_CHECK,
        human_check_submission_id=submission.id,
        payer_id=user.id,
        is_test=provider.name == "mock",
        method=DISPLAY_TO_PAYMENT_METHOD[data.method],
        status=PaymentStatus.PENDING,
        amount_minor=total,  # fee from server settings x number of files, never from the client
        currency=currency,
        provider=provider.name,
        idempotency_key=idempotency_key,
    )
    db.add(payment)
    await db.flush()
    result = await provider.charge(payment, submission)
    payment.status = result.status
    payment.provider_ref = result.provider_ref
    payment.failure_reason = result.failure_reason
    submission.payment_status = result.status
    audit_service.record(
        db,
        {
            PaymentStatus.SUCCEEDED: "human_check.payment_succeeded",
            PaymentStatus.FAILED: "human_check.payment_failed",
            PaymentStatus.PENDING: "human_check.payment_pending",
        }[result.status],
        actor_id=user.id,
        target_user_id=user.id,
        ip=ip,
        entity_type="payment",
        entity_id=payment.id,
        details={
            "submission": submission.reference,
            "files": len(items),
            "amount_minor": total,
            "currency": currency,
            "provider": provider.name,
            "is_test": payment.is_test,
        },
    )
    if result.status is PaymentStatus.FAILED:
        for request in requests:
            _move(db, request, HumanCheckStatus.CANCELLED, user, "Payment failed.")
        await db.flush()
        message = result.failure_reason or "The payment failed. Please try again."
        raise AppError(402, "PAYMENT_FAILED", message, persist=True)
    if result.status is PaymentStatus.SUCCEEDED:
        payment.paid_at = now_utc()
        await _confirm_paid(db, submission, requests, user, ip)
    # PENDING: a gateway confirms later; the requests stay Submitted until it does.
    return submission


async def _confirm_paid(
    db: AsyncSession,
    submission: HumanCheckSubmission,
    requests: list[HumanCheckRequest],
    actor: User,
    ip: str | None,
) -> None:
    note = (
        "Payment recorded (test mode, no money moved)."
        if config().payment_test_mode
        else ("Payment confirmed.")
    )
    for request in requests:
        _move(db, request, HumanCheckStatus.AWAITING_ASSIGNMENT, actor, note)
        audit_service.record(
            db,
            "human_check.requested",
            actor_id=actor.id,
            target_user_id=actor.id,
            ip=ip,
            entity_type="human_check_request",
            entity_id=request.id,
            details={
                "reference": request.reference,
                "submission": submission.reference,
                "document_version_id": str(request.document_version_id),
                "requester_role": actor.role.value,
                "fee_minor": request.fee_minor,
            },
        )
    count = len(requests)
    first = requests[0]
    await notification_service.notify_admins(
        db,
        "human_check_submitted",
        f"New human check request{'s' if count != 1 else ''}: {count} file"
        f"{'s' if count != 1 else ''}",
        f"{first.requester_company} ({role_display(actor.role)}) sent "
        + (f"{first.original_filename}" if count == 1 else f"{count} files")
        + f" for human checking ({submission.reference}). Assign a C&F agent.",
        link={"page": "AdminHumanChecks", "id": str(first.id)},
        entity_type="human_check_submission",
        entity_id=submission.id,
        event_key="submitted",
    )


# ---- output helpers ----------------------------------------------------------------------------


# What the requester reads for steps they didn't take themselves: the administrator's internal
# notes and the assigned agent's identity stay between the administrator and the agent.
REQUESTER_NOTES: dict[HumanCheckStatus, str] = {
    HumanCheckStatus.AWAITING_ASSIGNMENT: "Waiting for the administrator to assign a C&F "
    "professional.",
    HumanCheckStatus.ASSIGNED: "A C&F professional has been assigned.",
    HumanCheckStatus.UNDER_REVIEW: "Your document is being checked.",
    HumanCheckStatus.SUBMITTED_TO_ADMIN: "The corrected file is with the administrator for review.",
    HumanCheckStatus.REVISION_REQUIRED: "The administrator asked for further corrections.",
    HumanCheckStatus.COMPLETED: "Checking and correction are complete. The corrected file is "
    "available.",
}


async def _events(
    db: AsyncSession,
    request_ids: Iterable[uuid.UUID],
    requester: dict[uuid.UUID, uuid.UUID] | None = None,
) -> dict[uuid.UUID, list[HumanCheckEventOut]]:
    """The status history. With `requester` (request id -> requester id), notes of events
    someone else made are replaced by the requester-facing text."""
    ids = list(request_ids)
    out: dict[uuid.UUID, list[HumanCheckEventOut]] = {i: [] for i in ids}
    if not ids:
        return out
    rows = await db.scalars(
        select(HumanCheckEvent)
        .where(HumanCheckEvent.request_id.in_(ids))
        .order_by(HumanCheckEvent.created_at, HumanCheckEvent.id)
    )
    for event in rows:
        note = event.note
        if requester is not None and event.actor_id != requester.get(event.request_id):
            note = REQUESTER_NOTES.get(event.to_status, "")
        out[event.request_id].append(
            HumanCheckEventOut(
                status=event.to_status.value,
                status_label=STATUS_LABELS[event.to_status],
                note=note,
                actor_role=role_display(event.actor_role) if event.actor_role else None,
                created_at=event.created_at,
            )
        )
    return out


async def _payments(
    db: AsyncSession, submission_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, Payment]:
    """The latest payment of each submission."""
    ids = list(set(submission_ids))
    if not ids:
        return {}
    rows = await db.scalars(
        select(Payment)
        .where(Payment.human_check_submission_id.in_(ids))
        .order_by(Payment.created_at)
    )
    return {p.human_check_submission_id: p for p in rows if p.human_check_submission_id}


async def _orders(
    db: AsyncSession, ids: Iterable[uuid.UUID | None]
) -> dict[uuid.UUID, ImportRequest]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = await db.scalars(select(ImportRequest).where(ImportRequest.id.in_(wanted)))
    return {r.id: r for r in rows}


def _return_out(row: HumanCheckReturn) -> ReturnOut:
    return ReturnOut(
        id=row.id,
        version=row.version,
        filename=row.original_filename,
        size=row.size_bytes,
        content_type=row.content_type,
        notes=row.notes,
        submitted_at=row.submitted_at,
        decision=row.decision.value,
        decision_label=DECISION_LABELS[row.decision],
        decision_note=row.decision_note,
        decided_at=row.decided_at,
    )


async def requester_out(
    db: AsyncSession, requests: Sequence[HumanCheckRequest]
) -> list[HumanCheckRequestOut]:
    if not requests:
        return []
    events = await _events(db, [r.id for r in requests], {r.id: r.requested_by for r in requests})
    submissions = {
        s.id: s
        for s in await db.scalars(
            select(HumanCheckSubmission).where(
                HumanCheckSubmission.id.in_({r.submission_id for r in requests})
            )
        )
    }
    payments = await _payments(db, submissions)
    orders = await _orders(db, [r.import_request_id for r in requests])
    accepted_ids = [r.accepted_return_id for r in requests if r.accepted_return_id]
    accepted = (
        {
            row.id: row
            for row in await db.scalars(
                select(HumanCheckReturn).where(HumanCheckReturn.id.in_(accepted_ids))
            )
        }
        if accepted_ids
        else {}
    )
    out: list[HumanCheckRequestOut] = []
    for r in requests:
        submission = submissions[r.submission_id]
        payment = payments.get(submission.id)
        corrected = None
        # The corrected file exists for the requester only once the administrator completed it.
        if r.status is HumanCheckStatus.COMPLETED and r.accepted_return_id in accepted:
            row = accepted[r.accepted_return_id]
            corrected = CorrectedFileOut(
                return_id=row.id,
                filename=row.original_filename,
                size=row.size_bytes,
                content_type=row.content_type,
                accepted_at=row.decided_at,
            )
        order = orders.get(r.import_request_id) if r.import_request_id else None
        out.append(
            HumanCheckRequestOut(
                id=r.id,
                reference=r.reference,
                submission_reference=submission.reference,
                document_id=r.document_id,
                document_version_id=r.document_version_id,
                document_label=r.document_label,
                filename=r.original_filename,
                import_request_id=r.import_request_id,
                import_request_reference=order.reference if order else None,
                fee=r.fee_minor,
                currency=r.currency,
                payment_status=submission.payment_status.value,
                payment_is_test=bool(payment and payment.is_test),
                status=r.status.value,
                status_label=STATUS_LABELS[r.status],
                submitted_at=r.submitted_at,
                completed_at=r.completed_at,
                corrected_file=corrected,
                events=events[r.id],
            )
        )
    return out


async def submission_out(
    db: AsyncSession, submission: HumanCheckSubmission
) -> HumanCheckSubmissionOut:
    requests = list(
        await db.scalars(
            select(HumanCheckRequest)
            .where(HumanCheckRequest.submission_id == submission.id)
            .order_by(HumanCheckRequest.reference)
        )
    )
    payment = (await _payments(db, [submission.id])).get(submission.id)
    return HumanCheckSubmissionOut(
        id=submission.id,
        reference=submission.reference,
        file_count=submission.file_count,
        fee_per_file=submission.fee_per_file_minor,
        total=submission.total_fee_minor,
        currency=submission.currency,
        payment_status=submission.payment_status.value,
        payment_is_test=bool(payment and payment.is_test),
        requests=await requester_out(db, requests),
    )


# ---- requester -----------------------------------------------------------------------------


async def list_mine(
    db: AsyncSession, user: User, import_request_id: uuid.UUID | None = None
) -> list[HumanCheckRequestOut]:
    _require_requester(user)
    stmt = select(HumanCheckRequest).where(HumanCheckRequest.requested_by == user.id)
    if import_request_id is not None:
        stmt = stmt.where(HumanCheckRequest.import_request_id == import_request_id)
    rows = list(await db.scalars(stmt.order_by(HumanCheckRequest.submitted_at.desc()).limit(500)))
    return await requester_out(db, rows)


async def _own_request(db: AsyncSession, user: User, request_id: uuid.UUID) -> HumanCheckRequest:
    _require_requester(user)
    request = await db.scalar(
        select(HumanCheckRequest).where(
            HumanCheckRequest.id == request_id, HumanCheckRequest.requested_by == user.id
        )
    )
    if request is None:
        raise _not_found()
    return request


async def get_mine(db: AsyncSession, user: User, request_id: uuid.UUID) -> HumanCheckRequestOut:
    return (await requester_out(db, [await _own_request(db, user, request_id)]))[0]


async def _original(
    db: AsyncSession, request: HumanCheckRequest, reader: User, ip: str | None
) -> tuple[bytes, str, str]:
    version = await db.get(TradeDocumentVersion, request.document_version_id)
    if version is None:  # pragma: no cover - FK RESTRICT keeps it
        raise _not_found("File")
    data = await read_file(version.storage_key)
    audit_service.record(
        db,
        "human_check.original_downloaded",
        actor_id=reader.id,
        target_user_id=request.requested_by,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={"reference": request.reference, "reader_role": reader.role.value},
    )
    return data, version.content_type, version.original_filename


async def _return_file(
    db: AsyncSession,
    request: HumanCheckRequest,
    row: HumanCheckReturn,
    reader: User,
    ip: str | None,
) -> tuple[bytes, str, str]:
    data = await read_file(row.storage_key)
    audit_service.record(
        db,
        "human_check.corrected_downloaded",
        actor_id=reader.id,
        target_user_id=request.requested_by,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={
            "reference": request.reference,
            "return_version": row.version,
            "reader_role": reader.role.value,
        },
    )
    return data, row.content_type, row.original_filename


async def requester_original(
    db: AsyncSession, user: User, request_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    request = await _own_request(db, user, request_id)
    # Still bound by the Document Center's own rule (e.g. an agent whose case ended).
    await readable_document(db, user, request.document_id)
    return await _original(db, request, user, ip)


async def requester_corrected(
    db: AsyncSession, user: User, request_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    request = await _own_request(db, user, request_id)
    if request.status is not HumanCheckStatus.COMPLETED or request.accepted_return_id is None:
        raise _not_found("Corrected file")
    row = await db.get(HumanCheckReturn, request.accepted_return_id)
    if row is None:  # pragma: no cover
        raise _not_found("Corrected file")
    return await _return_file(db, request, row, user, ip)


# ---- assigned C&F agent ----------------------------------------------------------------------


def _require_agent(user: User) -> None:
    if user.role is not Role.CNF_AGENT:
        raise AppError(403, "FORBIDDEN", "Human check assignments are for C&F agents.")


async def _own_assignment(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, *, for_update: bool = False
) -> tuple[HumanCheckAssignment, HumanCheckRequest]:
    """Only the agent it is assigned to; a withdrawn assignment is gone for them."""
    _require_agent(user)
    stmt = select(HumanCheckAssignment).where(
        HumanCheckAssignment.id == assignment_id,
        HumanCheckAssignment.agent_id == user.id,
        HumanCheckAssignment.status != HumanCheckAssignmentStatus.CANCELLED,
    )
    if for_update:
        stmt = stmt.with_for_update()
    assignment = await db.scalar(stmt)
    if assignment is None:
        raise _not_found("Assignment")
    request_stmt = select(HumanCheckRequest).where(HumanCheckRequest.id == assignment.request_id)
    if for_update:
        request_stmt = request_stmt.with_for_update()
    request = await db.scalar(request_stmt)
    if request is None:  # pragma: no cover
        raise _not_found("Assignment")
    return assignment, request


async def _agent_out(
    db: AsyncSession, pairs: Sequence[tuple[HumanCheckAssignment, HumanCheckRequest]]
) -> list[AgentAssignmentOut]:
    if not pairs:
        return []
    requesters = {
        u.id: u
        for u in await db.scalars(
            select(User).where(User.id.in_({r.requested_by for _, r in pairs}))
        )
    }
    versions = {
        v.id: v
        for v in await db.scalars(
            select(TradeDocumentVersion).where(
                TradeDocumentVersion.id.in_({r.document_version_id for _, r in pairs})
            )
        )
    }
    orders = await _orders(db, [r.import_request_id for _, r in pairs])
    returns: dict[uuid.UUID, list[ReturnOut]] = {a.id: [] for a, _ in pairs}
    for row in await db.scalars(
        select(HumanCheckReturn)
        .where(HumanCheckReturn.assignment_id.in_(returns))
        .order_by(HumanCheckReturn.version)
    ):
        returns[row.assignment_id].append(_return_out(row))
    today = now_utc().date()
    out = []
    for a, r in pairs:
        active = a.status is HumanCheckAssignmentStatus.ACTIVE
        requester = requesters.get(r.requested_by)
        order = orders.get(r.import_request_id) if r.import_request_id else None
        out.append(
            AgentAssignmentOut(
                id=a.id,
                reference=a.reference,
                request_id=r.id,
                request_reference=r.reference,
                document_label=r.document_label,
                filename=r.original_filename,
                original_size=versions[r.document_version_id].size_bytes,
                requester_name=requester.full_name if requester else "Former user",
                requester_company=r.requester_company,
                requester_role=role_display(r.requester_role),
                import_request_reference=order.reference if order else None,
                assigned_at=a.assigned_at,
                deadline=a.deadline,
                overdue=bool(active and a.deadline and a.deadline < today),
                instructions=a.instructions,
                assignment_status=a.status.value,
                status=r.status.value,
                status_label=STATUS_LABELS[r.status],
                can_start=active and r.status is HumanCheckStatus.ASSIGNED,
                can_submit=active and r.status in WORKING,
                returns=returns[a.id],
            )
        )
    return out


async def agent_list(db: AsyncSession, user: User) -> list[AgentAssignmentOut]:
    _require_agent(user)
    rows = (
        await db.execute(
            select(HumanCheckAssignment, HumanCheckRequest)
            .join(HumanCheckRequest, HumanCheckRequest.id == HumanCheckAssignment.request_id)
            .where(
                HumanCheckAssignment.agent_id == user.id,
                HumanCheckAssignment.status != HumanCheckAssignmentStatus.CANCELLED,
            )
            .order_by(HumanCheckAssignment.assigned_at.desc())
            .limit(500)
        )
    ).all()
    return await _agent_out(db, [(a, r) for a, r in rows])


async def agent_get(db: AsyncSession, user: User, assignment_id: uuid.UUID) -> AgentAssignmentOut:
    return (await _agent_out(db, [await _own_assignment(db, user, assignment_id)]))[0]


async def agent_start(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, ip: str | None
) -> AgentAssignmentOut:
    assignment, request = await _own_assignment(db, user, assignment_id, for_update=True)
    if assignment.status is not HumanCheckAssignmentStatus.ACTIVE or request.status is not (
        HumanCheckStatus.ASSIGNED
    ):
        raise _conflict("This check has already been started.")
    assignment.started_at = now_utc()
    _move(db, request, HumanCheckStatus.UNDER_REVIEW, user, "C&F agent started checking.")
    audit_service.record(
        db,
        "human_check.review_started",
        actor_id=user.id,
        target_user_id=request.requested_by,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={"reference": request.reference, "assignment": assignment.reference},
    )
    await db.flush()
    return await agent_get(db, user, assignment_id)


async def agent_original(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    assignment, request = await _own_assignment(db, user, assignment_id)
    # Access ends when the work ends.
    if assignment.status is not HumanCheckAssignmentStatus.ACTIVE:
        raise _not_found("File")
    return await _original(db, request, user, ip)


async def agent_return_file(
    db: AsyncSession, user: User, assignment_id: uuid.UUID, return_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    assignment, request = await _own_assignment(db, user, assignment_id)
    row = await db.scalar(
        select(HumanCheckReturn).where(
            HumanCheckReturn.id == return_id, HumanCheckReturn.assignment_id == assignment.id
        )
    )
    if row is None:
        raise _not_found("File")
    return await _return_file(db, request, row, user, ip)


async def agent_submit(
    db: AsyncSession,
    user: User,
    assignment_id: uuid.UUID,
    upload: UploadFile,
    notes: str,
    ip: str | None,
) -> AgentAssignmentOut:
    """Upload the corrected file with checking notes; it goes to the administrator only."""
    notes = notes.strip()
    if len(notes) < 3:
        message = "Explain what you checked and corrected (at least 3 characters)."
        raise AppError(422, "VALIDATION_ERROR", message, {"notes": message})
    if len(notes) > 4000:
        message = "Keep the notes under 4,000 characters."
        raise AppError(422, "VALIDATION_ERROR", message, {"notes": message})
    assignment, request = await _own_assignment(db, user, assignment_id, for_update=True)
    if assignment.status is not HumanCheckAssignmentStatus.ACTIVE or request.status not in WORKING:
        raise _conflict(
            "A corrected file can't be submitted now: it is waiting for the administrator's "
            "review or the check is closed."
        )
    stored = await store_upload(
        db,
        upload,
        key_prefix=f"human-checks/{request.id}/corrected",
        max_bytes=get_settings().MAX_TRADE_DOCUMENT_BYTES,
    )
    last = await db.scalar(
        select(func.max(HumanCheckReturn.version)).where(HumanCheckReturn.request_id == request.id)
    )
    row = HumanCheckReturn(
        request_id=request.id,
        assignment_id=assignment.id,
        version=int(last or 0) + 1,
        storage_key=stored.key,
        original_filename=stored.filename,
        content_type=stored.content_type,
        size_bytes=stored.size,
        sha256=stored.sha256,
        notes=notes,
        submitted_by=user.id,
        decision=HumanCheckReturnDecision.PENDING,
    )
    db.add(row)
    if request.status is HumanCheckStatus.ASSIGNED:
        assignment.started_at = now_utc()
        _move(db, request, HumanCheckStatus.UNDER_REVIEW, user, "C&F agent started checking.")
    _move(
        db,
        request,
        HumanCheckStatus.SUBMITTED_TO_ADMIN,
        user,
        f"Corrected file v{row.version} submitted to the administrator.",
    )
    await db.flush()
    audit_service.record(
        db,
        "human_check.corrected_submitted",
        actor_id=user.id,
        target_user_id=request.requested_by,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={
            "reference": request.reference,
            "assignment": assignment.reference,
            "return_version": row.version,
            "sha256": stored.sha256,
        },
    )
    await notification_service.notify_admins(
        db,
        "human_check_returned",
        f"Corrected file received: {request.reference}",
        f"{assignment.agent_company} returned a corrected {request.document_label} "
        f"(v{row.version}) for review.",
        link={"page": "AdminHumanChecks", "id": str(request.id)},
        entity_type="human_check_request",
        entity_id=request.id,
        event_key=f"returned:{row.version}",
    )
    return await agent_get(db, user, assignment_id)


# ---- administrator ---------------------------------------------------------------------------


def _admin_filter(
    stmt: Select,  # type: ignore[type-arg]
    status: HumanCheckStatus | None,
    role: Role | None,
    q: str | None,
) -> Select:  # type: ignore[type-arg]
    if status is not None:
        stmt = stmt.where(HumanCheckRequest.status == status)
    if role is not None:
        stmt = stmt.where(HumanCheckRequest.requester_role == role)
    if q:
        pattern = f"%{q.strip().replace('%', '').replace('_', '')}%"
        stmt = stmt.where(
            or_(
                HumanCheckRequest.reference.ilike(pattern),
                HumanCheckRequest.original_filename.ilike(pattern),
                HumanCheckRequest.requester_company.ilike(pattern),
                HumanCheckRequest.document_label.ilike(pattern),
            )
        )
    return stmt


async def _admin_rows(
    db: AsyncSession, requests: Sequence[HumanCheckRequest]
) -> list[AdminRequestRow]:
    if not requests:
        return []
    ids = [r.id for r in requests]
    users = {
        u.id: u
        for u in await db.scalars(
            select(User).where(User.id.in_({r.requested_by for r in requests}))
        )
    }
    active = {
        a.request_id: a
        for a in await db.scalars(
            select(HumanCheckAssignment)
            .where(
                HumanCheckAssignment.request_id.in_(ids),
                HumanCheckAssignment.status != HumanCheckAssignmentStatus.CANCELLED,
            )
            .order_by(HumanCheckAssignment.assigned_at)
        )
    }
    pending = set(
        await db.scalars(
            select(HumanCheckReturn.request_id).where(
                HumanCheckReturn.request_id.in_(ids),
                HumanCheckReturn.decision == HumanCheckReturnDecision.PENDING,
            )
        )
    )
    submissions = {
        s.id: s
        for s in await db.scalars(
            select(HumanCheckSubmission).where(
                HumanCheckSubmission.id.in_({r.submission_id for r in requests})
            )
        )
    }
    payments = await _payments(db, submissions)
    orders = await _orders(db, [r.import_request_id for r in requests])
    rows = []
    for r in requests:
        user = users.get(r.requested_by)
        assignment = active.get(r.id)
        payment = payments.get(r.submission_id)
        order = orders.get(r.import_request_id) if r.import_request_id else None
        rows.append(
            AdminRequestRow(
                id=r.id,
                reference=r.reference,
                document_label=r.document_label,
                filename=r.original_filename,
                requester_id=r.requested_by,
                requester_name=user.full_name if user else "Former user",
                requester_company=r.requester_company,
                requester_role=role_display(r.requester_role),
                import_request_id=r.import_request_id,
                import_request_reference=order.reference if order else None,
                submitted_at=r.submitted_at,
                fee=r.fee_minor,
                currency=r.currency,
                payment_status=submissions[r.submission_id].payment_status.value,
                payment_is_test=bool(payment and payment.is_test),
                status=r.status.value,
                status_label=STATUS_LABELS[r.status],
                assigned_agent=assignment.agent_company if assignment else None,
                assignment_reference=assignment.reference if assignment else None,
                deadline=assignment.deadline if assignment else None,
                has_pending_return=r.id in pending,
            )
        )
    return rows


async def admin_list(
    db: AsyncSession,
    *,
    status: HumanCheckStatus | None = None,
    role: Role | None = None,
    q: str | None = None,
    page: int = 1,
    size: int = 25,
) -> AdminRequestPage:
    size = max(1, min(size, 100))
    page = max(1, page)
    base = _admin_filter(select(HumanCheckRequest), status, role, q)
    total = await db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        await db.scalars(
            base.order_by(HumanCheckRequest.submitted_at.desc(), HumanCheckRequest.reference.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    )
    counts_stmt = _admin_filter(
        select(HumanCheckRequest.status, func.count()).group_by(HumanCheckRequest.status),
        None,
        role,
        q,
    )
    counts = {s.value: 0 for s in HumanCheckStatus}
    for s, n in (await db.execute(counts_stmt)).all():
        counts[s.value] = n
    return AdminRequestPage(
        items=await _admin_rows(db, rows), total=total, page=page, size=size, counts=counts
    )


async def _admin_request(
    db: AsyncSession, request_id: uuid.UUID, *, for_update: bool = False
) -> HumanCheckRequest:
    stmt = select(HumanCheckRequest).where(HumanCheckRequest.id == request_id)
    if for_update:
        stmt = stmt.with_for_update()
    request = await db.scalar(stmt)
    if request is None:
        raise _not_found()
    return request


async def _active_assignment(
    db: AsyncSession, request: HumanCheckRequest, *, for_update: bool = False
) -> HumanCheckAssignment | None:
    stmt = select(HumanCheckAssignment).where(
        HumanCheckAssignment.request_id == request.id,
        HumanCheckAssignment.status == HumanCheckAssignmentStatus.ACTIVE,
    )
    if for_update:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def admin_detail(db: AsyncSession, request_id: uuid.UUID) -> AdminRequestDetail:
    request = await _admin_request(db, request_id)
    row = (await _admin_rows(db, [request]))[0]
    requester = await db.get(User, request.requested_by)
    version = await db.get(TradeDocumentVersion, request.document_version_id)
    order = (
        await db.get(ImportRequest, request.import_request_id)
        if request.import_request_id
        else None
    )
    submission = await db.get(HumanCheckSubmission, request.submission_id)
    if submission is None or version is None:  # pragma: no cover - FK RESTRICT keeps both
        raise _not_found()
    payment = (await _payments(db, [submission.id])).get(submission.id)
    assignments = list(
        await db.scalars(
            select(HumanCheckAssignment)
            .where(HumanCheckAssignment.request_id == request.id)
            .order_by(HumanCheckAssignment.assigned_at)
        )
    )
    people = (
        {
            u.id: u
            for u in await db.scalars(
                select(User).where(
                    User.id.in_(
                        {a.agent_id for a in assignments}
                        | {a.assigned_by for a in assignments if a.assigned_by}
                    )
                )
            )
        }
        if assignments
        else {}
    )
    returns = list(
        await db.scalars(
            select(HumanCheckReturn)
            .where(HumanCheckReturn.request_id == request.id)
            .order_by(HumanCheckReturn.version)
        )
    )
    active = next((a for a in assignments if a.status is HumanCheckAssignmentStatus.ACTIVE), None)
    pending = any(r.decision is HumanCheckReturnDecision.PENDING for r in returns)
    return AdminRequestDetail(
        **row.model_dump(),
        original_size=version.size_bytes,
        original_content_type=version.content_type,
        requester=RequesterOut(
            id=request.requested_by,
            name=requester.full_name if requester else "Former user",
            email=requester.email if requester else "",
            phone=requester.phone if requester else None,
            company=request.requester_company,
            role=role_display(request.requester_role),
        ),
        order=OrderOut(
            id=order.id,
            reference=order.reference,
            title=order.title,
            importer_company=order.importer_company,
            port_of_entry=PORT_LABELS[order.port_of_entry],
            origin_country=order.origin_country,
            status=order.status.value,
        )
        if order
        else None,
        payment=PaymentOut(
            submission_reference=submission.reference,
            status=submission.payment_status.value,
            is_test=bool(payment and payment.is_test),
            provider=payment.provider if payment else None,
            provider_ref=payment.provider_ref if payment else None,
            method=PAYMENT_METHOD_TO_DISPLAY[payment.method] if payment else None,
            amount=request.fee_minor,
            currency=request.currency,
            paid_at=payment.paid_at if payment else None,
            file_count=submission.file_count,
        ),
        assignments=[
            AdminAssignmentOut(
                id=a.id,
                reference=a.reference,
                agent_id=a.agent_id,
                agent_name=people[a.agent_id].full_name if a.agent_id in people else "Former user",
                agent_company=a.agent_company,
                status=a.status.value,
                deadline=a.deadline,
                instructions=a.instructions,
                assigned_by=people[a.assigned_by].full_name
                if a.assigned_by and a.assigned_by in people
                else None,
                assigned_at=a.assigned_at,
                started_at=a.started_at,
                cancelled_at=a.cancelled_at,
                cancel_reason=a.cancel_reason,
            )
            for a in assignments
        ],
        returns=[_return_out(r) for r in returns],
        events=(await _events(db, [request.id]))[request.id],
        can_assign=request.status is HumanCheckStatus.AWAITING_ASSIGNMENT and active is None,
        can_unassign=active is not None and request.status in WORKING,
        can_decide=request.status is HumanCheckStatus.SUBMITTED_TO_ADMIN and pending,
    )


async def admin_original(
    db: AsyncSession, admin: User, request_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    return await _original(db, await _admin_request(db, request_id), admin, ip)


async def admin_return_file(
    db: AsyncSession, admin: User, request_id: uuid.UUID, return_id: uuid.UUID, ip: str | None
) -> tuple[bytes, str, str]:
    request = await _admin_request(db, request_id)
    row = await db.scalar(
        select(HumanCheckReturn).where(
            HumanCheckReturn.id == return_id, HumanCheckReturn.request_id == request.id
        )
    )
    if row is None:
        raise _not_found("File")
    return await _return_file(db, request, row, admin, ip)


def _eligible_agents_stmt(request: HumanCheckRequest) -> Select:  # type: ignore[type-arg]
    """Registered, approved, active C&F agents - never the requester themselves."""
    return select(User).where(verified_business(Role.CNF_AGENT), User.id != request.requested_by)


async def eligible_agents(db: AsyncSession, request_id: uuid.UUID) -> list[EligibleAgentOut]:
    request = await _admin_request(db, request_id)
    agents = list(
        await db.scalars(_eligible_agents_stmt(request).order_by(User.company_name, User.email))
    )
    if not agents:
        return []
    ids = [a.id for a in agents]
    applications = {
        app.user_id: app
        for app in await db.scalars(
            select(BusinessApplication).where(BusinessApplication.user_id.in_(ids))
        )
    }
    load = dict(
        (
            await db.execute(
                select(HumanCheckAssignment.agent_id, func.count())
                .where(
                    HumanCheckAssignment.agent_id.in_(ids),
                    HumanCheckAssignment.status == HumanCheckAssignmentStatus.ACTIVE,
                )
                .group_by(HumanCheckAssignment.agent_id)
            )
        ).all()
    )
    return [
        EligibleAgentOut(
            id=a.id,
            name=a.full_name,
            company=(applications[a.id].company_name if a.id in applications else None)
            or a.company_name
            or a.full_name,
            customs_station=applications[a.id].customs_station if a.id in applications else None,
            active_checks=int(load.get(a.id, 0)),
        )
        for a in agents
    ]


async def assign(
    db: AsyncSession, admin: User, request_id: uuid.UUID, data: AssignIn, ip: str | None
) -> AdminRequestDetail:
    request = await _admin_request(db, request_id, for_update=True)
    if request.status is not HumanCheckStatus.AWAITING_ASSIGNMENT:
        raise _conflict(
            f"This request is {STATUS_LABELS[request.status].lower()}; only requests awaiting "
            "assignment can be assigned."
        )
    if await _active_assignment(db, request) is not None:
        raise _conflict("This request is already assigned.", "ALREADY_ASSIGNED")
    if data.agent_id == request.requested_by:
        message = "The requester can't check their own document. Choose another C&F agent."
        raise AppError(422, "VALIDATION_ERROR", message, {"agent_id": message})
    agent = await db.scalar(_eligible_agents_stmt(request).where(User.id == data.agent_id))
    if agent is None:
        message = "Choose a registered, approved and active C&F agent."
        raise AppError(422, "VALIDATION_ERROR", message, {"agent_id": message})
    if data.deadline is not None and data.deadline < now_utc().date():
        message = "The deadline can't be in the past."
        raise AppError(422, "VALIDATION_ERROR", message, {"deadline": message})
    assignment = HumanCheckAssignment(
        reference=await _next_reference(db, human_check_assignment_seq, "HCA"),
        request_id=request.id,
        agent_id=agent.id,
        agent_company=await company_of(db, agent),
        assigned_by=admin.id,
        status=HumanCheckAssignmentStatus.ACTIVE,
        deadline=data.deadline,
        instructions=data.instructions,
    )
    db.add(assignment)
    _move(
        db,
        request,
        HumanCheckStatus.ASSIGNED,
        admin,
        f"Assigned to {assignment.agent_company} ({assignment.reference}).",
    )
    try:
        await db.flush()
    except IntegrityError:
        raise _conflict("This request is already assigned.", "ALREADY_ASSIGNED") from None
    audit_service.record(
        db,
        "human_check.assigned",
        actor_id=admin.id,
        target_user_id=agent.id,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={
            "reference": request.reference,
            "assignment": assignment.reference,
            "deadline": data.deadline.isoformat() if data.deadline else None,
        },
    )
    deadline = f" Deadline: {data.deadline:%d %b %Y}." if data.deadline else ""
    await notification_service.notify(
        db,
        [agent.id],
        "human_check_assigned",
        f"New human check assignment: {assignment.reference}",
        f"Check and correct {request.document_label} ({request.original_filename}) and return "
        f"the corrected file to the administrator.{deadline}",
        link={"page": "HumanChecks", "id": str(assignment.id)},
        entity_type="human_check_assignment",
        entity_id=assignment.id,
        event_key="assigned",
    )
    return await admin_detail(db, request.id)


async def unassign(
    db: AsyncSession, admin: User, request_id: uuid.UUID, reason: str, ip: str | None
) -> AdminRequestDetail:
    """Withdraw the assignment (agent unavailable, overdue) so another agent can be chosen."""
    request = await _admin_request(db, request_id, for_update=True)
    assignment = await _active_assignment(db, request, for_update=True)
    if assignment is None or request.status not in WORKING:
        raise _conflict(
            "Only an assignment that is being worked on can be withdrawn. Decide on a returned "
            "file first."
        )
    assignment.status = HumanCheckAssignmentStatus.CANCELLED
    assignment.cancelled_at = now_utc()
    assignment.cancel_reason = reason
    _move(
        db,
        request,
        HumanCheckStatus.AWAITING_ASSIGNMENT,
        admin,
        f"Assignment {assignment.reference} withdrawn: {reason}",
    )
    await db.flush()
    audit_service.record(
        db,
        "human_check.unassigned",
        actor_id=admin.id,
        target_user_id=assignment.agent_id,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={"reference": request.reference, "assignment": assignment.reference},
    )
    await notification_service.notify(
        db,
        [assignment.agent_id],
        "human_check_update",
        f"Human check assignment withdrawn: {assignment.reference}",
        f"The administrator withdrew this assignment: {reason}",
        link={"page": "HumanChecks"},
        entity_type="human_check_assignment",
        entity_id=assignment.id,
        event_key="withdrawn",
    )
    return await admin_detail(db, request.id)


async def _pending_return(
    db: AsyncSession, request: HumanCheckRequest, return_id: uuid.UUID
) -> tuple[HumanCheckReturn, HumanCheckAssignment]:
    if request.status is not HumanCheckStatus.SUBMITTED_TO_ADMIN:
        raise _conflict("There is no corrected file waiting for your review.")
    row = await db.scalar(
        select(HumanCheckReturn)
        .where(HumanCheckReturn.id == return_id, HumanCheckReturn.request_id == request.id)
        .with_for_update()
    )
    if row is None:
        raise _not_found("Corrected file")
    if row.decision is not HumanCheckReturnDecision.PENDING:
        raise _conflict("This corrected file has already been reviewed.")
    assignment = await _active_assignment(db, request, for_update=True)
    if assignment is None or assignment.id != row.assignment_id:
        raise _conflict("This corrected file belongs to a withdrawn assignment.")
    return row, assignment


async def accept(
    db: AsyncSession,
    admin: User,
    request_id: uuid.UUID,
    return_id: uuid.UUID,
    data: AcceptIn,
    ip: str | None,
) -> AdminRequestDetail:
    request = await _admin_request(db, request_id, for_update=True)
    row, assignment = await _pending_return(db, request, return_id)
    now = now_utc()
    row.decision = HumanCheckReturnDecision.ACCEPTED
    row.decision_note = data.note or None
    row.decided_by = admin.id
    row.decided_at = now
    assignment.status = HumanCheckAssignmentStatus.COMPLETED
    request.accepted_return_id = row.id
    request.completed_at = now
    request.completed_by = admin.id
    _move(
        db,
        request,
        HumanCheckStatus.COMPLETED,
        admin,
        f"Corrected file v{row.version} approved; requester notified."
        + (f" Note: {data.note}" if data.note else ""),
    )
    await db.flush()
    audit_service.record(
        db,
        "human_check.completed",
        actor_id=admin.id,
        target_user_id=request.requested_by,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={
            "reference": request.reference,
            "assignment": assignment.reference,
            "return_version": row.version,
        },
    )
    await notification_service.notify(
        db,
        [request.requested_by],
        "human_check_completed",
        f"Human check completed: {request.document_label}",
        COMPLETED_MESSAGE,
        link=_requester_link(request),
        entity_type="human_check_request",
        entity_id=request.id,
        event_key="completed",
    )
    await notification_service.notify(
        db,
        [assignment.agent_id],
        "human_check_update",
        f"Corrected file accepted: {assignment.reference}",
        f"The administrator accepted your corrected {request.document_label} (v{row.version}).",
        link={"page": "HumanChecks", "id": str(assignment.id)},
        entity_type="human_check_assignment",
        entity_id=assignment.id,
        event_key="accepted",
    )
    return await admin_detail(db, request.id)


async def request_revision(
    db: AsyncSession,
    admin: User,
    request_id: uuid.UUID,
    return_id: uuid.UUID,
    reason: str,
    ip: str | None,
) -> AdminRequestDetail:
    request = await _admin_request(db, request_id, for_update=True)
    row, assignment = await _pending_return(db, request, return_id)
    row.decision = HumanCheckReturnDecision.REVISION_REQUESTED
    row.decision_note = reason
    row.decided_by = admin.id
    row.decided_at = now_utc()
    _move(
        db,
        request,
        HumanCheckStatus.REVISION_REQUIRED,
        admin,
        f"Corrected file v{row.version} returned for further correction: {reason}",
    )
    await db.flush()
    audit_service.record(
        db,
        "human_check.revision_requested",
        actor_id=admin.id,
        target_user_id=assignment.agent_id,
        ip=ip,
        entity_type="human_check_request",
        entity_id=request.id,
        details={
            "reference": request.reference,
            "assignment": assignment.reference,
            "return_version": row.version,
        },
    )
    await notification_service.notify(
        db,
        [assignment.agent_id],
        "human_check_update",
        f"Further correction requested: {assignment.reference}",
        f"The administrator returned v{row.version} of {request.document_label}: {reason}",
        link={"page": "HumanChecks", "id": str(assignment.id)},
        entity_type="human_check_assignment",
        entity_id=assignment.id,
        event_key=f"revision:{row.version}",
    )
    return await admin_detail(db, request.id)


def parse_status(value: str | None) -> HumanCheckStatus | None:
    if not value:
        return None
    try:
        return HumanCheckStatus(value)
    except ValueError:
        raise AppError(400, "BAD_REQUEST", "Unknown status filter.") from None
