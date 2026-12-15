"""Human review: importer requests, the C&F reviewer's queue, and payment recording by administrators."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.core.deps import DbSession, Meta, Principal, require
from app.core.errors import not_found
from app.core.permissions import Permission
from app.models import ReviewStatus
from app.schemas.documents import DownloadLink
from app.schemas.reviews import (
    CancelReviewRequest,
    CompleteReviewRequest,
    ConfirmPaymentRequest,
    CreateReviewRequest,
    ReviewerTaskOut,
    ReviewerTaskSummary,
    ReviewOffer,
    ReviewOut,
)
from app.services import reviews as service

router = APIRouter(tags=["human review"])

Reader = Annotated[Principal, Depends(require(Permission.TRADE_READ))]
Writer = Annotated[Principal, Depends(require(Permission.TRADE_WRITE))]
Reviewer = Annotated[Principal, Depends(require(Permission.REVIEW_ASSIGNED))]
Admin = Annotated[Principal, Depends(require(Permission.PLATFORM_ADMIN))]


# ----- importer -----


@router.get("/reviews/offer", response_model=ReviewOffer)
def review_offer(principal: Reader, db: DbSession) -> ReviewOffer:
    """Whether human review can be ordered, from whom, and the configured prices."""
    return service.offer(db)


@router.post(
    "/shipments/{shipment_id}/reviews", response_model=ReviewOut, status_code=status.HTTP_201_CREATED
)
def request_review(
    shipment_id: uuid.UUID, body: CreateReviewRequest, principal: Writer, db: DbSession, meta: Meta
) -> ReviewOut:
    """Ask the review partner to check documents. The request waits for payment before anyone sees it."""
    return service.create(db, principal, shipment_id, body, meta)


@router.get("/reviews", response_model=list[ReviewOut])
def list_reviews(principal: Reader, db: DbSession, shipment_id: uuid.UUID | None = None) -> list[ReviewOut]:
    return service.list_for_company(db, principal, shipment_id)


@router.get("/reviews/{request_id}", response_model=ReviewOut)
def get_review(request_id: uuid.UUID, principal: Reader, db: DbSession) -> ReviewOut:
    return service.get_for_company(db, principal, request_id)


@router.post("/reviews/{request_id}/cancel", response_model=ReviewOut)
def cancel_review(
    request_id: uuid.UUID, body: CancelReviewRequest, principal: Writer, db: DbSession, meta: Meta
) -> ReviewOut:
    """Cancel a review that has not been paid yet."""
    return service.cancel_by_importer(db, principal, request_id, body.reason, meta)


# ----- C&F reviewer -----


@router.get("/review-queue", response_model=list[ReviewerTaskSummary])
def review_queue(principal: Reviewer, db: DbSession) -> list[ReviewerTaskSummary]:
    """Paid reviews sent to your company, plus the ones you completed in the last 30 days."""
    return service.queue(db, principal)


@router.get("/review-queue/{request_id}", response_model=ReviewerTaskOut)
def review_task(request_id: uuid.UUID, principal: Reviewer, db: DbSession, meta: Meta) -> ReviewerTaskOut:
    return service.task(db, principal, request_id, meta)


@router.post("/review-queue/{request_id}/start", response_model=ReviewerTaskOut)
def start_review(request_id: uuid.UUID, principal: Reviewer, db: DbSession, meta: Meta) -> ReviewerTaskOut:
    return service.start(db, principal, request_id, meta)


@router.post("/review-queue/{request_id}/documents/{version_id}/download", response_model=DownloadLink)
def review_document_link(
    request_id: uuid.UUID, version_id: uuid.UUID, principal: Reviewer, db: DbSession, meta: Meta
) -> DownloadLink:
    """A short-lived link to one document version of this review, while access is open."""
    return DownloadLink(**service.download_link(db, principal, request_id, version_id, meta))


@router.post("/review-queue/{request_id}/complete", response_model=ReviewerTaskOut)
def complete_review(
    request_id: uuid.UUID, body: CompleteReviewRequest, principal: Reviewer, db: DbSession, meta: Meta
) -> ReviewerTaskOut:
    """Give the verdicts and close the review. Access to its documents ends here."""
    return service.complete(db, principal, request_id, body, meta)


# ----- platform administrator -----


@router.get("/admin/reviews", response_model=list[ReviewOut])
def admin_list_reviews(
    principal: Admin, db: DbSession, status: ReviewStatus | None = None
) -> list[ReviewOut]:
    return service.list_for_admin(db, status)


@router.post("/admin/reviews/{request_id}/confirm-payment", response_model=ReviewOut)
def admin_confirm_payment(
    request_id: uuid.UUID, body: ConfirmPaymentRequest, principal: Admin, db: DbSession, meta: Meta
) -> ReviewOut:
    """Record that the importer paid (there is no payment gateway yet). This sends it to the reviewers."""
    req = service.find_for_admin(db, request_id=request_id)
    if req is None:
        raise not_found("Review request")
    return service.confirm_payment(
        db, req, body.payment_reference, actor_user_id=principal.user.id, meta=meta
    )


@router.post("/admin/reviews/{request_id}/cancel", response_model=ReviewOut)
def admin_cancel(
    request_id: uuid.UUID, body: CancelReviewRequest, principal: Admin, db: DbSession, meta: Meta
) -> ReviewOut:
    req = service.find_for_admin(db, request_id=request_id)
    if req is None:
        raise not_found("Review request")
    return service.cancel_by_admin(db, req, body.reason, actor_user_id=principal.user.id, meta=meta)
