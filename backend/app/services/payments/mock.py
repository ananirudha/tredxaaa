import secrets

from app.models import BusinessApplication, Payment, PaymentStatus
from app.services.payments.base import ChargeResult

MOCK_FAILURE = "Mock payment failed. Please try again."


class MockPaymentProvider:
    """No money moves. Succeeds immediately unless the client asked to simulate a failure."""

    name = "mock"

    def __init__(self, *, simulate_failure: bool = False) -> None:
        self.simulate_failure = simulate_failure

    async def charge(self, payment: Payment, application: BusinessApplication) -> ChargeResult:
        if self.simulate_failure:
            return ChargeResult(PaymentStatus.FAILED, failure_reason=MOCK_FAILURE)
        return ChargeResult(PaymentStatus.SUCCEEDED, provider_ref=f"MOCK-{secrets.token_hex(8)}")
