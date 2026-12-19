"""C&F agent reviews and complaints/disputes, for the parties and for administrators."""

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AssignmentStatus,
    CnfAssignment,
    CnfReview,
    Complaint,
    ComplaintCategory,
    ComplaintEvent,
    ComplaintStatus,
    ImportRequest,
    ImportRequestExporter,
    Role,
    User,
)
from app.schemas.trade import ComplaintIn, ComplaintOut, ReviewIn
from app.services import audit_service, notification_service
from app.services.assignment_service import importer_assignment


async def create_review(
    db: AsyncSession, importer: User, assignment_id: uuid.UUID, data: ReviewIn, ip: str | None
) -> CnfReview:
    assignment = await importer_assignment(db, importer, assignment_id, for_update=True)
    if assignment.status is not AssignmentStatus.COMPLETED:
        raise AppError(
            409, "REVIEW_NOT_ALLOWED", "You can review your agent once the clearance is completed."
        )
    existing = await db.scalar(select(CnfReview.id).where(CnfReview.assignment_id == assignment.id))
    if existing is not None:
        raise AppError(409, "REVIEW_ALREADY_EXISTS", "You have already reviewed this assignment.")
    review = CnfReview(
        assignment_id=assignment.id,
        importer_id=importer.id,
        agent_id=assignment.agent_id,
        rating=data.rating,
        comment=data.comment,
    )
    db.add(review)
    try:
        await db.flush()
    except IntegrityError:  # a concurrent second review hit the unique constraint
        raise AppError(
            409, "REVIEW_ALREADY_EXISTS", "You have already reviewed this assignment."
        ) from None
    audit_service.record(
        db,
        "trade.review_created",
        actor_id=importer.id,
        target_user_id=assignment.agent_id,
        ip=ip,
        entity_type="review",
        entity_id=review.id,
        details={"rating": data.rating, "assignment_id": str(assignment.id)},
    )
    return review


# ---- complaints -----------------------------------------------------------------------------


async def _counterparty(
    db: AsyncSession, user: User, data: ComplaintIn
) -> tuple[uuid.UUID | None, uuid.UUID | None, uuid.UUID | None]:
    """Check the reporter may see each record and work out who the complaint is about.
    Returns (against_user_id, import_request_id, assignment_id)."""
    against: uuid.UUID | None = None
    request_id = data.import_request_id
    assignment_id = data.assignment_id
    if data.assignment_id:
        assignment = await db.scalar(
            select(CnfAssignment).where(
                CnfAssignment.id == data.assignment_id,
                (CnfAssignment.importer_id == user.id) | (CnfAssignment.agent_id == user.id),
            )
        )
        if assignment is None:
            raise AppError(404, "NOT_FOUND", "Assignment not found.")
        against = (
            assignment.agent_id if assignment.importer_id == user.id else assignment.importer_id
        )
        request_id = request_id or assignment.import_request_id
    if data.import_request_id:
        request = await db.get(ImportRequest, data.import_request_id)
        visible = request is not None and (
            request.importer_id == user.id
            or await db.scalar(
                select(ImportRequestExporter.id).where(
                    ImportRequestExporter.import_request_id == request.id,
                    ImportRequestExporter.exporter_id == user.id,
                )
            )
            is not None
            or await db.scalar(
                select(CnfAssignment.id).where(
                    CnfAssignment.import_request_id == request.id, CnfAssignment.agent_id == user.id
                )
            )
            is not None
        )
        if not visible or request is None:
            raise AppError(404, "NOT_FOUND", "Import request not found.")
        if against is None and request.importer_id != user.id:
            against = request.importer_id
    if data.review_id:
        review = await db.get(CnfReview, data.review_id)
        if review is None or user.id not in (review.agent_id, review.importer_id):
            raise AppError(404, "NOT_FOUND", "Review not found.")
        against = against or (review.importer_id if review.agent_id == user.id else None)
        assignment_id = assignment_id or review.assignment_id
    if not (data.assignment_id or data.import_request_id or data.review_id):
        message = "Choose the import request, assignment or review this is about."
        raise AppError(422, "VALIDATION_ERROR", message, {"import_request_id": message})
    return against, request_id, assignment_id


async def create_complaint(
    db: AsyncSession, user: User, data: ComplaintIn, ip: str | None
) -> Complaint:
    against, request_id, assignment_id = await _counterparty(db, user, data)
    complaint = Complaint(
        reporter_id=user.id,
        against_user_id=against,
        import_request_id=request_id,
        assignment_id=assignment_id,
        review_id=data.review_id,
        category=data.category,
        description=data.description,
        is_dispute=data.is_dispute,
    )
    db.add(complaint)
    await db.flush()
    db.add(
        ComplaintEvent(
            complaint_id=complaint.id,
            actor_id=user.id,
            kind="CREATED",
            to_status=ComplaintStatus.OPEN,
        )
    )
    audit_service.record(
        db,
        "trade.complaint_opened",
        actor_id=user.id,
        target_user_id=against,
        ip=ip,
        entity_type="complaint",
        entity_id=complaint.id,
        details={"category": data.category.value, "is_dispute": data.is_dispute},
    )
    review_report = data.category is ComplaintCategory.REVIEW_REPORT and data.review_id
    await notification_service.notify_admins(
        db,
        "review_reported" if review_report else "complaint_opened",
        "A review was reported"
        if review_report
        else ("Dispute opened" if data.is_dispute else "Complaint opened"),
        data.description[:300],
        link={"page": "AdminReports", "tab": "complaints", "id": str(complaint.id)},
        entity_type="complaint",
        entity_id=complaint.id,
        event_key="opened",
    )
    return complaint


async def own_complaints(db: AsyncSession, user: User) -> list[ComplaintOut]:
    rows = await db.scalars(
        select(Complaint)
        .where(Complaint.reporter_id == user.id)
        .order_by(Complaint.created_at.desc())
        .limit(200)
    )
    return [complaint_out(c) for c in rows]


def complaint_out(c: Complaint) -> ComplaintOut:
    return ComplaintOut(
        id=c.id,
        category=c.category,
        description=c.description,
        status=c.status,
        is_dispute=c.is_dispute,
        import_request_id=c.import_request_id,
        assignment_id=c.assignment_id,
        review_id=c.review_id,
        resolution_note=c.resolution_note,
        resolved_at=c.resolved_at,
        created_at=c.created_at,
        updated_at=c.updated_at,
    )


# ---- administrator actions --------------------------------------------------------------------


async def _complaint(db: AsyncSession, complaint_id: uuid.UUID) -> Complaint:
    complaint = await db.get(Complaint, complaint_id, with_for_update=True)
    if complaint is None:
        raise AppError(404, "NOT_FOUND", "Complaint not found.")
    return complaint


async def assign_complaint(
    db: AsyncSession, admin: User, complaint_id: uuid.UUID, ip: str | None
) -> Complaint:
    complaint = await _complaint(db, complaint_id)
    complaint.assigned_admin_id = admin.id
    if complaint.status is ComplaintStatus.OPEN:
        db.add(
            ComplaintEvent(
                complaint_id=complaint.id,
                actor_id=admin.id,
                kind="STATUS",
                from_status=complaint.status,
                to_status=ComplaintStatus.IN_REVIEW,
            )
        )
        complaint.status = ComplaintStatus.IN_REVIEW
    db.add(ComplaintEvent(complaint_id=complaint.id, actor_id=admin.id, kind="ASSIGNED"))
    audit_service.record(
        db,
        "admin.complaint_assigned",
        actor_id=admin.id,
        target_user_id=complaint.reporter_id,
        ip=ip,
        entity_type="complaint",
        entity_id=complaint.id,
    )
    return complaint


async def add_complaint_note(
    db: AsyncSession, admin: User, complaint_id: uuid.UUID, note: str, ip: str | None
) -> Complaint:
    complaint = await _complaint(db, complaint_id)
    db.add(ComplaintEvent(complaint_id=complaint.id, actor_id=admin.id, kind="NOTE", note=note))
    complaint.updated_at = now_utc()
    audit_service.record(
        db,
        "admin.complaint_note_added",
        actor_id=admin.id,
        target_user_id=complaint.reporter_id,
        ip=ip,
        entity_type="complaint",
        entity_id=complaint.id,
        details={"note": note},
    )
    return complaint


async def change_complaint_status(
    db: AsyncSession,
    admin: User,
    complaint_id: uuid.UUID,
    status: ComplaintStatus,
    note: str,
    ip: str | None,
) -> Complaint:
    complaint = await _complaint(db, complaint_id)
    if complaint.status in (ComplaintStatus.RESOLVED, ComplaintStatus.DISMISSED):
        raise AppError(409, "COMPLAINT_CLOSED", "This complaint is already closed.")
    closing = status in (ComplaintStatus.RESOLVED, ComplaintStatus.DISMISSED)
    if closing and len(note.strip()) < 3:
        message = "Add a note explaining the outcome."
        raise AppError(422, "VALIDATION_ERROR", message, {"note": message})
    db.add(
        ComplaintEvent(
            complaint_id=complaint.id,
            actor_id=admin.id,
            kind="STATUS",
            from_status=complaint.status,
            to_status=status,
            note=note or None,
        )
    )
    previous = complaint.status
    complaint.status = status
    if closing:
        complaint.resolution_note = note
        complaint.resolved_at = now_utc()
    audit_service.record(
        db,
        "admin.complaint_status_changed",
        actor_id=admin.id,
        target_user_id=complaint.reporter_id,
        ip=ip,
        entity_type="complaint",
        entity_id=complaint.id,
        details={"from": previous.value, "to": status.value, "note": note},
    )
    if closing:
        recipients = [complaint.reporter_id] + (
            [complaint.against_user_id] if complaint.against_user_id else []
        )
        await notification_service.notify(
            db,
            recipients,
            "complaint_update",
            f"Complaint {status.value.lower()}",
            note,
            link={"page": "Notifications"},
            entity_type="complaint",
            entity_id=complaint.id,
            event_key=status.value,
        )
    return complaint


async def hide_review(
    db: AsyncSession, admin: User, review_id: uuid.UUID, reason: str, ip: str | None
) -> CnfReview:
    review = await db.get(CnfReview, review_id, with_for_update=True)
    if review is None:
        raise AppError(404, "NOT_FOUND", "Review not found.")
    if review.hidden_at is not None:
        raise AppError(409, "REVIEW_ALREADY_HIDDEN", "This review is already hidden.")
    review.hidden_at = now_utc()
    review.hidden_by = admin.id
    review.hidden_reason = reason
    audit_service.record(
        db,
        "admin.review_hidden",
        actor_id=admin.id,
        target_user_id=review.agent_id,
        ip=ip,
        entity_type="review",
        entity_id=review.id,
        details={"reason": reason},
    )
    return review


async def restore_review(
    db: AsyncSession, admin: User, review_id: uuid.UUID, ip: str | None
) -> CnfReview:
    review = await db.get(CnfReview, review_id, with_for_update=True)
    if review is None:
        raise AppError(404, "NOT_FOUND", "Review not found.")
    if review.hidden_at is None:
        raise AppError(409, "REVIEW_NOT_HIDDEN", "This review is visible.")
    reason = review.hidden_reason
    review.hidden_at = None
    review.hidden_by = None
    review.hidden_reason = None
    audit_service.record(
        db,
        "admin.review_restored",
        actor_id=admin.id,
        target_user_id=review.agent_id,
        ip=ip,
        entity_type="review",
        entity_id=review.id,
        details={"previous_reason": reason},
    )
    return review


def is_business(user: User) -> bool:
    return user.role in (Role.IMPORTER, Role.EXPORTER, Role.CNF_AGENT)
