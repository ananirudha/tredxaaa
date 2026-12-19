"""Audit trail. Rows are append-only (a database trigger refuses UPDATE and DELETE)."""

import enum
import ipaddress
import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import current_user_agent
from app.models import AuditLog, AuditOutcome, User

REDACTED = "[redacted]"
# Any details key containing one of these (case-insensitive) is never stored.
_SECRET_KEY = re.compile(
    r"password|passwd|secret|token|otp|(^|_)code$|api_?key|authorization|cookie|credential|"
    r"hash|card_?number|pan$|cvv|wallet_?number|account_?number|file_?content|document_?text|"
    r"extracted_?text|storage_key",
    re.IGNORECASE,
)
_MAX_STRING = 2000


def redact(value: Any, _depth: int = 0) -> Any:
    """Copy of `value` with secret-looking keys replaced and long strings cut."""
    if _depth > 6:
        return REDACTED
    if isinstance(value, dict):
        return {
            str(k): (REDACTED if _SECRET_KEY.search(str(k)) else redact(v, _depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v, _depth + 1) for v in value[:200]]
    if isinstance(value, str) and len(value) > _MAX_STRING:
        return value[:_MAX_STRING] + "…"
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    if isinstance(value, date):  # also datetime
        return value.isoformat()
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)  # anything else JSON can't store


def record(
    db: AsyncSession,
    action: str,
    *,
    actor_id: uuid.UUID | None = None,
    target_user_id: uuid.UUID | None = None,
    ip: str | None = None,
    details: dict[str, Any] | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    user_agent: str | None = None,
) -> None:
    """Add an audit row to the current transaction. `details` is redacted before storing."""
    row = AuditLog(
        action=action,
        actor_id=actor_id,
        target_user_id=target_user_id,
        ip=_valid_ip(ip),
        details=redact(details or {}),
        entity_type=entity_type,
        entity_id=str(entity_id)[:64] if entity_id is not None else None,
        outcome=outcome,
        user_agent=(user_agent or current_user_agent.get() or None),
    )
    if row.user_agent:
        row.user_agent = row.user_agent[:512]
    if actor_id is not None:
        # Filled inside the INSERT from the actor's current role: no extra round trip.
        row.actor_role = select(User.role).where(User.id == actor_id).scalar_subquery()
    db.add(row)


def _valid_ip(ip: str | None) -> str | None:
    if not ip:
        return None
    try:
        return str(ipaddress.ip_address(ip))
    except ValueError:
        return None
