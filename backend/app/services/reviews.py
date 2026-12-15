"""Paid human review of shipment documents by the configured C&F review partner.

Flow: the importer asks for a review and agrees to share the chosen document versions; the request
waits as PAYMENT_PENDING; a platform administrator records the payment (there is no payment
gateway yet), which sends it to the partner and opens a time-limited access grant; a reviewer
starts it, reads only the pinned versions, gives a verdict per document and per check result, and
completes it. Completion closes the grant. A difference the reviewer accepts is recorded as an
acknowledgement linked to the review, which is the only way a MISMATCH is cleared without a
corrected document. Nothing here completes C&F clearance.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal, RequestMeta
from app.core.errors import AppError, not_found
from app.core.security import create_file_token
from app.models import (
    Company,
    CompanyKind,
    CompanyMember,
    Document,
    DocumentExtraction,
    DocumentType,
    DocumentVersion,
    FindingAcknowledgement,
    FindingSeverity,
    MemberRole,
    MembershipStatus,
    ReviewAccessGrant,
    ReviewDecision,
    ReviewItem,
    ReviewItemKind,
    ReviewOutcome,
    ReviewRequest,
    ReviewRequestDocument,
    ReviewScope,
    ReviewSettings,
    ReviewStatus,
    Shipment,
    User,
    VerificationFinding,
)
from app.schemas.reviews import (
    CompleteReviewRequest,
    CreateReviewRequest,
    ExtractedFieldOut,
    Money,
    ReviewDocumentOut,
    ReviewerDocumentOut,
    ReviewerTaskOut,
    ReviewerTaskSummary,
    ReviewItemOut,
    ReviewOffer,
    ReviewOut,
)
from app.schemas.verification import FindingOut
from app.services import activity, audit, mailer
from app.services import shipments as shipment_service
from app.services import verification as verification_service
from app.services.extraction_fields import FIELD_LABELS
from app.services.storage import get_storage

OPEN_STATUSES = (ReviewStatus.PAYMENT_PENDING, ReviewStatus.SUBMITTED, ReviewStatus.IN_REVIEW)
REVIEWABLE_STATUSES = (ReviewStatus.SUBMITTED, ReviewStatus.IN_REVIEW)
# How long a reviewer can still see their own completed reviews (summary only, never the files).
COMPLETED_VISIBLE_DAYS = 30


def now() -> datetime:
    return datetime.now(UTC)


def format_money(amount_minor: int, currency: str) -> str:
    major = amount_minor / 100
    text = f"{major:,.0f}" if amount_minor % 100 == 0 else f"{major:,.2f}"
    return f"৳{text}" if currency == "BDT" else f"{currency} {text}"


# ---------- settings ----------


def settings_row(db: Session) -> ReviewSettings | None:
    return db.get(ReviewSettings, 1)


def configure(
    db: Session,
    *,
    partner_company_id: uuid.UUID | None = None,
    price_per_document_minor: int | None = None,
    price_full_set_minor: int | None = None,
    currency: str | None = None,
    payment_instructions: str | None = None,
    turnaround_note: str | None = None,
    access_days: int | None = None,
    clear: set[str] | None = None,
) -> ReviewSettings:
    """Operator-only (CLI). Only the values passed are changed; names in ``clear`` are emptied."""
    row = settings_row(db)
    if row is None:
        row = ReviewSettings(id=1, currency="BDT", access_days=7)
        db.add(row)
    if partner_company_id is not None:
        company = db.get(Company, partner_company_id)
        if company is None or company.deleted_at is not None or company.kind != CompanyKind.CNF:
            raise ValueError("The review partner must be an existing CNF company.")
        row.partner_company_id = company.id
    for name, value in (
        ("price_per_document_minor", price_per_document_minor),
        ("price_full_set_minor", price_full_set_minor),
    ):
        if value is not None:
            if value <= 0:
                raise ValueError("Prices must be greater than zero.")
            setattr(row, name, value)
    if currency is not None:
        row.currency = currency.upper()[:3]
    if payment_instructions is not None:
        row.payment_instructions = payment_instructions.strip() or None
    if turnaround_note is not None:
        row.turnaround_note = turnaround_note.strip()[:200] or None
    if access_days is not None:
        if not 1 <= access_days <= 60:
            raise ValueError("Access days must be between 1 and 60.")
        row.access_days = access_days
    for name in clear or set():
        setattr(row, name, None)
    row.updated_at = now()
    db.commit()
    return row


def _active_reviewer_emails(db: Session, company_id: uuid.UUID) -> list[str]:
    return list(
        db.scalars(
            select(User.email)
            .join(CompanyMember, CompanyMember.user_id == User.id)
            .where(
                CompanyMember.company_id == company_id,
                CompanyMember.role == MemberRole.CNF_REVIEWER,
                CompanyMember.status == MembershipStatus.ACTIVE,
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
        )
    )


def offer(db: Session) -> ReviewOffer:
    row = settings_row(db)
    partner = db.get(Company, row.partner_company_id) if row and row.partner_company_id else None
    reason = None
    if partner is None or partner.deleted_at is not None or partner.kind != CompanyKind.CNF:
        reason = "Human review is not set up yet."
    elif not (row.price_per_document_minor or row.price_full_set_minor):
        reason = "Human review prices are not set yet."
    elif not _active_reviewer_emails(db, partner.id):
        reason = "The review partner has no active reviewers yet."
    if reason:
        return ReviewOffer(available=False, reason=reason)
    return ReviewOffer(
        available=True,
        partner_name=partner.name,
        per_document=Money(amount_minor=row.price_per_document_minor, currency=row.currency)
        if row.price_per_document_minor
        else None,
        full_set=Money(amount_minor=row.price_full_set_minor, currency=row.currency)
        if row.price_full_set_minor
        else None,
        payment_instructions=row.payment_instructions,
        turnaround_note=row.turnaround_note,
        access_days=row.access_days,
    )


# ---------- shared output ----------


def _documents_out(db: Session, req: ReviewRequest) -> list[ReviewDocumentOut]:
    out = []
    for pinned in req.documents:
        version = db.get(DocumentVersion, pinned.document_version_id)
        doc = db.get(Document, pinned.document_id)
        doc_type = db.get(DocumentType, doc.document_type_id) if doc else None
        if version is None or doc is None or doc_type is None:
            continue
        out.append(
            ReviewDocumentOut(
                document_id=doc.id,
                document_version_id=version.id,
                version_number=version.version_number,
                document_type=doc_type.code,
                document_type_name=doc_type.name,
                filename=version.original_filename,
                is_current=doc.current_version_id == version.id and doc.deleted_at is None,
            )
        )
    return out


def review_out(db: Session, req: ReviewRequest) -> ReviewOut:
    shipment = db.get(Shipment, req.shipment_id)
    reviewer = db.get(Company, req.reviewer_company_id)
    row = settings_row(db)
    return ReviewOut(
        id=req.id,
        reference=req.reference,
        shipment_id=req.shipment_id,
        shipment_reference=shipment.reference if shipment else "",
        scope=req.scope,
        status=req.status,
        price=Money(amount_minor=req.price_minor, currency=req.currency),
        reviewer_company_name=reviewer.name if reviewer else None,
        importer_note=req.importer_note,
        payment_instructions=row.payment_instructions
        if row and req.status == ReviewStatus.PAYMENT_PENDING
        else None,
        payment_reference=req.payment_reference,
        paid_at=req.paid_at,
        started_at=req.started_at,
        completed_at=req.completed_at,
        cancelled_at=req.cancelled_at,
        cancel_reason=req.cancel_reason,
        outcome=req.outcome,
        summary=req.summary,
        created_at=req.created_at,
        documents=_documents_out(db, req),
        items=[ReviewItemOut.model_validate(i) for i in req.items],
    )


# ---------- importer ----------


def _owned_request(
    db: Session, principal: Principal, request_id: uuid.UUID, for_update=False
) -> ReviewRequest:
    stmt = select(ReviewRequest).where(
        ReviewRequest.id == request_id, ReviewRequest.company_id == principal.company_id
    )
    if for_update:
        stmt = stmt.with_for_update()
    req = db.scalar(stmt)
    if req is None:
        raise not_found("Review request")
    return req


def create(
    db: Session, principal: Principal, shipment_id: uuid.UUID, body: CreateReviewRequest, meta: RequestMeta
) -> ReviewOut:
    shipment = shipment_service.get_owned(db, principal, shipment_id, for_update=True)
    shipment_service._ensure_editable(shipment)
    current = offer(db)
    if not current.available:
        raise AppError(409, "review_unavailable", current.reason or "Human review is not available.")
    if not body.share_consent:
        raise AppError(
            422,
            "consent_required",
            f"Agree to share the documents with {current.partner_name} to request a review.",
        )
    already = db.scalar(
        select(ReviewRequest.reference).where(
            ReviewRequest.shipment_id == shipment.id, ReviewRequest.status.in_(OPEN_STATUSES)
        )
    )
    if already:
        raise AppError(
            409,
            "review_already_open",
            f"Review {already} is still open for this shipment.",
            {"reference": already},
        )

    docs = db.scalars(
        select(Document)
        .where(
            Document.shipment_id == shipment.id,
            Document.deleted_at.is_(None),
            Document.current_version_id.is_not(None),
        )
        .order_by(Document.created_at)
    ).all()
    if body.scope == ReviewScope.DOCUMENTS:
        if current.per_document is None:
            raise AppError(409, "scope_unavailable", "Review of single documents is not offered.")
        wanted = list(dict.fromkeys(body.document_ids))
        if not wanted:
            raise AppError(422, "documents_required", "Choose at least one document to review.")
        by_id = {d.id: d for d in docs}
        if any(i not in by_id for i in wanted):
            raise not_found("Document")
        chosen = [by_id[i] for i in wanted]
        price = current.per_document.amount_minor * len(chosen)
    else:
        if current.full_set is None:
            raise AppError(409, "scope_unavailable", "Review of the full document set is not offered.")
        chosen = list(docs)
        if not chosen:
            raise AppError(422, "documents_required", "Upload documents before asking for a review.")
        price = current.full_set.amount_minor

    row = settings_row(db)
    req = ReviewRequest(
        company_id=principal.company_id,
        shipment_id=shipment.id,
        reference=shipment_service.next_reference(db, principal.company_id, "REV"),
        scope=body.scope,
        status=ReviewStatus.PAYMENT_PENDING,
        reviewer_company_id=row.partner_company_id,
        price_minor=price,
        currency=row.currency,
        importer_note=(body.note or None),
        share_consent_at=now(),
        requested_by_user_id=principal.user.id,
    )
    for position, doc in enumerate(chosen):
        req.documents.append(
            ReviewRequestDocument(
                document_id=doc.id, document_version_id=doc.current_version_id, position=position
            )
        )
    db.add(req)
    db.flush()
    audit.record(
        db,
        "review.requested",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="review_request",
        target_id=req.id,
        details={"scope": req.scope.value, "documents": len(chosen), "price_minor": price},
    )
    activity.record(
        db,
        company_id=principal.company_id,
        event_type="review.requested",
        description=f"Human review {req.reference} requested for {shipment.reference} "
        f"({len(chosen)} document{'s' if len(chosen) != 1 else ''}), waiting for payment",
        principal=principal,
        shipment_id=shipment.id,
        target_type="review_request",
        target_id=req.id,
    )
    db.commit()
    return review_out(db, req)


def list_for_company(db: Session, principal: Principal, shipment_id: uuid.UUID | None) -> list[ReviewOut]:
    stmt = select(ReviewRequest).where(ReviewRequest.company_id == principal.company_id)
    if shipment_id:
        stmt = stmt.where(ReviewRequest.shipment_id == shipment_id)
    return [review_out(db, r) for r in db.scalars(stmt.order_by(ReviewRequest.created_at.desc()).limit(50))]


def get_for_company(db: Session, principal: Principal, request_id: uuid.UUID) -> ReviewOut:
    return review_out(db, _owned_request(db, principal, request_id))


def _revoke_grants(db: Session, req: ReviewRequest, reason: str) -> None:
    for grant in db.scalars(
        select(ReviewAccessGrant).where(
            ReviewAccessGrant.request_id == req.id, ReviewAccessGrant.revoked_at.is_(None)
        )
    ):
        grant.revoked_at = now()
        grant.revoke_reason = reason


def cancel_by_importer(
    db: Session, principal: Principal, request_id: uuid.UUID, reason: str | None, meta: RequestMeta
) -> ReviewOut:
    req = _owned_request(db, principal, request_id, for_update=True)
    if req.status != ReviewStatus.PAYMENT_PENDING:
        raise AppError(
            409,
            "cannot_cancel",
            "Only a review that is still waiting for payment can be cancelled here. "
            "Contact Tradexa support about a paid review.",
        )
    _cancel(
        db, req, reason, actor_user_id=principal.user.id, meta=meta, actor_label=None, principal=principal
    )
    db.commit()
    return review_out(db, req)


def _cancel(db, req, reason, *, actor_user_id, meta, actor_label, principal=None) -> None:
    req.status = ReviewStatus.CANCELLED
    req.cancelled_at = now()
    req.cancel_reason = (reason or "").strip()[:300] or None
    _revoke_grants(db, req, "cancelled")
    audit.record(
        db,
        "review.cancelled",
        meta=meta,
        actor_user_id=actor_user_id,
        company_id=req.company_id,
        target_type="review_request",
        target_id=req.id,
    )
    activity.record(
        db,
        company_id=req.company_id,
        event_type="review.cancelled",
        description=f"Human review {req.reference} cancelled",
        principal=principal,
        actor_label=actor_label,
        shipment_id=req.shipment_id,
        target_type="review_request",
        target_id=req.id,
    )


# ---------- platform administrator (and CLI) ----------


def find_for_admin(db: Session, *, request_id: uuid.UUID | None = None, reference: str | None = None):
    stmt = select(ReviewRequest)
    if request_id:
        stmt = stmt.where(ReviewRequest.id == request_id)
    elif reference:
        stmt = stmt.where(ReviewRequest.reference == reference.strip().upper())
    else:
        return None
    rows = db.scalars(stmt.with_for_update()).all()
    if len(rows) > 1:
        raise AppError(409, "ambiguous_reference", "More than one review has that reference; use the id.")
    return rows[0] if rows else None


def list_for_admin(db: Session, status: ReviewStatus | None) -> list[ReviewOut]:
    stmt = select(ReviewRequest).order_by(ReviewRequest.created_at.desc()).limit(200)
    if status:
        stmt = stmt.where(ReviewRequest.status == status)
    return [review_out(db, r) for r in db.scalars(stmt)]


def confirm_payment(
    db: Session,
    req: ReviewRequest,
    payment_reference: str,
    *,
    actor_user_id: uuid.UUID | None,
    meta: RequestMeta | None,
) -> ReviewOut:
    if req.status != ReviewStatus.PAYMENT_PENDING:
        raise AppError(409, "not_payment_pending", "This review is not waiting for payment.")
    row = settings_row(db)
    access_days = row.access_days if row else 7
    req.status = ReviewStatus.SUBMITTED
    req.paid_at = now()
    req.payment_reference = payment_reference.strip()[:120]
    req.payment_confirmed_by_user_id = actor_user_id
    db.add(
        ReviewAccessGrant(
            request_id=req.id,
            reviewer_company_id=req.reviewer_company_id,
            granted_at=now(),
            expires_at=now() + timedelta(days=access_days),
        )
    )
    reviewer = db.get(Company, req.reviewer_company_id)
    audit.record(
        db,
        "review.payment_confirmed",
        meta=meta,
        actor_user_id=actor_user_id,
        company_id=req.company_id,
        target_type="review_request",
        target_id=req.id,
        details={"payment_reference": req.payment_reference},
    )
    activity.record(
        db,
        company_id=req.company_id,
        event_type="review.submitted",
        description=f"Payment recorded for review {req.reference}; sent to "
        f"{reviewer.name if reviewer else 'the review partner'}",
        actor_label="Tradexa",
        shipment_id=req.shipment_id,
        target_type="review_request",
        target_id=req.id,
    )
    db.commit()
    # Tell the reviewers a request is waiting. No document content goes in the email.
    link = get_settings().app_base_url.rstrip("/")
    for email in _active_reviewer_emails(db, req.reviewer_company_id):
        mailer.send_email(
            email,
            f"New document review request {req.reference}",
            f"A Tradexa importer has asked for a document review ({req.reference}, "
            f"{len(req.documents)} document{'s' if len(req.documents) != 1 else ''}).\n\n"
            f"Sign in to Tradexa to open it: {link}\n\n"
            f"You can open its documents for {access_days} days.",
        )
    return review_out(db, req)


def cancel_by_admin(
    db: Session, req: ReviewRequest, reason: str | None, *, actor_user_id: uuid.UUID | None, meta
) -> ReviewOut:
    if req.status not in OPEN_STATUSES:
        raise AppError(409, "cannot_cancel", "This review is already finished.")
    _cancel(db, req, reason, actor_user_id=actor_user_id, meta=meta, actor_label="Tradexa")
    db.commit()
    return review_out(db, req)


# ---------- C&F reviewer ----------


def _ensure_reviewer(principal: Principal) -> None:
    if principal.company.kind != CompanyKind.CNF:
        raise not_found("Review request")


def _active_grant(db: Session, req: ReviewRequest) -> ReviewAccessGrant | None:
    return db.scalar(
        select(ReviewAccessGrant)
        .where(
            ReviewAccessGrant.request_id == req.id,
            ReviewAccessGrant.reviewer_company_id == req.reviewer_company_id,
            ReviewAccessGrant.revoked_at.is_(None),
            ReviewAccessGrant.expires_at > now(),
        )
        .order_by(ReviewAccessGrant.expires_at.desc())
        .limit(1)
    )


def _reviewer_request(
    db: Session, principal: Principal, request_id: uuid.UUID, *, for_update=False, need_access=True
) -> tuple[ReviewRequest, ReviewAccessGrant | None]:
    """The request if this reviewer's company may see it. Anything else is 'not found'."""
    _ensure_reviewer(principal)
    stmt = select(ReviewRequest).where(
        ReviewRequest.id == request_id,
        ReviewRequest.reviewer_company_id == principal.company_id,
        ReviewRequest.status.in_((*REVIEWABLE_STATUSES, ReviewStatus.COMPLETED)),
    )
    if for_update:
        stmt = stmt.with_for_update()
    req = db.scalar(stmt)
    if req is None:
        raise not_found("Review request")
    grant = _active_grant(db, req) if req.status in REVIEWABLE_STATUSES else None
    if req.status in REVIEWABLE_STATUSES and grant is None:
        raise not_found("Review request")
    if req.status == ReviewStatus.COMPLETED and (
        req.completed_at is None or req.completed_at < now() - timedelta(days=COMPLETED_VISIBLE_DAYS)
    ):
        raise not_found("Review request")
    if need_access and grant is None:
        raise AppError(409, "review_closed", "This review is finished; its documents are no longer shared.")
    return req, grant


def _pinned_ids(req: ReviewRequest) -> tuple[set[str], set[str]]:
    return {str(d.document_id) for d in req.documents}, {str(d.document_version_id) for d in req.documents}


def _visible_findings(db: Session, req: ReviewRequest) -> list[VerificationFinding]:
    """Check results from the latest run that compare only versions pinned to this request."""
    run = verification_service.latest_run(db, req.shipment_id)
    if run is None:
        return []
    doc_ids, version_ids = _pinned_ids(req)
    visible = []
    for f in run.findings:
        if not f.document_ids or not set(f.document_ids) <= doc_ids:
            continue
        versions = {e.get("version_id") for e in f.evidence if e.get("version_id")}
        if versions <= version_ids:
            visible.append(f)
    return visible


def _finding_out(f: VerificationFinding) -> FindingOut:
    return FindingOut(
        id=f.id,
        check_code=f.check_code,
        field_label=f.field_label,
        severity=f.severity,
        title=f.title,
        message=f.message,
        evidence=f.evidence,
        document_ids=f.document_ids,
        acknowledged=f.acknowledged,
    )


def queue(db: Session, principal: Principal) -> list[ReviewerTaskSummary]:
    _ensure_reviewer(principal)
    reqs = db.scalars(
        select(ReviewRequest)
        .where(
            ReviewRequest.reviewer_company_id == principal.company_id,
            ReviewRequest.status.in_((*REVIEWABLE_STATUSES, ReviewStatus.COMPLETED)),
        )
        .order_by(ReviewRequest.paid_at.asc())
    ).all()
    out = []
    cutoff = now() - timedelta(days=COMPLETED_VISIBLE_DAYS)
    for req in reqs:
        grant = _active_grant(db, req) if req.status in REVIEWABLE_STATUSES else None
        if req.status in REVIEWABLE_STATUSES and grant is None:
            continue
        if req.status == ReviewStatus.COMPLETED and (req.completed_at is None or req.completed_at < cutoff):
            continue
        shipment = db.get(Shipment, req.shipment_id)
        importer = db.get(Company, req.company_id)
        open_findings = (
            sum(
                1
                for f in _visible_findings(db, req)
                if f.severity != FindingSeverity.PASS and not f.acknowledged
            )
            if grant
            else 0
        )
        out.append(
            ReviewerTaskSummary(
                id=req.id,
                reference=req.reference,
                status=req.status,
                importer_company_name=importer.name if importer else None,
                shipment_reference=shipment.reference,
                shipment_title=shipment.title,
                document_count=len(req.documents),
                open_findings=open_findings,
                assigned_to_me=req.assigned_reviewer_user_id == principal.user.id,
                access_expires_at=grant.expires_at if grant else None,
                paid_at=req.paid_at,
            )
        )
    return out


def task(db: Session, principal: Principal, request_id: uuid.UUID, meta: RequestMeta) -> ReviewerTaskOut:
    req, grant = _reviewer_request(db, principal, request_id, need_access=False)
    shipment = db.get(Shipment, req.shipment_id)
    importer = db.get(Company, req.company_id)
    documents: list[ReviewerDocumentOut] = []
    findings: list[FindingOut] = []
    # Documents are shown only while the grant is active, and not to a colleague when someone else has it.
    if grant is not None and req.assigned_reviewer_user_id in (None, principal.user.id):
        extractions = {
            e.document_version_id: e
            for e in db.scalars(
                select(DocumentExtraction).where(
                    DocumentExtraction.document_version_id.in_([d.document_version_id for d in req.documents])
                )
            )
        }
        for d in _documents_out(db, req):
            extraction = extractions.get(d.document_version_id)
            fields = [
                ExtractedFieldOut(
                    key=f["key"],
                    label=FIELD_LABELS.get(f["key"], f["key"]),
                    value=f["value"],
                    page=f.get("page"),
                )
                for f in (extraction.fields if extraction else [])
            ]
            documents.append(ReviewerDocumentOut(**d.model_dump(), fields=fields))
        findings = [_finding_out(f) for f in _visible_findings(db, req)]
        audit.record(
            db,
            "review.task_viewed",
            meta=meta,
            actor_user_id=principal.user.id,
            company_id=principal.company_id,
            target_type="review_request",
            target_id=req.id,
        )
        db.commit()
    return ReviewerTaskOut(
        id=req.id,
        reference=req.reference,
        status=req.status,
        scope=req.scope,
        importer_company_name=importer.name if importer else None,
        shipment_reference=shipment.reference,
        shipment_title=shipment.title,
        hs_code=shipment.hs_code,
        port_of_loading=shipment.port_of_loading,
        port_of_discharge=shipment.port_of_discharge,
        incoterms=shipment.incoterms,
        importer_note=req.importer_note,
        assigned_to_me=req.assigned_reviewer_user_id == principal.user.id,
        assigned_to_someone_else=req.assigned_reviewer_user_id not in (None, principal.user.id),
        access_expires_at=grant.expires_at if grant else None,
        paid_at=req.paid_at,
        completed_at=req.completed_at,
        outcome=req.outcome,
        summary=req.summary,
        documents=documents,
        findings=findings,
        items=[ReviewItemOut.model_validate(i) for i in req.items],
    )


def _claim(db: Session, principal: Principal, req: ReviewRequest) -> None:
    if req.assigned_reviewer_user_id not in (None, principal.user.id):
        raise AppError(
            409, "assigned_elsewhere", "Another reviewer at your company is working on this review."
        )
    if req.status == ReviewStatus.SUBMITTED:
        req.status = ReviewStatus.IN_REVIEW
        req.started_at = now()
        req.assigned_reviewer_user_id = principal.user.id
        reviewer = db.get(Company, principal.company_id)
        name = reviewer.name if reviewer and reviewer.name else "The review partner"
        activity.record(
            db,
            company_id=req.company_id,
            event_type="review.started",
            description=f"{name} started review {req.reference}",
            actor_label=name,
            shipment_id=req.shipment_id,
            target_type="review_request",
            target_id=req.id,
            notify=("UPDATE", "Human review started"),
        )


def start(db: Session, principal: Principal, request_id: uuid.UUID, meta: RequestMeta) -> ReviewerTaskOut:
    req, _ = _reviewer_request(db, principal, request_id, for_update=True)
    if req.status == ReviewStatus.COMPLETED:
        raise AppError(409, "review_closed", "This review is already completed.")
    _claim(db, principal, req)
    audit.record(
        db,
        "review.started",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="review_request",
        target_id=req.id,
    )
    db.commit()
    return task(db, principal, request_id, meta)


def download_link(
    db: Session, principal: Principal, request_id: uuid.UUID, version_id: uuid.UUID, meta: RequestMeta
) -> dict:
    req, _ = _reviewer_request(db, principal, request_id)
    if req.assigned_reviewer_user_id not in (None, principal.user.id):
        raise AppError(
            409, "assigned_elsewhere", "Another reviewer at your company is working on this review."
        )
    if all(d.document_version_id != version_id for d in req.documents):
        raise not_found("Document")
    version = db.get(DocumentVersion, version_id)
    if version is None:
        raise not_found("Document")
    seconds = get_settings().download_link_seconds
    url = get_storage().download_url(
        version.storage_key, version.original_filename, version.mime_type, seconds
    )
    if url is None:
        url = f"/api/v1/files/{create_file_token(version.id, seconds)}"
    audit.record(
        db,
        "review.document_link_created",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="document_version",
        target_id=version.id,
        details={"review_request_id": str(req.id), "importer_company_id": str(req.company_id)},
    )
    db.commit()
    return {"url": url, "expires_in": seconds, "filename": version.original_filename}


def complete(
    db: Session, principal: Principal, request_id: uuid.UUID, body: CompleteReviewRequest, meta: RequestMeta
) -> ReviewerTaskOut:
    req, _ = _reviewer_request(db, principal, request_id, for_update=True)
    if req.status == ReviewStatus.COMPLETED:
        raise AppError(409, "review_closed", "This review is already completed.")
    _claim(db, principal, req)

    doc_ids = {d.document_id for d in req.documents}
    doc_names = {d.document_id: d.document_type_name for d in _documents_out(db, req)}
    findings = {f.id: f for f in _visible_findings(db, req)}
    items: list[ReviewItem] = []
    accepted: list[tuple[VerificationFinding, str]] = []
    seen: set[tuple[str, uuid.UUID | None]] = set()
    for position, item in enumerate(body.items):
        comment = (item.comment or "").strip() or None
        if item.kind.value == "DOCUMENT":
            if item.document_id not in doc_ids:
                raise AppError(
                    422, "invalid_item", "A verdict refers to a document that is not in this review."
                )
            if item.decision not in (ReviewDecision.OK, ReviewDecision.PROBLEM):
                raise AppError(422, "invalid_item", "A document can be marked OK or Problem.")
            key = ("DOCUMENT", item.document_id)
            label = doc_names.get(item.document_id, "Document")
            items.append(
                ReviewItem(
                    position=position,
                    kind=ReviewItemKind.DOCUMENT,
                    document_id=item.document_id,
                    label=label,
                    decision=item.decision,
                    comment=comment,
                )
            )
        else:
            finding = findings.get(item.finding_id)
            if finding is None or finding.severity == FindingSeverity.PASS:
                raise AppError(
                    409, "stale_finding", "The checks have changed since you opened this review. Reload it."
                )
            if item.decision not in (ReviewDecision.ACCEPTABLE, ReviewDecision.PROBLEM):
                raise AppError(422, "invalid_item", "A check result can be marked Acceptable or Problem.")
            if item.decision == ReviewDecision.ACCEPTABLE and not comment:
                raise AppError(422, "comment_required", "Say why the difference is acceptable.")
            key = ("FINDING", finding.id)
            items.append(
                ReviewItem(
                    position=position,
                    kind=ReviewItemKind.FINDING,
                    finding_fingerprint=finding.fingerprint,
                    check_code=finding.check_code,
                    label=finding.title,
                    decision=item.decision,
                    comment=comment,
                )
            )
            if item.decision == ReviewDecision.ACCEPTABLE:
                accepted.append((finding, comment))
        if key in seen:
            raise AppError(422, "invalid_item", "Each document or check can have one verdict.")
        seen.add(key)

    problems = sum(1 for i in items if i.decision == ReviewDecision.PROBLEM)
    if problems and body.outcome == ReviewOutcome.NO_ISSUES:
        raise AppError(
            422, "outcome_conflict", "You marked a problem, so the outcome must be 'Issues found'."
        )

    req.items = items
    req.outcome = body.outcome
    req.summary = body.summary.strip()
    req.status = ReviewStatus.COMPLETED
    req.completed_at = now()
    _revoke_grants(db, req, "completed")

    for finding, comment in accepted:
        note = f"Accepted in C&F review {req.reference}: {comment}"[:1000]
        existing = db.scalar(
            select(FindingAcknowledgement).where(
                FindingAcknowledgement.shipment_id == req.shipment_id,
                FindingAcknowledgement.fingerprint == finding.fingerprint,
            )
        )
        if existing:
            existing.note = note
            existing.review_request_id = req.id
            existing.acknowledged_by_user_id = principal.user.id
            existing.acknowledged_at = now()
        else:
            db.add(
                FindingAcknowledgement(
                    company_id=req.company_id,
                    shipment_id=req.shipment_id,
                    fingerprint=finding.fingerprint,
                    check_code=finding.check_code,
                    note=note,
                    acknowledged_by_user_id=principal.user.id,
                    acknowledged_at=now(),
                    review_request_id=req.id,
                )
            )

    reviewer = db.get(Company, principal.company_id)
    reviewer_name = reviewer.name if reviewer and reviewer.name else "C&F reviewer"
    audit.record(
        db,
        "review.completed",
        meta=meta,
        actor_user_id=principal.user.id,
        company_id=principal.company_id,
        target_type="review_request",
        target_id=req.id,
        details={"outcome": body.outcome.value, "problems": problems, "accepted": len(accepted)},
    )
    activity.record(
        db,
        company_id=req.company_id,
        event_type="review.completed",
        description=f"Review {req.reference} completed by {reviewer_name}: "
        + (
            f"{problems} issue{'s' if problems != 1 else ''} found"
            if body.outcome == ReviewOutcome.ISSUES_FOUND
            else "no issues found"
        ),
        actor_label=reviewer_name,
        shipment_id=req.shipment_id,
        target_type="review_request",
        target_id=req.id,
        details={"outcome": body.outcome.value},
        notify=("UPDATE", "Human review completed"),
    )
    db.commit()
    if accepted:
        verification_service.reverify(db, req.shipment_id, "human_review", principal.user.id)
    return task(db, principal, request_id, meta)


def open_payment_pending(db: Session, company_id: uuid.UUID) -> list[ReviewRequest]:
    return list(
        db.scalars(
            select(ReviewRequest).where(
                ReviewRequest.company_id == company_id, ReviewRequest.status == ReviewStatus.PAYMENT_PENDING
            )
        )
    )


def count_open(db: Session, company_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(ReviewRequest)
            .where(ReviewRequest.company_id == company_id, ReviewRequest.status.in_(OPEN_STATUSES))
        )
        or 0
    )
