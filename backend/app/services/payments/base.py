from dataclasses import dataclass
from typing import Protocol

from app.models import BusinessApplication, Payment, PaymentStatus


@dataclass(frozen=True)
class ChargeResult:
    status: PaymentStatus
    provider_ref: str | None = None
    failure_reason: str | None = None


class PaymentProvider(Protocol):
    """Collects the registration fee. The amount is already on `payment` (from settings)."""

    name: str

    async def charge(self, payment: Payment, application: BusinessApplication) -> ChargeResult:
        """Return SUCCEEDED or FAILED, or PENDING for gateways confirmed later by webhook."""
        ...
