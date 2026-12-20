"""Public business profiles (company facts from the approved registration). Personal details
(names, emails, phone numbers, licence numbers) are never part of a public profile."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import VERIFIED_BUSINESS_STATUSES
from app.models import AccountStatus, BusinessApplication, User
from app.schemas.exporter import BusinessCardOut


def is_verified(user: User | None) -> bool:
    return (
        user is not None
        and user.verification_status in VERIFIED_BUSINESS_STATUSES
        and user.account_status is AccountStatus.ACTIVE
    )


def card(user: User, application: BusinessApplication | None) -> BusinessCardOut:
    verified = is_verified(user)
    company = (application.company_name if application else None) or user.company_name
    return BusinessCardOut(
        id=user.id,
        company=(company or "Tradexa business")[:200],
        country=application.country if application else None,
        city=application.city if application else None,
        business_type=application.business_type if application else None,
        website=application.website if application else None,
        verified=verified,
        verification_label="Verified business" if verified else "Not verified",
        member_since=application.reviewed_at if application else None,
    )


async def cards(db: AsyncSession, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, BusinessCardOut]:
    if not user_ids:
        return {}
    rows = await db.execute(
        select(User, BusinessApplication)
        .outerjoin(BusinessApplication, BusinessApplication.user_id == User.id)
        .where(User.id.in_(user_ids))
    )
    return {u.id: card(u, a) for u, a in rows}


async def country_of(db: AsyncSession, user_id: uuid.UUID) -> str | None:
    return await db.scalar(
        select(BusinessApplication.country).where(BusinessApplication.user_id == user_id)
    )
