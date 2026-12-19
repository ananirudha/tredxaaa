from dataclasses import dataclass
from typing import Protocol

from app.models import Payment, PaymentStatus


@dataclass(frozen=True)
class ChargeResult:
    status: PaymentStatus
    provider_ref: str | None = None
    failure_reason: str | None = None


class PaymentProvider(Protocol):
    """Collects a fee (registration or human review). The amount is already on `payment`,
    taken from platform settings, never from the client."""

    name: str

    async def charge(self, payment: Payment, subject: object | None = None) -> ChargeResult:
        """Return SUCCEEDED or FAILED, or PENDING for gateways confirmed later by webhook."""
        ...
