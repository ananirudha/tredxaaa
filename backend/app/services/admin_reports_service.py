"""Administrator overview figures and reports (with CSV / XLSX export).

All figures come from the database: nothing is estimated. Where data doesn't exist yet
(refunds, exporter orders, service fees) the report says it is not available.
"""

import csv
import io
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    AccountStatus,
    AiJob,
    AiJobStatus,
    ApplicationStatus,
    AssignmentStatus,
    AuditLog,
    BusinessApplication,
    ClearanceStatusUpdate,
    CnfAssignment,
    CnfReview,
    Complaint,
    ComplaintStatus,
    DocumentVerification,
    ExporterLinkStatus,
    ImportRequest,
    ImportRequestExporter,
    Payment,
    PaymentPurpose,
    PaymentStatus,
    Role,
    User,
    VerificationResult,
)
from app.models.enums import STAFF_ROLES
from app.schemas.admin import OverviewOut, ReportColumn, ReportOut, ReportTable
from app.schemas.common import (
    CLEARANCE_STAGE_LABELS,
    PORT_LABELS,
    role_display,
)
from app.services import settings_service
from app.services.admin_audit_service import _cell, audit_out, audit_rows

REPORTS = ("platform", "trade", "revenue", "reviews", "complaints")
MAX_RANGE_DAYS = 366 * 2


def _start(day: date) -> datetime:
    return datetime.combine(day, time.min)


def _end(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time.min)


def resolve_range(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    today = now_utc().date()
    end = date_to or today
    start = date_from or end - timedelta(days=29)
    if start > end:
        raise AppError(422, "VALIDATION_ERROR", "The start date must be on or before the end date.")
    if (end - start).days > MAX_RANGE_DAYS:
        raise AppError(422, "VALIDATION_ERROR", "Choose a range of two years or less.")
    return start, end


def _taka(minor: int | None) -> float:
    return round(float(minor or 0) / 100, 2)


async def _grouped(db: AsyncSession, column: Any, *where: Any) -> dict[str, int]:
    stmt = select(column, func.count()).group_by(column)
    if where:
        stmt = stmt.where(*where)
    out: dict[str, int] = {}
    for key, n in await db.execute(stmt):
        name = key.value if hasattr(key, "value") else str(key)
        out[name] = n
    return out


# ---- overview -------------------------------------------------------------------------------


async def overview(db: AsyncSession, date_from: date | None, date_to: date | None) -> OverviewOut:
    start, end = resolve_range(date_from, date_to)
    lo, hi = _start(start), _end(end)
    now = now_utc()
    business = User.role.notin_(list(STAFF_ROLES))

    users_by_role = {
        role_display(Role(k)): v for k, v in (await _grouped(db, User.role, business)).items()
    }
    new_by_role = {
        role_display(Role(k)): v
        for k, v in (
            await _grouped(db, User.role, business, User.created_at >= lo, User.created_at < hi)
        ).items()
    }
    accounts = await _grouped(db, User.account_status, business)
    applications = await _grouped(db, BusinessApplication.status)

    waiting = func.coalesce(BusinessApplication.resubmitted_at, BusinessApplication.submitted_at)
    oldest = await db.execute(
        select(
            BusinessApplication.id,
            BusinessApplication.reference,
            BusinessApplication.company_name,
            waiting,
        )
        .where(BusinessApplication.status == ApplicationStatus.SUBMITTED)
        .order_by(waiting.asc().nulls_last())
        .limit(5)
    )
    sla = int(await settings_service.get(db, "review_sla_hours"))
    oldest_waiting = [
        {
            "id": str(i),
            "reference": ref,
            "company_name": name,
            "waiting_since": since,
            "overdue": bool(since and now - since > timedelta(hours=sla)),
        }
        for i, ref, name, since in oldest
    ]

    warn_days = int(await settings_service.get(db, "licence_expiry_warning_days"))
    today = now.date()
    approved = BusinessApplication.status == ApplicationStatus.APPROVED
    expiry = BusinessApplication.licence_expiry_date
    licences = {
        "expired": await db.scalar(select(func.count()).where(approved, expiry < today)) or 0,
        "expiring": await db.scalar(
            select(func.count()).where(
                approved, expiry >= today, expiry <= today + timedelta(days=warn_days)
            )
        )
        or 0,
        "warning_days": warn_days,
    }

    import_requests = await _grouped(db, ImportRequest.status)
    import_requests["created_in_range"] = (
        await db.scalar(
            select(func.count()).where(
                ImportRequest.created_at >= lo, ImportRequest.created_at < hi
            )
        )
        or 0
    )
    assignments = await _grouped(db, CnfAssignment.status)
    links_pending = (
        await db.scalar(
            select(func.count()).where(
                ImportRequestExporter.status == ExporterLinkStatus.PENDING_CONFIRMATION
            )
        )
        or 0
    )
    complaints = await _grouped(db, Complaint.status)
    complaints["disputes_open"] = (
        await db.scalar(
            select(func.count()).where(
                Complaint.is_dispute,
                Complaint.status.in_([ComplaintStatus.OPEN, ComplaintStatus.IN_REVIEW]),
            )
        )
        or 0
    )
    day_ago = now - timedelta(hours=24)
    ai = {
        "last_24h": await _grouped(db, AiJob.status, AiJob.queued_at >= day_ago),
        "failures_by_service_24h": await _grouped(
            db,
            AiJob.service,
            AiJob.queued_at >= day_ago,
            AiJob.status.in_([AiJobStatus.FAILED, AiJobStatus.TIMED_OUT]),
        ),
    }
    pay_rows = await db.execute(
        select(Payment.purpose, Payment.is_test, func.count(), func.sum(Payment.amount_minor))
        .where(
            Payment.status == PaymentStatus.SUCCEEDED,
            Payment.created_at >= lo,
            Payment.created_at < hi,
        )
        .group_by(Payment.purpose, Payment.is_test)
    )
    payments: dict[str, Any] = {"real": {}, "test": {}}
    for purpose, is_test, count, total in pay_rows:
        payments["test" if is_test else "real"][purpose.value] = {
            "count": count,
            "amount": _taka(total),
        }
    payments["failed_in_range"] = (
        await db.scalar(
            select(func.count()).where(
                Payment.status == PaymentStatus.FAILED,
                Payment.created_at >= lo,
                Payment.created_at < hi,
            )
        )
        or 0
    )
    activity = await audit_rows(
        db,
        select(AuditLog)
        .where(AuditLog.action.like("admin.%"))
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(10),
    )
    return OverviewOut(
        date_from=start,
        date_to=end,
        users_by_role=users_by_role,
        new_registrations=sum(new_by_role.values()),
        new_registrations_by_role=new_by_role,
        accounts={s.value: accounts.get(s.value, 0) for s in AccountStatus},
        applications={s.value: applications.get(s.value, 0) for s in ApplicationStatus},
        oldest_waiting=oldest_waiting,
        licences=licences,
        import_requests=import_requests,
        assignments=assignments,
        exporter_links_pending=links_pending,
        complaints=complaints,
        ai_jobs=ai,
        payments=payments,
        recent_admin_activity=[audit_out(*r) for r in activity],
    )


# ---- reports --------------------------------------------------------------------------------


def _table(
    key: str,
    title: str,
    columns: list[tuple[str, str]],
    rows: list[dict[str, Any]],
    note: str | None = None,
) -> ReportTable:
    return ReportTable(
        key=key,
        title=title,
        columns=[ReportColumn(key=k, label=label) for k, label in columns],
        rows=rows,
        note=note,
    )


async def _platform(db: AsyncSession, lo: datetime, hi: datetime) -> ReportOut:
    business = User.role.notin_(list(STAFF_ROLES))
    day = func.date_trunc("day", User.created_at)
    regs = await db.execute(
        select(day, User.role, func.count())
        .where(business, User.created_at >= lo, User.created_at < hi)
        .group_by(day, User.role)
        .order_by(day)
    )
    by_day: dict[str, dict[str, Any]] = {}
    for d, role, n in regs:
        row = by_day.setdefault(
            d.date().isoformat(),
            {"date": d.date().isoformat(), "Importer": 0, "Exporter": 0, "C&F Agent": 0},
        )
        row[role_display(role)] = n
    decisions = await db.execute(
        select(BusinessApplication.status, func.count())
        .where(BusinessApplication.reviewed_at >= lo, BusinessApplication.reviewed_at < hi)
        .group_by(BusinessApplication.status)
    )
    decision_rows = [{"status": s.value, "count": n} for s, n in decisions]
    hours = (
        func.extract(
            "epoch",
            BusinessApplication.reviewed_at
            - func.coalesce(BusinessApplication.resubmitted_at, BusinessApplication.submitted_at),
        )
        / 3600
    )
    avg_hours = await db.scalar(
        select(func.avg(hours)).where(
            BusinessApplication.status.in_(
                [ApplicationStatus.APPROVED, ApplicationStatus.REJECTED]
            ),
            BusinessApplication.reviewed_at >= lo,
            BusinessApplication.reviewed_at < hi,
        )
    )
    accounts = await _grouped(db, User.account_status, business)
    return ReportOut(
        report="platform",
        date_from=lo.date(),
        date_to=(hi - timedelta(days=1)).date(),
        tables=[
            _table(
                "registrations",
                "New registrations by day",
                [
                    ("date", "Date"),
                    ("Importer", "Importers"),
                    ("Exporter", "Exporters"),
                    ("C&F Agent", "C&F agents"),
                ],
                list(by_day.values()),
            ),
            _table(
                "decisions",
                "Applications decided in range",
                [("status", "Current status"), ("count", "Applications")],
                decision_rows,
            ),
            _table(
                "accounts",
                "Business accounts by status (now)",
                [("status", "Status"), ("count", "Accounts")],
                [{"status": k, "count": v} for k, v in accounts.items()],
            ),
        ],
        summary={
            "new_registrations": sum(
                r["Importer"] + r["Exporter"] + r["C&F Agent"] for r in by_day.values()
            ),
            "average_review_hours": round(float(avg_hours), 1) if avg_hours is not None else None,
        },
    )


async def _trade(db: AsyncSession, lo: datetime, hi: datetime) -> ReportOut:
    in_range = and_(ImportRequest.created_at >= lo, ImportRequest.created_at < hi)
    by_status = await _grouped(db, ImportRequest.status, in_range)
    by_port = await _grouped(db, ImportRequest.port_of_entry, in_range)
    verifications = await _grouped(
        db,
        DocumentVerification.status,
        DocumentVerification.recorded_at >= lo,
        DocumentVerification.recorded_at < hi,
    )
    agent_rows = await db.execute(
        select(
            CnfAssignment.agent_company,
            func.count(),
            func.count().filter(CnfAssignment.status == AssignmentStatus.COMPLETED),
            func.count().filter(CnfAssignment.status == AssignmentStatus.DECLINED),
            func.avg(
                func.extract("epoch", CnfAssignment.completed_at - CnfAssignment.accepted_at)
                / 86400
            ),
        )
        .where(CnfAssignment.authorized_at >= lo, CnfAssignment.authorized_at < hi)
        .group_by(CnfAssignment.agent_company)
        .order_by(func.count().desc())
    )
    stage_rows = await _grouped(
        db,
        ClearanceStatusUpdate.stage,
        ClearanceStatusUpdate.created_at >= lo,
        ClearanceStatusUpdate.created_at < hi,
    )
    from app.models import ClearanceStage, PortOfEntry

    return ReportOut(
        report="trade",
        date_from=lo.date(),
        date_to=(hi - timedelta(days=1)).date(),
        tables=[
            _table(
                "requests",
                "Import requests created, by status",
                [("status", "Status"), ("count", "Requests")],
                [{"status": k, "count": v} for k, v in by_status.items()],
            ),
            _table(
                "ports",
                "Import requests by port of entry",
                [("port", "Port"), ("count", "Requests")],
                [{"port": PORT_LABELS[PortOfEntry(k)], "count": v} for k, v in by_port.items()],
            ),
            _table(
                "verifications",
                "Document verification results",
                [("result", "Result"), ("count", "Checks")],
                [{"result": k, "count": v} for k, v in verifications.items()],
            ),
            _table(
                "agents",
                "C&F agent activity",
                [
                    ("agent", "Agent"),
                    ("assigned", "Assigned"),
                    ("completed", "Completed"),
                    ("declined", "Declined"),
                    ("avg_days", "Average days to complete"),
                ],
                [
                    {
                        "agent": a,
                        "assigned": n,
                        "completed": c,
                        "declined": d,
                        "avg_days": round(float(avg), 1) if avg is not None else None,
                    }
                    for a, n, c, d, avg in agent_rows
                ],
            ),
            _table(
                "stages",
                "Clearance stage updates recorded",
                [("stage", "Stage"), ("count", "Updates")],
                [
                    {"stage": CLEARANCE_STAGE_LABELS[ClearanceStage(k)], "count": v}
                    for k, v in stage_rows.items()
                ],
            ),
        ],
        summary={
            "import_requests": sum(by_status.values()),
            "verified_documents": verifications.get(VerificationResult.VERIFIED.value, 0),
        },
    )


PAYMENT_PURPOSE_LABELS = {
    PaymentPurpose.REGISTRATION: "Registration fee",
    PaymentPurpose.HUMAN_REVIEW: "Human review fee",
    PaymentPurpose.RENEWAL: "Renewal fee",
    PaymentPurpose.HUMAN_CHECK: "Human document checking fee",
}


async def _revenue(db: AsyncSession, lo: datetime, hi: datetime) -> ReportOut:
    day = func.date_trunc("day", Payment.created_at)
    rows = await db.execute(
        select(
            day,
            Payment.purpose,
            Payment.is_test,
            func.count(),
            func.coalesce(func.sum(Payment.amount_minor), 0),
        )
        .where(
            Payment.status == PaymentStatus.SUCCEEDED,
            Payment.created_at >= lo,
            Payment.created_at < hi,
        )
        .group_by(day, Payment.purpose, Payment.is_test)
        .order_by(day)
    )
    daily = []
    totals = {"real": 0, "test": 0}
    for d, purpose, is_test, n, amount in rows:
        totals["test" if is_test else "real"] += amount
        daily.append(
            {
                "date": d.date().isoformat(),
                "purpose": PAYMENT_PURPOSE_LABELS.get(purpose, purpose.value),
                "test": "Yes" if is_test else "No",
                "count": n,
                "amount": _taka(amount),
            }
        )
    failed = await db.scalar(
        select(func.count()).where(
            Payment.status == PaymentStatus.FAILED,
            Payment.created_at >= lo,
            Payment.created_at < hi,
        )
    )
    return ReportOut(
        report="revenue",
        date_from=lo.date(),
        date_to=(hi - timedelta(days=1)).date(),
        tables=[
            _table(
                "payments",
                "Successful payments by day",
                [
                    ("date", "Date"),
                    ("purpose", "Purpose"),
                    ("test", "Test payment"),
                    ("count", "Payments"),
                    ("amount", "Amount (BDT)"),
                ],
                daily,
                note="Test payments come from the mock payment provider and are not revenue.",
            ),
        ],
        summary={
            "revenue": _taka(totals["real"]),
            "test_payments_total": _taka(totals["test"]),
            "failed_payments": failed or 0,
            "currency": "BDT",
        },
        unavailable=[
            {"item": "Refunds", "reason": "Refunds are not recorded on the platform yet."},
            {
                "item": "C&F service fees and commissions",
                "reason": "Not collected through Tradexa.",
            },
        ],
    )


async def _reviews(db: AsyncSession, lo: datetime, hi: datetime) -> ReportOut:
    rows = await db.execute(
        select(
            CnfAssignment.agent_company,
            func.count(CnfReview.id),
            func.avg(CnfReview.rating),
            func.count(CnfReview.id).filter(CnfReview.hidden_at.is_not(None)),
        )
        .join(CnfAssignment, CnfAssignment.id == CnfReview.assignment_id)
        .where(CnfReview.created_at >= lo, CnfReview.created_at < hi)
        .group_by(CnfAssignment.agent_company)
        .order_by(func.avg(CnfReview.rating).desc())
    )
    dist = await _grouped(
        db, CnfReview.rating, CnfReview.created_at >= lo, CnfReview.created_at < hi
    )
    return ReportOut(
        report="reviews",
        date_from=lo.date(),
        date_to=(hi - timedelta(days=1)).date(),
        tables=[
            _table(
                "agents",
                "Ratings by C&F agent",
                [
                    ("agent", "Agent"),
                    ("reviews", "Reviews"),
                    ("average", "Average rating"),
                    ("hidden", "Hidden"),
                ],
                [
                    {
                        "agent": a,
                        "reviews": n,
                        "average": round(float(avg), 2) if avg else None,
                        "hidden": h,
                    }
                    for a, n, avg, h in rows
                ],
            ),
            _table(
                "distribution",
                "Rating distribution",
                [("rating", "Stars"), ("count", "Reviews")],
                [{"rating": int(k), "count": dist.get(str(k), 0)} for k in range(5, 0, -1)],
            ),
        ],
        summary={"reviews": sum(dist.values())},
    )


async def _complaints(db: AsyncSession, lo: datetime, hi: datetime) -> ReportOut:
    in_range = and_(Complaint.created_at >= lo, Complaint.created_at < hi)
    by_category = await db.execute(
        select(
            Complaint.category,
            func.count(),
            func.count().filter(Complaint.is_dispute),
            func.count().filter(
                Complaint.status.in_([ComplaintStatus.RESOLVED, ComplaintStatus.DISMISSED])
            ),
        )
        .where(in_range)
        .group_by(Complaint.category)
    )
    hours = await db.scalar(
        select(
            func.avg(func.extract("epoch", Complaint.resolved_at - Complaint.created_at) / 3600)
        ).where(in_range, Complaint.resolved_at.is_not(None))
    )
    status = await _grouped(db, Complaint.status, in_range)
    return ReportOut(
        report="complaints",
        date_from=lo.date(),
        date_to=(hi - timedelta(days=1)).date(),
        tables=[
            _table(
                "categories",
                "Complaints by category",
                [
                    ("category", "Category"),
                    ("count", "Complaints"),
                    ("disputes", "Disputes"),
                    ("closed", "Closed"),
                ],
                [
                    {
                        "category": c.value.replace("_", " ").capitalize(),
                        "count": n,
                        "disputes": d,
                        "closed": closed,
                    }
                    for c, n, d, closed in by_category
                ],
            ),
            _table(
                "status",
                "Complaints by status",
                [("status", "Status"), ("count", "Complaints")],
                [{"status": k, "count": v} for k, v in status.items()],
            ),
        ],
        summary={
            "complaints": sum(status.values()),
            "average_hours_to_close": round(float(hours), 1) if hours is not None else None,
        },
    )


BUILDERS = {
    "platform": _platform,
    "trade": _trade,
    "revenue": _revenue,
    "reviews": _reviews,
    "complaints": _complaints,
}


async def report(
    db: AsyncSession, name: str, date_from: date | None, date_to: date | None
) -> ReportOut:
    if name not in BUILDERS:
        raise AppError(404, "NOT_FOUND", "Unknown report.")
    start, end = resolve_range(date_from, date_to)
    return await BUILDERS[name](db, _start(start), _end(end))


def to_csv(data: ReportOut) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([f"Tradexa {data.report} report", f"{data.date_from} to {data.date_to}"])
    for key, value in data.summary.items():
        writer.writerow([_cell(key.replace("_", " ").capitalize()), _cell(value)])
    for table in data.tables:
        writer.writerow([])
        writer.writerow([_cell(table.title)])
        if table.note:
            writer.writerow([_cell(table.note)])
        writer.writerow([_cell(c.label) for c in table.columns])
        for row in table.rows:
            writer.writerow([_cell(row.get(c.key)) for c in table.columns])
    for item in data.unavailable:
        writer.writerow([])
        writer.writerow([_cell(item["item"]), "Not available", _cell(item["reason"])])
    return buffer.getvalue().encode("utf-8-sig")


def to_xlsx(data: ReportOut) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    summary = workbook.active
    if summary is None:  # pragma: no cover - guarded above
        raise RuntimeError("summary is missing")
    summary.title = "Summary"
    summary.append([f"Tradexa {data.report} report"])
    summary["A1"].font = Font(bold=True, size=14)
    summary.append(["From", data.date_from.isoformat(), "To", data.date_to.isoformat()])
    for key, value in data.summary.items():
        summary.append([_cell(key.replace("_", " ").capitalize()), _value(value)])
    for item in data.unavailable:
        summary.append([_cell(item["item"]), "Not available", _cell(item["reason"])])
    for table in data.tables:
        sheet = workbook.create_sheet(table.key[:31])
        sheet.append([_cell(table.title)])
        sheet["A1"].font = Font(bold=True)
        if table.note:
            sheet.append([_cell(table.note)])
        sheet.append([_cell(c.label) for c in table.columns])
        for cell in sheet[sheet.max_row]:
            cell.font = Font(bold=True)
        for row in table.rows:
            sheet.append([_value(row.get(c.key)) for c in table.columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _value(value: Any) -> Any:
    if isinstance(value, (int, float)) or value is None:
        return value
    return _cell(value)
