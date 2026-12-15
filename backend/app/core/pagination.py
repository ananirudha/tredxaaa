"""Keyset (cursor) pagination over (timestamp, id), newest first."""

import base64
import json
import uuid
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute

from app.core.errors import AppError

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


def encode_cursor(at: datetime, row_id: uuid.UUID) -> str:
    raw = json.dumps({"t": at.isoformat(), "i": str(row_id)}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
        return datetime.fromisoformat(data["t"]), uuid.UUID(data["i"])
    except (ValueError, KeyError, TypeError) as exc:
        raise AppError(400, "invalid_cursor", "The page cursor is not valid.") from exc


def apply_keyset(
    stmt: Select,
    time_col: InstrumentedAttribute,
    id_col: InstrumentedAttribute,
    cursor: str | None,
    limit: int,
) -> Select:
    if cursor:
        at, row_id = decode_cursor(cursor)
        stmt = stmt.where(or_(time_col < at, and_(time_col == at, id_col < row_id)))
    return stmt.order_by(time_col.desc(), id_col.desc()).limit(limit + 1)


def clamp_limit(limit: int | None) -> int:
    if limit is None:
        return DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))
