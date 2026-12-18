"""Server-side verification of Google ID tokens."""

from typing import Any

import structlog
from anyio import to_thread
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from app.config import get_settings
from app.core.errors import AppError

log = structlog.get_logger(__name__)

_GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}


def _verify_sync(credential: str, client_id: str) -> dict[str, Any]:
    claims: dict[str, Any] = id_token.verify_oauth2_token(  # type: ignore[no-untyped-call]
        credential, google_requests.Request(), client_id
    )
    return claims


async def verify(credential: str) -> dict[str, Any]:
    """Check signature, audience (GOOGLE_CLIENT_ID), issuer, expiry and email_verified."""
    client_id = get_settings().GOOGLE_CLIENT_ID
    if not client_id:
        raise AppError(
            503, "GOOGLE_NOT_CONFIGURED", "Google sign-in is not configured on the server."
        )
    try:
        # google-auth fetches Google's certificates with blocking HTTP; keep it off the loop.
        claims = await to_thread.run_sync(_verify_sync, credential, client_id)
    except Exception as exc:
        log.info("google_token_rejected", error_type=type(exc).__name__)
        raise AppError(
            401, "GOOGLE_AUTH_FAILED", "Google sign-in failed. Please try again."
        ) from None

    if claims.get("iss") not in _GOOGLE_ISSUERS or not claims.get("sub"):
        raise AppError(401, "GOOGLE_AUTH_FAILED", "Google sign-in failed. Please try again.")
    if not claims.get("email") or claims.get("email_verified") is not True:
        raise AppError(
            401, "GOOGLE_EMAIL_UNVERIFIED", "Your Google account email address is not verified."
        )
    return claims
