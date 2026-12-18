"""Async database engine, session factory and the per-request session dependency."""

from collections.abc import AsyncIterator, Awaitable, Callable

import structlog
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import get_settings
from app.core.errors import AppError

AfterCommit = Callable[[], Awaitable[None]]
_AFTER_COMMIT = "after_commit"
_ON_ROLLBACK = "on_rollback"

log = structlog.get_logger(__name__)


def build_engine(url: str | None = None) -> AsyncEngine:
    settings = get_settings()
    return create_async_engine(
        url or settings.DATABASE_URL,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
    )


engine: AsyncEngine = build_engine()
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


def after_commit(session: AsyncSession, callback: AfterCommit) -> None:
    """Run `callback` once the request's transaction has committed (for example, send mail)."""
    session.info.setdefault(_AFTER_COMMIT, []).append(callback)


def on_rollback(session: AsyncSession, callback: AfterCommit) -> None:
    """Run `callback` if the request's transaction is rolled back (for example, delete a file)."""
    session.info.setdefault(_ON_ROLLBACK, []).append(callback)


async def _run_callbacks(session: AsyncSession, key: str) -> None:
    callbacks: list[AfterCommit] = session.info.pop(key, [])
    for callback in callbacks:
        try:
            await callback()
        except Exception as exc:
            log.error("transaction_callback_failed", hook=key, error_type=type(exc).__name__)


async def _commit(session: AsyncSession) -> None:
    await session.commit()
    session.info.pop(_ON_ROLLBACK, None)
    await _run_callbacks(session, _AFTER_COMMIT)


async def _rollback(session: AsyncSession) -> None:
    await session.rollback()
    session.info.pop(_AFTER_COMMIT, None)
    await _run_callbacks(session, _ON_ROLLBACK)


async def get_db() -> AsyncIterator[AsyncSession]:
    """One transaction per request: commit on success, roll back on any error.

    An AppError raised with persist=True is still committed (failed-login counters, OTP
    attempts), and its after-commit callbacks still run.
    """
    async with SessionLocal() as session:
        try:
            yield session
        except AppError as exc:
            if exc.persist:
                await _commit(session)
            else:
                await _rollback(session)
            raise
        except BaseException:
            await _rollback(session)
            raise
        else:
            await _commit(session)
