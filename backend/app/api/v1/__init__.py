from fastapi import APIRouter, Depends

from app.api.audit_requests import audit_request
from app.api.v1 import (
    account_access,
    accounts,
    admin,
    ai,
    ai_chat,
    analytics,
    auth,
    auto_replies,
    billing,
    campaigns,
    catalog,
    chats,
    discovery,
    interaction,
    jobs,
    joining,
    me,
    media,
    posts,
    premium,
    problems,
    profiles,
    publications,
    saved,
    service,
    support,
    tasks,
    track,
)
from app.schemas.common import ErrorResponse

# Documented on every endpoint, so the generated TS client knows the error body.
_ERRORS = {
    401: {"model": ErrorResponse, "description": "UNAUTHORIZED / TOKEN_INVALID / TOKEN_EXPIRED"},
    403: {"model": ErrorResponse, "description": "USER_BLOCKED / FORBIDDEN"},
    404: {"model": ErrorResponse, "description": "NOT_FOUND (also for another user's object)"},
    422: {"model": ErrorResponse, "description": "VALIDATION_ERROR (params.fields) or a service error code"},
}

router = APIRouter(prefix="/api/v1", responses=_ERRORS, dependencies=[Depends(audit_request)])
router.include_router(auth.router)
router.include_router(admin.router)
router.include_router(me.router)
router.include_router(accounts.router)
router.include_router(account_access.router)
router.include_router(ai_chat.router)
router.include_router(ai.router)
router.include_router(analytics.router)
router.include_router(auto_replies.router)
router.include_router(billing.router)
router.include_router(campaigns.router)
router.include_router(catalog.router)
router.include_router(discovery.router)
router.include_router(premium.router)
router.include_router(track.router)
router.include_router(support.router)
router.include_router(jobs.router)
router.include_router(chats.router)
router.include_router(interaction.router)
router.include_router(joining.router)
router.include_router(media.router)
router.include_router(posts.router)
router.include_router(problems.router)
router.include_router(tasks.router)
router.include_router(profiles.router)
router.include_router(publications.router)
router.include_router(saved.router)
router.include_router(service.router)
