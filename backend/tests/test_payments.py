from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models import AuditLog, Payment, PaymentStatus
from app.services.payments import MockPaymentProvider, get_provider
from tests.test_applications import BASE, applicant, fill_steps

PAY = f"{BASE}/payments"


async def test_payment_refused_while_incomplete(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    headers = await applicant(client, db)
    response = await client.post(PAY, json={"method": "bKash"}, headers=headers)
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "APPLICATION_INCOMPLETE"
    # Names what is missing, keyed like the step endpoints (and documents.<KIND>).
    assert "contact_phone" in error["fields"]
    assert "company_name" in error["fields"]
    assert "licence_number" in error["fields"]
    assert "documents.LICENCE" in error["fields"]
    assert "documents.BIN" not in error["fields"]  # optional
    assert await db.scalar(select(func.count()).select_from(Payment)) == 0


async def test_mock_payment_succeeds_with_fee_from_settings(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    headers = await applicant(client, db)
    await fill_steps(client, headers)

    tampered = await client.post(PAY, json={"method": "bKash", "amount": 1}, headers=headers)
    assert tampered.status_code == 422  # the client can't set the amount

    response = await client.post(PAY, json={"method": "bKash"}, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "SUCCEEDED"
    assert body["method"] == "bKash"
    assert body["amount"] == 100000 and body["currency"] == "BDT"
    assert body["paid_at"] is not None and body["failure_reason"] is None

    payment = await db.scalar(select(Payment))
    assert payment is not None
    assert payment.provider == "mock" and payment.provider_ref
    me = (await client.get(BASE, headers=headers)).json()
    assert me["payment"]["status"] == "SUCCEEDED" and me["can_pay"] is False
    audit = await db.scalar(
        select(AuditLog).where(AuditLog.action == "application.payment_succeeded")
    )
    assert audit is not None and audit.details["amount_minor"] == 100000

    again = await client.post(PAY, json={"method": "Nagad"}, headers=headers)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "ALREADY_PAID"


async def test_simulated_failure_then_retry(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    await fill_steps(client, headers)
    failed = await client.post(
        PAY, json={"method": "Nagad", "simulate_failure": True}, headers=headers
    )
    assert failed.status_code == 200
    assert failed.json()["status"] == "FAILED"
    assert failed.json()["failure_reason"] == "Mock payment failed. Please try again."
    assert failed.json()["paid_at"] is None
    me = (await client.get(BASE, headers=headers)).json()
    assert me["payment"]["status"] == "FAILED" and me["can_pay"] is True

    unpaid = await client.post(f"{BASE}/submit", headers=headers)
    assert unpaid.json()["error"]["code"] == "PAYMENT_REQUIRED"

    retry = await client.post(PAY, json={"method": "Nagad"}, headers=headers)
    assert retry.json()["status"] == "SUCCEEDED"
    statuses = list(await db.scalars(select(Payment.status).order_by(Payment.created_at)))
    assert statuses == [PaymentStatus.FAILED, PaymentStatus.SUCCEEDED]


async def test_idempotency_key_returns_the_same_payment(
    client: httpx.AsyncClient, db: AsyncSession
) -> None:
    headers = await applicant(client, db)
    await fill_steps(client, headers)
    keyed = {**headers, "Idempotency-Key": "pay-7f3c9a"}
    first = await client.post(PAY, json={"method": "bKash"}, headers=keyed)
    second = await client.post(PAY, json={"method": "bKash"}, headers=keyed)
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert await db.scalar(select(func.count()).select_from(Payment)) == 1

    # The same key still answers after submission; a new key does not pay twice.
    await client.post(f"{BASE}/submit", headers=headers)
    third = await client.post(PAY, json={"method": "bKash"}, headers=keyed)
    assert third.json()["id"] == first.json()["id"]
    fresh = await client.post(
        PAY, json={"method": "bKash"}, headers={**headers, "Idempotency-Key": "other"}
    )
    assert fresh.status_code == 409

    bad = await client.post(
        PAY, json={"method": "bKash"}, headers={**headers, "Idempotency-Key": "has spaces"}
    )
    assert bad.status_code == 400


async def test_unknown_method_rejected(client: httpx.AsyncClient, db: AsyncSession) -> None:
    headers = await applicant(client, db)
    await fill_steps(client, headers)
    response = await client.post(PAY, json={"method": "Rocket"}, headers=headers)
    assert response.status_code == 422
    assert "method" in response.json()["error"]["fields"]


async def test_mock_provider_unit() -> None:
    provider = get_provider(Settings(), simulate_failure=False)
    assert isinstance(provider, MockPaymentProvider)
    payment: Any = object()
    ok = await provider.charge(payment, payment)
    assert ok.status is PaymentStatus.SUCCEEDED and ok.provider_ref
    failing = get_provider(Settings(), simulate_failure=True)
    failed = await failing.charge(payment, payment)
    assert failed.status is PaymentStatus.FAILED
    assert failed.failure_reason == "Mock payment failed. Please try again."
