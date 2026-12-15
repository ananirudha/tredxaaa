import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

PageName = Literal["Documents", "Clearance", "Orders", "Requests", "Shipments", "Messages"]


class NotificationOut(BaseModel):
    id: uuid.UUID
    kind: str
    level: str
    title: str
    body: str
    shipment_id: uuid.UUID | None
    target_type: str | None
    target_id: uuid.UUID | None
    page: PageName
    read: bool
    created_at: datetime


class UnreadCount(BaseModel):
    unread: int


class MarkedRead(BaseModel):
    marked: int


class SearchResult(BaseModel):
    type: Literal["shipment", "order", "import_request", "document", "clearance"]
    id: uuid.UUID
    reference: str
    title: str
    subtitle: str | None
    shipment_id: uuid.UUID | None
    page: PageName


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]
