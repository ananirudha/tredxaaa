"""Read-only audit log viewer and CSV export for administrators."""

import csv
import io
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import AuditLog, AuditOutcome, User
from app.schemas.admin import AuditEventOut, AuditPage, AuditQuery
from app.schemas.common import role_display, role_from_display

EXPORT_LIMIT = 50_000

Row = tuple[AuditLog, str | None, str | None, str | None, str | None]


def _name(first: str | None, last: str | None) -> str | None:
    return f"{first} {last}".strip() if first is not None else None


def audit_out(
    log: AuditLog, a_first: str | None, a_last: str | None, t_first: str | None, t_last: str | None
) -> AuditEventOut:
    return AuditEventOut(
        id=log.id,
        created_at=log.created_at,
        action=log.action,
        outcome=log.outcome.value,
        actor_id=log.actor_id,
        actor_name=_name(a_first, a_last),
        actor_role=role_display(log.actor_role) if log.actor_role else None,
        target_user_id=log.target_user_id,
        target_name=_name(t_first, t_last),
        entity_type=log.entity_type,
        entity_id=log.entity_id,
        ip=str(log.ip) if log.ip else None,
        user_agent=log.user_agent,
        details=log.details or {},
    )


async def audit_rows(db: AsyncSession, stmt: Select[Any]) -> list[Row]:
    """Run an AuditLog select with actor and target names joined in (no N+1)."""
    actor = aliased(User)
    target = aliased(User)
    rows = await db.execute(
        stmt.add_columns(actor.first_name, actor.last_name, target.first_name, target.last_name)
        .outerjoin(actor, actor.id == AuditLog.actor_id)
        .outerjoin(target, target.id == AuditLog.target_user_id)
    )
    return [(log, af, al, tf, tl) for log, af, al, tf, tl in rows]


def _filtered(query: AuditQuery) -> Select[Any]:
    stmt = select(AuditLog)
    if query.actor_id:
        stmt = stmt.where(AuditLog.actor_id == query.actor_id)
    if query.actor_role:
        stmt = stmt.where(AuditLog.actor_role == role_from_display(query.actor_role))
    if query.action:
        if query.action.endswith("*"):
            prefix = query.action[:-1].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            stmt = stmt.where(AuditLog.action.like(prefix + "%"))
        else:
            stmt = stmt.where(AuditLog.action == query.action)
    if query.entity_type:
        stmt = stmt.where(AuditLog.entity_type == query.entity_type)
    if query.entity_id:
        stmt = stmt.where(AuditLog.entity_id == query.entity_id)
    if query.target_user_id:
        stmt = stmt.where(AuditLog.target_user_id == query.target_user_id)
    if query.outcome:
        stmt = stmt.where(AuditLog.outcome == AuditOutcome(query.outcome))
    if query.date_from:
        stmt = stmt.where(AuditLog.created_at >= datetime.combine(query.date_from, time.min))
    if query.date_to:
        end = datetime.combine(query.date_to + timedelta(days=1), time.min)
        stmt = stmt.where(AuditLog.created_at < end)
    return stmt


async def list_events(db: AsyncSession, query: AuditQuery) -> AuditPage:
    stmt = _filtered(query)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await audit_rows(
        db,
        stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .offset((query.page - 1) * query.size)
        .limit(query.size),
    )
    return AuditPage(
        items=[audit_out(*r) for r in rows], total=total, page=query.page, size=query.size
    )


async def actions(db: AsyncSession) -> list[str]:
    return list(await db.scalars(select(AuditLog.action).distinct().order_by(AuditLog.action)))


def _cell(value: Any) -> str:
    """Neutralise spreadsheet formulas in exported text (CSV injection)."""
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


async def export_csv(db: AsyncSession, query: AuditQuery) -> tuple[bytes, int]:
    rows = await audit_rows(
        db,
        _filtered(query)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(EXPORT_LIMIT),
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "Time (UTC)",
            "Action",
            "Outcome",
            "Actor",
            "Actor role",
            "Target",
            "Entity type",
            "Entity ID",
            "IP",
            "User agent",
            "Details",
        ]
    )
    import json

    for row in rows:
        event = audit_out(*row)
        writer.writerow(
            [
                _cell(event.created_at.isoformat()),
                _cell(event.action),
                _cell(event.outcome),
                _cell(event.actor_name or event.actor_id),
                _cell(event.actor_role),
                _cell(event.target_name or event.target_user_id),
                _cell(event.entity_type),
                _cell(event.entity_id),
                _cell(event.ip),
                _cell(event.user_agent),
                _cell(json.dumps(event.details, default=str, ensure_ascii=False)),
            ]
        )
    return buffer.getvalue().encode("utf-8-sig"), len(rows)
