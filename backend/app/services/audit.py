import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.deps import RequestMeta
from app.models import AuditLog


def record(
    db: Session,
    action: str,
    *,
    meta: RequestMeta | None = None,
    actor_user_id: uuid.UUID | None = None,
    company_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an audit entry to the current transaction. Callers commit."""
    db.add(
        AuditLog(
            action=action,
            actor_user_id=actor_user_id,
            company_id=company_id,
            target_type=target_type,
            target_id=str(target_id) if target_id else None,
            ip_address=meta.ip_address if meta else None,
            user_agent=meta.user_agent if meta else None,
            details=details or {},
        )
    )
