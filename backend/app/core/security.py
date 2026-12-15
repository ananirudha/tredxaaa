"""Password hashing, access tokens and opaque one-time tokens."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings

_hasher = PasswordHasher()
# Used to spend the same time verifying when the account does not exist.
_DUMMY_HASH = _hasher.hash("tradexa-timing-equaliser")

MIN_PASSWORD_LENGTH = 8


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def new_opaque_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_access_token(
    user_id: uuid.UUID, membership_id: uuid.UUID, session_id: uuid.UUID
) -> tuple[str, int]:
    settings = get_settings()
    now = datetime.now(UTC)
    expires_in = settings.access_token_minutes * 60
    payload = {
        "sub": str(user_id),
        "mid": str(membership_id),
        "sid": str(session_id),
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
        "typ": "access",
    }
    return jwt.encode(payload, settings.signing_secret(), algorithm="HS256"), expires_in


def decode_access_token(token: str) -> dict:
    payload = jwt.decode(token, get_settings().signing_secret(), algorithms=["HS256"])
    if payload.get("typ") != "access":
        raise jwt.InvalidTokenError("Wrong token type")
    return payload


def create_file_token(version_id: uuid.UUID, seconds: int) -> str:
    """A short-lived link token for one document version (local storage downloads)."""
    now = datetime.now(UTC)
    payload = {"vid": str(version_id), "iat": now, "exp": now + timedelta(seconds=seconds), "typ": "file"}
    return jwt.encode(payload, get_settings().signing_secret(), algorithm="HS256")


def decode_file_token(token: str) -> uuid.UUID:
    payload = jwt.decode(token, get_settings().signing_secret(), algorithms=["HS256"])
    if payload.get("typ") != "file":
        raise jwt.InvalidTokenError("Wrong token type")
    return uuid.UUID(payload["vid"])
