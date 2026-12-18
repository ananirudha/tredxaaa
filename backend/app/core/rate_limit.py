"""Rate limiting with slowapi.

`limiter` is the slowapi Limiter used for per-IP decorator limits on routes.
`enforce()` applies keyed limits (per email, per IP+email) from inside a route, once the
request body has been parsed, using the same limiter storage.
"""

from fastapi import Request
from limits import parse
from slowapi import Limiter

from app.config import get_settings
from app.core.errors import AppError


def client_ip(request: Request) -> str:
    # Behind a proxy, run Uvicorn with --proxy-headers so request.client is the real client.
    return request.client.host if request.client else "unknown"


_settings = get_settings()

limiter = Limiter(
    key_func=client_ip,
    storage_uri=_settings.RATE_LIMIT_STORAGE_URI,
    enabled=_settings.RATE_LIMIT_ENABLED,
    headers_enabled=False,
    key_prefix="tradexa",
)


def enforce(scope: str, limits: list[str], *keys: str) -> None:
    """Raise 429 if any of `limits` is exceeded for any of `keys` within `scope`."""
    if not limiter.enabled:
        return
    for key in keys:
        for limit in limits:
            if not limiter.limiter.hit(parse(limit), "tradexa", scope, key.lower()):
                raise AppError(
                    429,
                    "RATE_LIMITED",
                    "Too many attempts. Please wait a moment and try again.",
                )


def reset_rate_limits() -> None:
    limiter.reset()
