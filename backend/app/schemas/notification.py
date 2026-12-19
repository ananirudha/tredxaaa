import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.models import Notification, RefreshToken
from app.schemas.common import StrictModel


class NotificationOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    link: dict[str, Any] | None
    entity_type: str | None
    entity_id: str | None
    read_at: datetime | None
    created_at: datetime

    @classmethod
    def from_row(cls, n: Notification) -> "NotificationOut":
        return cls(
            id=n.id,
            kind=n.kind,
            title=n.title,
            body=n.body,
            link=n.link,
            entity_type=n.entity_type,
            entity_id=n.entity_id or None,
            read_at=n.read_at,
            created_at=n.created_at,
        )


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    total: int
    unread: int
    page: int
    size: int


class UnreadCountOut(BaseModel):
    unread: int


class PreferenceOut(BaseModel):
    kind: str
    label: str
    email: bool


class PreferencesIn(StrictModel):
    email: dict[str, bool]


class SessionOut(BaseModel):
    family_id: uuid.UUID
    started_at: datetime
    last_active_at: datetime
    expires_at: datetime
    user_agent: str | None
    ip: str | None
    persistent: bool
    current: bool

    @classmethod
    def from_token(
        cls, token: RefreshToken, started: datetime | None, current: bool
    ) -> "SessionOut":
        return cls(
            family_id=token.family_id,
            started_at=started or token.created_at,
            last_active_at=token.created_at,
            expires_at=token.expires_at,
            user_agent=token.user_agent,
            ip=str(token.ip) if token.ip else None,
            persistent=token.persistent,
            current=current,
        )
