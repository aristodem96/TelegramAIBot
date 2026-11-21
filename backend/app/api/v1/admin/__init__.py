"""The service owner's area (docs/modules/admin.md, ADR-027): every route needs the role `admin` or `owner`; routes
reserved for the owner say so with the `Owner` dependency. Every action is written to the audit log."""

from fastapi import APIRouter, Depends

from app.api.deps import require_roles
from app.api.v1.admin import (
    accounts,
    audit,
    catalog,
    content,
    health,
    links,
    owner_tasks,
    server,
    settings,
    stats,
    stopwords,
    support,
    users,
)
from app.models.enums import UserRole

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_roles(UserRole.ADMIN, UserRole.OWNER))],
)
router.include_router(audit.router)
router.include_router(users.router)
router.include_router(settings.router)
router.include_router(stopwords.router)
router.include_router(accounts.router)
router.include_router(content.router)
router.include_router(stats.router)
router.include_router(owner_tasks.router)
router.include_router(catalog.router)
router.include_router(links.router)
router.include_router(server.router)
router.include_router(support.router)
router.include_router(health.router)
