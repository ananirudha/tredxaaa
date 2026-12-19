"""Registration payments behind a provider interface (see base.PaymentProvider)."""

from app.config import Settings
from app.services.payments.base import ChargeResult, PaymentProvider
from app.services.payments.mock import MockPaymentProvider

__all__ = ["ChargeResult", "MockPaymentProvider", "PaymentProvider", "get_provider"]


def get_provider(settings: Settings, *, simulate_failure: bool = False) -> PaymentProvider:
    # TODO(payments): add "sslcommerz" here - see backend/README.md "Payments". SSLCommerz is
    # asynchronous: charge() starts a session and returns PENDING with the gateway URL, and an
    # IPN/webhook endpoint verifies the transaction server-side before marking it SUCCEEDED.
    if settings.PAYMENT_PROVIDER == "mock":
        return MockPaymentProvider(simulate_failure=simulate_failure)
    raise RuntimeError(f"Unknown PAYMENT_PROVIDER {settings.PAYMENT_PROVIDER!r}")
