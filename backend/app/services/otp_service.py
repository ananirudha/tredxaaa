"""One-time email codes: issue, verify, rate-limit resends."""

import uuid
from datetime import timedelta

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.errors import AppError
from app.core.security import constant_time_equals, generate_otp, hash_otp, now_utc
from app.models import EmailOtp, OtpPurpose
from app.services import email_service

log = structlog.get_logger(__name__)

_SUBJECTS = {
    OtpPurpose.EMAIL_VERIFY: "Your Tradexa verification code",
    OtpPurpose.APPROVAL_LOGIN: "Your Tradexa login code",
    OtpPurpose.PASSWORD_RESET: "Your Tradexa password reset code",
    OtpPurpose.EMAIL_CHANGE: "Confirm your new Tradexa email address",
}
_INTROS = {
    OtpPurpose.EMAIL_VERIFY: (
        "Use this code to verify your email address and continue registration."
    ),
    OtpPurpose.APPROVAL_LOGIN: (
        "Your business account has been approved. Use this code to finish signing in."
    ),
    OtpPurpose.PASSWORD_RESET: "Use this code to reset your Tradexa password.",
    OtpPurpose.EMAIL_CHANGE: "Use this code to confirm this address as your new Tradexa email.",
}

INVALID_CODE = "The code is incorrect or has expired. Request a new code."


def _invalid(message: str = INVALID_CODE, *, persist: bool = False) -> AppError:
    return AppError(400, "OTP_INVALID", message, {"code": message}, persist=persist)


async def issue(
    db: AsyncSession,
    email: str,
    purpose: OtpPurpose,
    *,
    user_id: uuid.UUID | None = None,
) -> bool:
    """Create and email a new code. Returns False (and sends nothing) during the resend
    cooldown, so callers can answer 200 either way."""
    settings = get_settings()
    now = now_utc()

    latest = await db.scalar(
        select(EmailOtp.created_at)
        .where(EmailOtp.email == email, EmailOtp.purpose == purpose)
        .order_by(EmailOtp.created_at.desc())
        .limit(1)
    )
    if latest and now - latest < timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS):
        log.info("otp_cooldown", purpose=purpose.value)
        return False

    # A new code invalidates every earlier unused code for the same address and purpose.
    await db.execute(
        update(EmailOtp)
        .where(
            EmailOtp.email == email,
            EmailOtp.purpose == purpose,
            EmailOtp.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )

    code = generate_otp()
    db.add(
        EmailOtp(
            email=email,
            user_id=user_id,
            purpose=purpose,
            code_hash=hash_otp(code, email, purpose.value),
            expires_at=now + timedelta(minutes=settings.OTP_TTL_MINUTES),
            max_attempts=settings.OTP_MAX_ATTEMPTS,
            created_at=now,
        )
    )
    await db.flush()

    if settings.is_development or settings.DEMO_LOG_OTP_CODES:
        # Development convenience, or an explicit demo opt-in (DEMO_LOG_OTP_CODES) where
        # email can't be delivered. Off by default in test and production.
        log.warning("dev_otp_code", purpose=purpose.value, email=email, dev_code=code)

    email_service.queue(
        db,
        email,
        _SUBJECTS[purpose],
        "otp.html",
        code=code,
        intro=_INTROS[purpose],
        minutes=settings.OTP_TTL_MINUTES,
    )
    return True


async def verify(
    db: AsyncSession,
    email: str,
    purpose: OtpPurpose,
    code: str,
    *,
    user_id: uuid.UUID | None = None,
) -> EmailOtp:
    """Check a code: hash compare, expiry, attempt limit, single use.

    Wrong guesses are counted even though the request fails (persist=True).
    """
    now = now_utc()
    otp = await db.scalar(
        select(EmailOtp)
        .where(
            EmailOtp.email == email,
            EmailOtp.purpose == purpose,
            EmailOtp.consumed_at.is_(None),
        )
        .order_by(EmailOtp.created_at.desc())
        .limit(1)
        .with_for_update()
    )
    if otp is None or (user_id is not None and otp.user_id != user_id):
        raise _invalid()
    if otp.expires_at <= now:
        raise _invalid("This code has expired. Request a new code.")
    if otp.attempts >= otp.max_attempts:
        raise _invalid("Too many incorrect attempts. Request a new code.")

    if not constant_time_equals(otp.code_hash, hash_otp(code, email, purpose.value)):
        otp.attempts += 1
        remaining = otp.max_attempts - otp.attempts
        if remaining <= 0:
            raise _invalid("Too many incorrect attempts. Request a new code.", persist=True)
        raise _invalid(
            f"The code is incorrect. {remaining} attempt{'s' if remaining != 1 else ''} left.",
            persist=True,
        )

    otp.consumed_at = now
    return otp
