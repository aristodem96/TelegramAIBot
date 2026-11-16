"""The public address of a tracked link: `/r/<code>` records the visit and sends the visitor on (ADR-046)."""

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from app.api.deps import Db
from app.core.config import get_settings
from app.services import links

router = APIRouter(prefix="/r", tags=["track"], include_in_schema=False)


@router.api_route("/{code}", methods=["GET", "HEAD"])
async def follow(code: str, request: Request, db: Db) -> Response:
    """Always lands the visitor somewhere: a dead or unknown code goes to the home page without a trace."""
    link = await links.by_code(db, code[:16])
    if link is None or not link.is_active:
        return RedirectResponse("/", status_code=302)
    response = RedirectResponse(links.with_ref(link.target, link.code), status_code=302)
    if request.method == "HEAD":  # a probe, not a visitor
        return response
    visit = await links.record_visit(
        db,
        link,
        ip=request.client.host if request.client else None,
        agent=request.headers.get("user-agent"),
        accept_language=request.headers.get("accept-language"),
        referer=request.headers.get("referer"),
        host=request.headers.get("host"),
        country=request.headers.get("cf-ipcountry") or request.headers.get("x-country"),
    )
    await db.commit()
    if visit is not None and not visit.is_bot:  # a link preview must not become the owner of a later registration
        response.set_cookie(
            links.COOKIE, link.code, max_age=links.COOKIE_DAYS * 86400, path="/", httponly=True,
            secure=get_settings().app_env == "prod", samesite="lax",
        )  # fmt: skip
    return response
