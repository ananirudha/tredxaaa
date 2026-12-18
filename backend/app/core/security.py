"""Password hashing, JWTs, refresh-token and OTP helpers."""

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.config import get_settings

if TYPE_CHECKING:
    from starlette.responses import Response

_password_hash = PasswordHash((Argon2Hasher(),))  # Argon2id

# Verified against when the user does not exist, so timing does not reveal accounts.
_DUMMY_HASH = _password_hash.hash(secrets.token_urlsafe(16))

ACCESS_TOKEN_TYPE = "access"  # noqa: S105 - token type label, not a secret
EMAIL_VERIFICATION_TOKEN_TYPE = "email_verification"  # noqa: S105


class TokenError(Exception):
    pass


def now_utc() -> datetime:
    return datetime.now(UTC)


# ---- passwords -----------------------------------------------------------


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        _password_hash.verify(password, _DUMMY_HASH)
        return False
    try:
        return _password_hash.verify(password, password_hash)
    except Exception:
        return False


# ---- JWTs ----------------------------------------------------------------


def _encode(claims: dict[str, Any]) -> str:
    settings = get_settings()
    return jwt.encode(claims, settings.JWT_SECRET.get_secret_value(), settings.JWT_ALGORITHM)


def _decode(token: str, expected_type: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            settings.JWT_SECRET.get_secret_value(),
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub", "type"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
    if claims.get("type") != expected_type:
        raise TokenError("wrong token type")
    return claims


def create_access_token(user_id: uuid.UUID, role: str, status: str) -> tuple[str, int]:
    settings = get_settings()
    issued = now_utc()
    lifetime = timedelta(minutes=settings.ACCESS_TOKEN_MINUTES)
    token = _encode(
        {
            "sub": str(user_id),
            "role": role,
            "status": status,
            "iat": issued,
            "exp": issued + lifetime,
            "jti": uuid.uuid4().hex,
            "type": ACCESS_TOKEN_TYPE,
        }
    )
    return token, int(lifetime.total_seconds())


def decode_access_token(token: str) -> dict[str, Any]:
    return _decode(token, ACCESS_TOKEN_TYPE)


def create_email_verification_token(email: str) -> str:
    settings = get_settings()
    issued = now_utc()
    return _encode(
        {
            "sub": email.lower(),
            "iat": issued,
            "exp": issued + timedelta(minutes=settings.EMAIL_VERIFICATION_TOKEN_MINUTES),
            "jti": uuid.uuid4().hex,
            "type": EMAIL_VERIFICATION_TOKEN_TYPE,
        }
    )


def email_from_verification_token(token: str) -> str:
    return str(_decode(token, EMAIL_VERIFICATION_TOKEN_TYPE)["sub"])


# ---- refresh tokens ------------------------------------------------------


def new_refresh_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---- OTP codes -----------------------------------------------------------


def generate_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp(code: str, email: str, purpose: str) -> str:
    key = get_settings().OTP_HMAC_KEY.get_secret_value().encode()
    message = f"{purpose}:{email.lower()}:{code}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# ---- refresh cookie --------------------------------------------------------

REFRESH_COOKIE = "tradexa_refresh"
REFRESH_COOKIE_PATH = "/api/auth"


def set_refresh_cookie(response: "Response", token: str, *, persistent: bool, max_age: int) -> None:
    """httpOnly, SameSite=Lax, Path=/api/auth. Persistent only with "Keep me signed in"."""
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=max_age if persistent else None,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=get_settings().is_production,
    )


def clear_refresh_cookie(response: "Response") -> None:
    response.delete_cookie(
        REFRESH_COOKIE,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=get_settings().is_production,
    )
