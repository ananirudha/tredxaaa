"""Background checks that run inside the API process.

Several API instances may run at once; a transaction-level advisory lock makes sure only
one of them runs a round. Notifications are deduplicated per day, so a missed or repeated
round never spams administrators.
"""

import asyncio
from typing import Any

import structlog
from sqlalchemy import text

log = structlog.get_logger(__name__)

LOCK_KEY = 0x7472_6164_6578  # "tradex"


async def run_once() -> dict[str, Any] | None:
    """One round. Returns None if another instance holds the lock."""
    from app import db as app_db  # looked up at call time: tests swap SessionLocal
    from app.services import admin_trade_service, renewal_service

    async with app_db.SessionLocal() as session:
        try:
            locked = await session.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": LOCK_KEY}
            )
            if not locked:
                await session.rollback()
                return None
            result = await admin_trade_service.run_periodic_checks(session)
            result["renewal_reminders"] = await renewal_service.send_reminders(session)
            await app_db._commit(session)
            return result
        except Exception:
            await app_db._rollback(session)
            raise


async def periodic_checks(interval_seconds: int) -> None:
    await asyncio.sleep(min(60, interval_seconds))  # let startup finish first
    while True:
        try:
            result = await run_once()
            if result:
                log.info("periodic_checks", **result)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # keep the loop alive; the next round tries again
            log.error("periodic_checks_failed", error_type=type(exc).__name__)
        await asyncio.sleep(interval_seconds)
