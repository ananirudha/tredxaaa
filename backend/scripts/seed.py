"""Create the Administrator and Developer accounts from environment settings.

Idempotent: existing accounts keep their password unless --reset-passwords is given,
but their role, status and active flag are put back to the seeded values.

    uv run python -m scripts.seed [--reset-passwords]
"""

import argparse
import asyncio
import sys
from dataclasses import dataclass

from pydantic import SecretStr
from sqlalchemy import select

from app.config import get_settings
from app.core.security import hash_password, now_utc
from app.db import SessionLocal, engine
from app.models import Role, User, VerificationStatus
from app.schemas.auth import check_strong_password
from app.services import audit_service


@dataclass(frozen=True)
class SeedAccount:
    email: str
    password: SecretStr | None
    role: Role
    first_name: str
    last_name: str


def _accounts() -> list[SeedAccount]:
    settings = get_settings()
    accounts = []
    if settings.SEED_ADMIN_EMAIL:
        accounts.append(
            SeedAccount(
                settings.SEED_ADMIN_EMAIL.lower(),
                settings.SEED_ADMIN_PASSWORD,
                Role.ADMINISTRATOR,
                "Tradexa",
                "Administrator",
            )
        )
    if settings.SEED_DEVELOPER_EMAIL:
        accounts.append(
            SeedAccount(
                settings.SEED_DEVELOPER_EMAIL.lower(),
                settings.SEED_DEVELOPER_PASSWORD,
                Role.DEVELOPER,
                "Tradexa",
                "Developer",
            )
        )
    return accounts


async def seed(reset_passwords: bool) -> int:
    problems = 0
    async with SessionLocal() as db:
        for account in _accounts():
            password = account.password.get_secret_value() if account.password else None
            if password:
                try:
                    check_strong_password(password)
                except ValueError as exc:
                    print(f"! {account.email}: weak password ({exc}); skipped.")
                    problems += 1
                    continue

            user = await db.scalar(select(User).where(User.email == account.email))
            if user is None:
                if not password:
                    print(f"! {account.email}: no password set in the environment; skipped.")
                    problems += 1
                    continue
                user = User(
                    email=account.email,
                    password_hash=hash_password(password),
                    first_name=account.first_name,
                    last_name=account.last_name,
                    role=account.role,
                    verification_status=VerificationStatus.VERIFIED,
                    email_verified_at=now_utc(),
                )
                db.add(user)
                await db.flush()
                audit_service.record(
                    db,
                    "seed.account_created",
                    target_user_id=user.id,
                    details={"role": account.role.value},
                )
                print(f"+ created {account.role.value.lower()} {account.email}")
                continue

            user.role = account.role
            user.verification_status = VerificationStatus.VERIFIED
            user.is_active = True
            user.locked_until = None
            user.failed_login_count = 0
            if reset_passwords and password:
                user.password_hash = hash_password(password)
                audit_service.record(db, "seed.password_reset", target_user_id=user.id)
                print(f"~ {account.email}: password reset")
            print(f"= {account.email} already exists ({account.role.value.lower()}, VERIFIED)")
        await db.commit()
    await engine.dispose()
    return 1 if problems else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset-passwords", action="store_true")
    args = parser.parse_args()
    sys.exit(asyncio.run(seed(args.reset_passwords)))


if __name__ == "__main__":
    main()
