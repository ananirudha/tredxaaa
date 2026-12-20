"""Carrier / Customs tracking integration point.

TrackingProvider is the contract a future authorized carrier or Customs integration
implements. Only such an integration may record OFFICIAL, verified events; no user endpoint
can. The default NoopTrackingProvider fetches nothing and never invents tracking data.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.config import get_settings
from app.models import Shipment, ShipmentMilestone


@dataclass(frozen=True)
class TrackingUpdate:
    milestone: ShipmentMilestone
    occurred_at: datetime
    description: str
    location: str | None = None


class TrackingProvider(Protocol):
    name: str

    @property
    def connected(self) -> bool: ...

    async def fetch(self, shipment: Shipment) -> list[TrackingUpdate]:
        """Official updates for a shipment, newest last. Empty when nothing is known."""
        ...


class NoopTrackingProvider:
    """No official source is connected: returns nothing, fabricates nothing."""

    name = "none"

    @property
    def connected(self) -> bool:
        return False

    async def fetch(self, shipment: Shipment) -> list[TrackingUpdate]:
        return []


class PushTrackingProvider:
    """An authorized integrator pushes signed official updates (official_updates_service);
    there is nothing to fetch."""

    def __init__(self, name: str) -> None:
        self.name = name

    @property
    def connected(self) -> bool:
        return True

    async def fetch(self, shipment: Shipment) -> list[TrackingUpdate]:
        return []


def get_tracking_provider() -> TrackingProvider:
    settings = get_settings()
    if settings.OFFICIAL_UPDATES_SECRET is not None:
        return PushTrackingProvider(settings.OFFICIAL_UPDATES_SOURCE_NAME)
    return NoopTrackingProvider()
