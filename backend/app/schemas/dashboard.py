import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.shipments import ShipmentOut


class ActiveImportsStat(BaseModel):
    count: int = Field(description="Shipments that are not delivered, cancelled or archived.")
    added_this_month: int


class InTransitStat(BaseModel):
    count: int
    arriving_soon: int = Field(description="In transit with an estimated arrival in the next 7 days.")
    arriving_soon_days: int


class DocumentHealthStat(BaseModel):
    percent: int | None = Field(
        description="Needed documents that are processed and verified, across active shipments. "
        "Null when no active shipment needs any document yet."
    )
    ready: int
    needed: int
    needs_attention: int
    missing: int


class OpenRequestsStat(BaseModel):
    available: bool
    count: int | None = Field(description="Import requests that are open (looking for an exporter).")
    drafts: int = 0
    active_orders: int = Field(default=0, description="Orders in draft or confirmed.")


class DashboardStats(BaseModel):
    active_imports: ActiveImportsStat
    in_transit: InTransitStat
    document_health: DocumentHealthStat
    open_requests: OpenRequestsStat


class PriorityIssue(BaseModel):
    severity: Literal["MISMATCH", "NEEDS_REVIEW", "UNREADABLE"]
    title: str
    message: str
    count: int


class PriorityShipment(BaseModel):
    shipment: ShipmentOut
    readiness_percent: int
    issue: PriorityIssue | None


AttentionLevel = Literal["HIGH", "DUE_SOON", "UPDATE"]


class AttentionItem(BaseModel):
    level: AttentionLevel
    kind: Literal[
        "mismatch",
        "unreadable",
        "needs_review",
        "missing_documents",
        "unconfirmed_conditions",
        "review_payment",
        "clearance_blocked",
    ]
    title: str
    detail: str
    shipment_id: uuid.UUID
    shipment_reference: str
    estimated_arrival: date | None
    page: Literal["Documents", "Shipments", "Clearance"]


class DashboardSummary(BaseModel):
    generated_at: datetime
    stats: DashboardStats
    priority: PriorityShipment | None
    attention: list[AttentionItem]
    attention_total: int
