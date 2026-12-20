"""Platform settings editable in Application Admin.

Each key has a type, a validator and a default from config.py/env. Values are read when used
(for example the fee at charge time), so a change never alters past records.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import now_utc
from app.models import (
    IMPORTER_DOCUMENT_TYPES,
    DocumentKind,
    PlatformSetting,
    Role,
    TradeDocumentType,
    User,
)
from app.services import audit_service

BUSINESS_ROLES = (Role.IMPORTER, Role.EXPORTER, Role.CNF_AGENT)


@dataclass(frozen=True)
class Spec:
    label: str
    group: str
    default: Callable[[], Any]
    validate: Callable[[Any], Any]
    help: str = ""


def _int_range(low: int, high: int, label: str) -> Callable[[Any], int]:
    def check(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{label} must be a whole number.")
        if not low <= value <= high:
            raise ValueError(f"{label} must be between {low:,} and {high:,}.")
        return value

    return check


def _registration_documents(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, dict):
        raise ValueError("Give the required documents for each account type.")
    out: dict[str, list[str]] = {}
    for role in BUSINESS_ROLES:
        kinds = value.get(role.value)
        if not isinstance(kinds, list) or not all(isinstance(k, str) for k in kinds):
            raise ValueError(f"Give a list of document kinds for {role.value}.")
        valid = {k.value for k in DocumentKind}
        unknown = sorted(set(kinds) - valid)
        if unknown:
            raise ValueError(f"Unknown document kind: {', '.join(unknown)}.")
        if DocumentKind.LICENCE.value not in kinds:
            raise ValueError("The licence certificate is always required.")
        out[role.value] = sorted(set(kinds), key=[k.value for k in DocumentKind].index)
    extra = set(value) - {r.value for r in BUSINESS_ROLES}
    if extra:
        raise ValueError(f"Unknown account type: {', '.join(sorted(extra))}.")
    return out


def _trade_documents(value: Any) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
        raise ValueError("Give a list of document types.")
    valid = [t.value for t in IMPORTER_DOCUMENT_TYPES if t is not TradeDocumentType.OTHER]
    unknown = sorted(set(value) - set(valid))
    if unknown:
        raise ValueError(f"Unknown or optional-only document type: {', '.join(unknown)}.")
    if not value:
        raise ValueError("At least one document type must be required.")
    return sorted(set(value), key=valid.index)


def _reminder_days(value: Any) -> list[int]:
    if not isinstance(value, list) or not value:
        raise ValueError("Give a list of days, for example [60, 30, 7, 1].")
    days = set()
    for item in value:
        if not isinstance(item, int) or isinstance(item, bool) or not 1 <= item <= 365:
            raise ValueError("Each reminder must be a whole number of days from 1 to 365.")
        days.add(item)
    if len(days) > 10:
        raise ValueError("Use at most 10 reminder intervals.")
    return sorted(days, reverse=True)


def _defaults_registration() -> dict[str, list[str]]:
    required = [
        DocumentKind.LICENCE.value,
        DocumentKind.TRADE_LICENCE.value,
        DocumentKind.ETIN.value,
    ]
    return {role.value: list(required) for role in BUSINESS_ROLES}


SPECS: dict[str, Spec] = {
    "registration_fee_minor": Spec(
        "Registration fee (poisha)",
        "fees",
        lambda: get_settings().REGISTRATION_FEE_MINOR,
        _int_range(0, 100_000_000, "The registration fee"),
        "Charged when a business submits its registration. 100000 = ৳1,000.",
    ),
    "human_review_fee_minor": Spec(
        "Human document review fee (poisha)",
        "fees",
        lambda: get_settings().HUMAN_REVIEW_FEE_MINOR,
        _int_range(100, 100_000_000, "The human review fee"),
        "Charged when an importer asks for a paid human review of a document.",
    ),
    "registration_required_documents": Spec(
        "Required registration documents",
        "documents",
        _defaults_registration,
        _registration_documents,
        "Which registration documents each account type must upload.",
    ),
    "trade_required_documents": Spec(
        "Required shipment documents",
        "documents",
        lambda: [t.value for t in IMPORTER_DOCUMENT_TYPES if t is not TradeDocumentType.OTHER],
        _trade_documents,
        "Documents an importer must upload before submitting an import request.",
    ),
    "renewal_fee_minor": Spec(
        "Annual renewal fee (poisha)",
        "fees",
        lambda: 50_000,
        _int_range(0, 100_000_000, "The renewal fee"),
        "Charged when a business submits an annual document renewal. 50000 = ৳500.",
    ),
    "renewal_reminder_days": Spec(
        "Renewal reminders (days before expiry)",
        "workflow",
        lambda: [60, 30, 7, 1],
        _reminder_days,
        "Businesses are reminded this many days before a registration document expires.",
    ),
    "review_sla_hours": Spec(
        "Verification review time (hours)",
        "workflow",
        lambda: 24,
        _int_range(1, 720, "The review time"),
        "Shown to applicants as the expected review time.",
    ),
    "licence_expiry_warning_days": Spec(
        "Licence expiry warning (days)",
        "workflow",
        lambda: 30,
        _int_range(1, 365, "The warning window"),
    ),
    "flag_acceptance_days": Spec(
        "Flag: awaiting acceptance after (days)", "flags", lambda: 3, _int_range(1, 90, "Days")
    ),
    "flag_stage_idle_days": Spec(
        "Flag: no clearance update after (days)", "flags", lambda: 14, _int_range(1, 180, "Days")
    ),
    "flag_exporter_link_days": Spec(
        "Flag: exporter link unconfirmed after (days)",
        "flags",
        lambda: 7,
        _int_range(1, 90, "Days"),
    ),
    "flag_ai_failures": Spec(
        "Flag: failed AI jobs on one request",
        "flags",
        lambda: 3,
        _int_range(1, 50, "The failure count"),
    ),
    "ai_timeout_seconds": Spec(
        "AI request timeout (seconds)",
        "ai",
        lambda: int(get_settings().AI_REQUEST_TIMEOUT_SECONDS),
        _int_range(5, 600, "The timeout"),
    ),
    "ai_rate_limit_per_minute": Spec(
        "AI requests per user per minute", "ai", lambda: 10, _int_range(1, 120, "The limit")
    ),
}


async def get(db: AsyncSession, key: str) -> Any:
    row = await db.get(PlatformSetting, key)
    return row.value if row is not None else SPECS[key].default()


async def get_many(db: AsyncSession, *keys: str) -> dict[str, Any]:
    rows = await db.scalars(select(PlatformSetting).where(PlatformSetting.key.in_(keys)))
    stored = {r.key: r.value for r in rows}
    return {k: stored[k] if k in stored else SPECS[k].default() for k in keys}


async def list_all(db: AsyncSession) -> list[dict[str, Any]]:
    rows = {r.key: r for r in await db.scalars(select(PlatformSetting))}
    out = []
    for key, spec in SPECS.items():
        row = rows.get(key)
        out.append(
            {
                "key": key,
                "label": spec.label,
                "group": spec.group,
                "help": spec.help,
                "value": row.value if row else spec.default(),
                "default": spec.default(),
                "updated_at": row.updated_at if row else None,
                "updated_by": row.updated_by if row else None,
            }
        )
    return out


async def update(
    db: AsyncSession,
    admin: User,
    key: str,
    value: Any,
    expected_updated_at: datetime | None,
    ip: str | None,
) -> dict[str, Any]:
    spec = SPECS.get(key)
    if spec is None:
        raise AppError(404, "NOT_FOUND", "Unknown setting.")
    try:
        clean = spec.validate(value)
    except ValueError as exc:
        raise AppError(422, "VALIDATION_ERROR", str(exc), {"value": str(exc)}) from None

    row = await db.get(PlatformSetting, key, with_for_update=True)
    current_stamp = row.updated_at if row else None
    # Optimistic lock: the client sends the updated_at it saw (null = never changed).
    if current_stamp != expected_updated_at:
        raise AppError(
            409,
            "SETTING_CHANGED",
            "Someone else changed this setting. Reload to see the current value.",
        )
    old = row.value if row else spec.default()
    if row is None:
        row = PlatformSetting(key=key, value=clean, updated_by=admin.id, updated_at=now_utc())
        db.add(row)
    else:
        row.value = clean
        row.updated_by = admin.id
        row.updated_at = now_utc()
    audit_service.record(
        db,
        "admin.setting_changed",
        actor_id=admin.id,
        ip=ip,
        entity_type="config",
        entity_id=key,
        details={"key": key, "old": old, "new": clean},
    )
    await db.flush()
    return next(item for item in await list_all(db) if item["key"] == key)


async def required_registration_documents(db: AsyncSession, role: Role) -> list[DocumentKind]:
    value = await get(db, "registration_required_documents")
    return [DocumentKind(k) for k in value.get(role.value, [])]


async def required_trade_documents(db: AsyncSession) -> list[TradeDocumentType]:
    return [TradeDocumentType(k) for k in await get(db, "trade_required_documents")]
