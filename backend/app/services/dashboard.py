"""Numbers and to-do items for the importer's Overview page.

Everything here is computed from the company's own records on each request. Nothing is cached or
estimated, and a stat with no source is reported as unavailable rather than 0.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import Principal
from app.models import (
    ClearanceCase,
    ClearanceStatus,
    ClearanceStep,
    ClearanceStepStatus,
    Document,
    FindingSeverity,
    Order,
    ReviewRequest,
    Shipment,
    ShipmentStatus,
)
from app.models.documents import ProcessingStatus
from app.schemas.dashboard import (
    ActiveImportsStat,
    AttentionItem,
    DashboardStats,
    DashboardSummary,
    DocumentHealthStat,
    InTransitStat,
    OpenRequestsStat,
    PriorityIssue,
    PriorityShipment,
)
from app.services import clearance as clearance_service
from app.services import documents as document_service
from app.services import orders as order_service
from app.services import reviews as review_service
from app.services import shipments as shipment_service
from app.services import verification as verification_service

ARRIVING_SOON_DAYS = 7
# Missing documents become "due soon" once the shipment is this close to arrival (or late).
DOCUMENTS_DUE_DAYS = 14
ATTENTION_LIMIT = 6
# Upper bound on shipments examined per request. Far above what an importer runs at once today;
# revisit with a summary table if a company ever gets near it.
MAX_ACTIVE_SHIPMENTS = 200

_LEVEL_ORDER = {"HIGH": 0, "DUE_SOON": 1, "UPDATE": 2}
_UNREADABLE = (ProcessingStatus.FAILED, ProcessingStatus.REQUIRES_REUPLOAD)


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _today() -> date:
    return datetime.now(ZoneInfo(get_settings().business_timezone)).date()


def _month_start_utc(today: date) -> datetime:
    tz = ZoneInfo(get_settings().business_timezone)
    return datetime(today.year, today.month, 1, tzinfo=tz).astimezone(UTC)


def _open_findings(db: Session, shipment_id: uuid.UUID):
    run = verification_service.latest_run(db, shipment_id)
    if run is None:
        return [], []
    mismatches = [f for f in run.findings if f.severity == FindingSeverity.MISMATCH and not f.acknowledged]
    to_check = [f for f in run.findings if f.severity == FindingSeverity.NEEDS_REVIEW and not f.acknowledged]
    return mismatches, to_check


def summary(db: Session, principal: Principal) -> DashboardSummary:
    today = _today()
    active = db.scalars(
        select(Shipment)
        .where(
            Shipment.company_id == principal.company_id,
            Shipment.archived_at.is_(None),
            Shipment.status.in_(shipment_service.ACTIVE_STATUSES),
        )
        .order_by(Shipment.estimated_arrival.asc().nulls_last(), Shipment.created_at)
        .limit(MAX_ACTIVE_SHIPMENTS)
    ).all()
    active_count = db.scalar(
        select(func.count())
        .select_from(Shipment)
        .where(
            Shipment.company_id == principal.company_id,
            Shipment.archived_at.is_(None),
            Shipment.status.in_(shipment_service.ACTIVE_STATUSES),
        )
    )
    added = db.scalar(
        select(func.count())
        .select_from(Shipment)
        .where(
            Shipment.company_id == principal.company_id,
            Shipment.archived_at.is_(None),
            Shipment.created_at >= _month_start_utc(today),
        )
    )
    in_transit = [s for s in active if s.status == ShipmentStatus.IN_TRANSIT]
    soon = today + timedelta(days=ARRIVING_SOON_DAYS)
    arriving = [s for s in in_transit if s.estimated_arrival and today <= s.estimated_arrival <= soon]

    unreadable: dict[uuid.UUID, int] = dict(
        db.execute(
            select(Document.shipment_id, func.count())
            .where(
                Document.company_id == principal.company_id,
                Document.deleted_at.is_(None),
                Document.processing_status.in_(_UNREADABLE),
            )
            .group_by(Document.shipment_id)
        ).all()
    )

    request_counts = order_service.count_requests(db, principal.company_id)
    active_orders = db.scalar(
        select(func.count())
        .select_from(Order)
        .where(Order.company_id == principal.company_id, Order.status.in_(order_service.ACTIVE_ORDER))
    )
    blocked_steps: dict[uuid.UUID, tuple[str, str]] = {
        case.shipment_id: (case.reference, f"{clearance_service.STEP_LABELS[step.key]}: {step.note}")
        for case, step in db.execute(
            select(ClearanceCase, ClearanceStep)
            .join(ClearanceStep, ClearanceStep.case_id == ClearanceCase.id)
            .where(
                ClearanceCase.company_id == principal.company_id,
                ClearanceCase.status == ClearanceStatus.IN_PROGRESS,
                ClearanceStep.status == ClearanceStepStatus.BLOCKED,
            )
            .order_by(ClearanceStep.position)
        ).all()
    }
    pending_reviews: dict[uuid.UUID, ReviewRequest] = {
        r.shipment_id: r for r in review_service.open_payment_pending(db, principal.company_id)
    }

    ready = needed = attention_docs = missing_docs = 0
    items: list[AttentionItem] = []
    readiness_by_id: dict[uuid.UUID, int] = {}
    issues_by_id: dict[uuid.UUID, PriorityIssue | None] = {}
    for s in active:
        r = document_service.compute_readiness(db, s)
        readiness_by_id[s.id] = r.readiness_percent
        ready += r.ready
        needed += r.needed
        attention_docs += r.needs_attention
        missing_docs += r.missing
        mismatches, to_check = _open_findings(db, s.id)
        bad_files = unreadable.get(s.id, 0)

        def add(level, kind, title, detail, page="Documents", s=s):
            items.append(
                AttentionItem(
                    level=level,
                    kind=kind,
                    title=title,
                    detail=f"{s.reference} · {detail}",
                    shipment_id=s.id,
                    shipment_reference=s.reference,
                    estimated_arrival=s.estimated_arrival,
                    page=page,
                )
            )

        if mismatches:
            add(
                "HIGH",
                "mismatch",
                "Resolve document mismatch",
                _plural(len(mismatches), "mismatch", "mismatches"),
            )
        if bad_files:
            add(
                "HIGH",
                "unreadable",
                "Re-upload unreadable documents" if bad_files > 1 else "Re-upload unreadable document",
                f"{_plural(bad_files, 'file')} could not be read",
            )
        if to_check:
            add(
                "DUE_SOON",
                "needs_review",
                "Check flagged values",
                f"{_plural(len(to_check), 'value')} to check",
            )
        if r.missing:
            due = s.estimated_arrival is not None and s.estimated_arrival <= today + timedelta(
                days=DOCUMENTS_DUE_DAYS
            )
            when = ""
            if s.estimated_arrival:
                when = f" · arrives {s.estimated_arrival.day} {s.estimated_arrival:%b}"
            add(
                "DUE_SOON" if due else "UPDATE",
                "missing_documents",
                "Upload missing documents",
                f"{r.missing} of {r.needed} still missing{when}",
            )
        if r.unconfirmed_conditions:
            add(
                "UPDATE",
                "unconfirmed_conditions",
                "Confirm which documents apply",
                f"{_plural(r.unconfirmed_conditions, 'document')} depend on your answer",
            )

        blocked = blocked_steps.get(s.id)
        if blocked:
            add(
                "HIGH",
                "clearance_blocked",
                "Unblock customs clearance",
                f"{blocked[0]} · {blocked[1]}",
                "Clearance",
            )

        pending = pending_reviews.get(s.id)
        if pending:
            add(
                "UPDATE",
                "review_payment",
                "Pay for human review",
                f"{pending.reference} · {review_service.format_money(pending.price_minor, pending.currency)}",
            )

        if mismatches:
            f = mismatches[0]
            issues_by_id[s.id] = PriorityIssue(
                severity="MISMATCH", title=f.title, message=f.message, count=len(mismatches)
            )
        elif bad_files:
            issues_by_id[s.id] = PriorityIssue(
                severity="UNREADABLE",
                title="A document could not be read",
                message="Upload a clearer copy so Tradexa can check it against the other documents.",
                count=bad_files,
            )
        elif to_check:
            f = to_check[0]
            issues_by_id[s.id] = PriorityIssue(
                severity="NEEDS_REVIEW", title=f.title, message=f.message, count=len(to_check)
            )
        else:
            issues_by_id[s.id] = None

    items.sort(
        key=lambda i: (
            _LEVEL_ORDER[i.level],
            i.estimated_arrival or date.max,
            i.shipment_reference,
        )
    )

    priority = None
    marked = shipment_service.priority_shipment(db, principal)
    if marked is not None:
        if marked.id not in readiness_by_id:  # beyond the cap; compute it on its own
            readiness_by_id[marked.id] = document_service.compute_readiness(db, marked).readiness_percent
        priority = PriorityShipment(
            shipment=shipment_service.shipment_out(marked),
            readiness_percent=readiness_by_id[marked.id],
            issue=issues_by_id.get(marked.id),
        )

    return DashboardSummary(
        generated_at=datetime.now(UTC),
        stats=DashboardStats(
            active_imports=ActiveImportsStat(count=active_count or 0, added_this_month=added or 0),
            in_transit=InTransitStat(
                count=len(in_transit), arriving_soon=len(arriving), arriving_soon_days=ARRIVING_SOON_DAYS
            ),
            document_health=DocumentHealthStat(
                percent=(100 * ready // needed) if needed else None,
                ready=ready,
                needed=needed,
                needs_attention=attention_docs,
                missing=missing_docs,
            ),
            open_requests=OpenRequestsStat(
                available=True,
                count=request_counts.get("OPEN", 0),
                drafts=request_counts.get("DRAFT", 0),
                active_orders=active_orders or 0,
            ),
        ),
        priority=priority,
        attention=items[:ATTENTION_LIMIT],
        attention_total=len(items),
    )
