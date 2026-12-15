from fastapi import APIRouter

from app.api.v1 import (
    activity,
    ai,
    auth,
    clearance,
    company,
    dashboard,
    documents,
    me,
    messaging,
    notifications,
    orders,
    partners,
    reviews,
    shipments,
    verification,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(me.router)
api_router.include_router(company.router)
api_router.include_router(shipments.router)
api_router.include_router(activity.router)
api_router.include_router(documents.router)
api_router.include_router(ai.router)
api_router.include_router(verification.router)
api_router.include_router(dashboard.router)
api_router.include_router(reviews.router)
api_router.include_router(orders.router)
api_router.include_router(clearance.router)
api_router.include_router(notifications.router)
api_router.include_router(messaging.router)
api_router.include_router(partners.router)


@api_router.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok"}
