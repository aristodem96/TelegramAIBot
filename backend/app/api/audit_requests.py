"""Every change a user makes in the panel goes to the audit log (docs/modules/admin.md, section 5).

A router dependency: after a successful change request (POST / PUT / PATCH / DELETE) of a logged-in user it writes
`<section>.<operation>` (e.g. `campaigns.start_campaign`) with the object id from the path and the IP. Bodies are never
written (post texts, passwords). Requests that already wrote their own entry (admin area, payments, account connects…)
and read-like requests (checks, previews, token refresh) are skipped. It shares the request's DB session."""

from collections.abc import AsyncIterator

from fastapi import Request
from fastapi.routing import APIRoute

from app.api.deps import Db, client_ip
from app.core.security import TokenError, decode_access_token
from app.services.events import AuditMark, audit, track_audit

CHANGE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
API_PREFIX = "/api/v1"
ADMIN_PREFIX = f"{API_PREFIX}/admin"
# Not changes: checks, previews, reads started by POST, the session itself (logins are written by the auth API).
SKIP = {
    "refresh",
    "login",
    "register",
    "telegram_login_endpoint",
    "check_schedule",
    "validate_draft",
    "check_post",
    "start_preview",
    "start_saved_list",
    "start_sessions",
}


def _user_id(request: Request) -> int | None:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    try:
        return decode_access_token(header[7:].strip()).user_id
    except TokenError:
        return None


def _target(params: dict[str, str]) -> int | None:
    for value in params.values():
        if str(value).isdigit():
            return int(value)
    return None


async def audit_request(request: Request, db: Db) -> AsyncIterator[None]:
    mark = AuditMark()
    with track_audit(mark):
        yield  # an error in the handler skips the entry: nothing was changed
    route = request.scope.get("route")
    if (
        mark.written
        or request.method not in CHANGE_METHODS
        or not isinstance(route, APIRoute)
        or route.name in SKIP
        or request.url.path.startswith(ADMIN_PREFIX)  # the admin area writes its own `admin.*` entries
    ):
        return
    user_id = _user_id(request)
    if user_id is None:
        return
    section = str(route.tags[0]) if route.tags else "api"
    params = dict(request.path_params)
    audit(db, user_id, f"{section}.{route.name}", section, _target(params), ip=client_ip(request),
          method=request.method, path=API_PREFIX + route.path, **({"params": params} if params else {}))  # fmt: skip
    await db.commit()
