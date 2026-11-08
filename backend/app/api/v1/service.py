from fastapi import APIRouter

from app.api.deps import CurrentUser, Db
from app.api.v1.admin.settings import load_settings
from app.schemas.admin import ServiceStatusOut

router = APIRouter(prefix="/service", tags=["service"])


@router.get("/status")
async def service_status(user: CurrentUser, db: Db) -> ServiceStatusOut:
    """The announcement and the maintenance notice for the top of the panel (only what is switched on)."""
    settings = await load_settings(db)
    return ServiceStatusOut(
        announcement=settings.announcement if settings.announcement.enabled else None,
        maintenance=settings.maintenance if settings.maintenance.enabled else None,
    )
