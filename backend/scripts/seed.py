"""Create the Administrator and Developer accounts from environment settings.

Idempotent: existing accounts keep their password unless --reset-passwords is given,
but their role, status and active flag are put back to the seeded values.

    uv run python -m scripts.seed [--reset-passwords] [--demo]

--demo (ENV=development only) also creates three verified demo businesses for trying the
importer <-> C&F agent <-> exporter flow, all with the password in DEMO_PASSWORD:
importer.demo@example.com, agent.demo@example.com, exporter.demo@example.com.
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
from app.models import AccountStatus, Role, User, VerificationStatus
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


async def seed(reset_passwords: bool, *, dispose: bool = True) -> int:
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
            user.account_status = AccountStatus.ACTIVE
            user.locked_until = None
            user.failed_login_count = 0
            if reset_passwords and password:
                user.password_hash = hash_password(password)
                audit_service.record(db, "seed.password_reset", target_user_id=user.id)
                print(f"~ {account.email}: password reset")
            print(f"= {account.email} already exists ({account.role.value.lower()}, VERIFIED)")
        await db.commit()
    if dispose:
        await engine.dispose()
    return 1 if problems else 0


DEMO_PASSWORD = "Demo!Pass1"  # noqa: S105 - development data only; --demo refuses elsewhere
DEMO_BUSINESSES = [
    ("importer.demo@example.com", Role.IMPORTER, "Demo Importer", "Padma Imports Ltd", None),
    (
        "agent.demo@example.com",
        Role.CNF_AGENT,
        "Demo Agent",
        "Karnaphuli C&F Services",
        "Chattogram Custom House",
    ),
    ("exporter.demo@example.com", Role.EXPORTER, "Demo Exporter", "Guangzhou Textiles Co", None),
]


async def seed_demo() -> int:
    """Verified demo businesses with approved applications. Idempotent."""
    from datetime import timedelta

    from app.models import ApplicationStatus, BusinessApplication

    if not get_settings().is_development:
        print("! --demo only runs with ENV=development; nothing created.")
        return 1
    today = now_utc().date()
    async with SessionLocal() as db:
        for index, (email, role, name, company, station) in enumerate(DEMO_BUSINESSES, start=1):
            user = await db.scalar(select(User).where(User.email == email))
            if user is not None:
                print(f"= {email} already exists")
                continue
            first, last = name.split(" ", 1)
            user = User(
                email=email,
                password_hash=hash_password(DEMO_PASSWORD),
                first_name=first,
                last_name=last,
                company_name=company,
                role=role,
                verification_status=VerificationStatus.VERIFIED,
                email_verified_at=now_utc(),
            )
            db.add(user)
            await db.flush()
            db.add(
                BusinessApplication(
                    user_id=user.id,
                    account_type=role,
                    status=ApplicationStatus.APPROVED,
                    reference=f"TRX-DEMO-{index:06d}",
                    contact_name=name,
                    contact_email=email,
                    company_name=company,
                    district="Chattogram" if station else "Dhaka",
                    city="Chattogram" if station else "Dhaka",
                    country="Bangladesh",
                    licence_number=f"DEMO-{index:04d}",
                    licence_expiry_date=today + timedelta(days=365),
                    customs_station=station,
                    submitted_at=now_utc(),
                    reviewed_at=now_utc(),
                )
            )
            audit_service.record(
                db,
                "seed.demo_account_created",
                target_user_id=user.id,
                details={"role": role.value},
            )
            print(f"+ created demo {role.value.lower()} {email}")
        await db.commit()
    print(f"Demo password: {DEMO_PASSWORD}")
    return 0


async def _run(reset_passwords: bool, demo: bool) -> int:
    code = await seed(reset_passwords, dispose=not demo)
    if demo:
        code = max(code, await seed_demo())
        await engine.dispose()
    return code


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset-passwords", action="store_true")
    parser.add_argument("--demo", action="store_true", help="development only: demo businesses")
    args = parser.parse_args()
    sys.exit(asyncio.run(_run(args.reset_passwords, args.demo)))


if __name__ == "__main__":
    main()
