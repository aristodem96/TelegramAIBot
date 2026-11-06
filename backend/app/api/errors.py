"""One error format for the whole API: `{code, message, params}`.

Codes are stable identifiers the panel translates (UA / EN / RU); `message` is an English fallback. Service exceptions
keep their meaning: `AiError` brings its own code, other known exceptions map to a fixed code in `SERVICE_ERRORS`.
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.schemas.common import ErrorResponse
from app.services.ai.generator import AiError
from app.services.errors import ServiceError
from app.services.interaction.service import InteractionError
from app.services.media.storage import MediaError
from app.services.posting.ai_campaign import AiCampaignError
from app.services.posting.exclusions import ExclusionError
from app.services.posting.formatting import FormatError
from app.services.posting.schedule import ScheduleError
from app.services.telegram.accounts import AccountError, PasswordRequired
from app.services.telegram.join_links import LinkError
from app.services.telegram.joiner import JoinTaskError
from app.services.telegram.pool import AccountBusy
from app.services.telegram.profiles import ProfileError
from app.services.telegram.saved_import import ImportError_
from app.services.telegram.sessions import InvalidSessionFile

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str | None = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message or code)
        self.status_code = status_code
        self.code = code
        self.message = message or code.replace("_", " ").capitalize()
        self.params = params or {}
        self.headers = headers


class NotFound(ApiError):
    """Missing and foreign objects look the same, so ids of other users cannot be probed."""

    def __init__(self, what: str = "Object") -> None:
        super().__init__(404, "NOT_FOUND", f"{what} not found")


# Service exception -> (HTTP status, stable code). 409 = state conflict, 422 = the input cannot be used, 400 = other.
SERVICE_ERRORS: dict[type[Exception], tuple[int, str]] = {
    PasswordRequired: (400, "PASSWORD_REQUIRED"),
    AccountError: (400, "ACCOUNT_ERROR"),
    AccountBusy: (409, "ACCOUNT_BUSY"),
    InvalidSessionFile: (422, "INVALID_SESSION_FILE"),
    ExclusionError: (400, "EXCLUSION_ERROR"),
    AiCampaignError: (400, "AI_CAMPAIGN_ERROR"),
    InteractionError: (400, "INTERACTION_ERROR"),
    MediaError: (422, "MEDIA_ERROR"),
    ProfileError: (400, "PROFILE_ERROR"),
    ImportError_: (400, "SAVED_IMPORT_ERROR"),
    JoinTaskError: (400, "JOIN_TASK_ERROR"),
    LinkError: (422, "INVALID_LINK"),
    ScheduleError: (422, "INVALID_SCHEDULE"),
    FormatError: (422, "INVALID_POST_FORMAT"),
}

_HTTP_CODES = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    413: "PAYLOAD_TOO_LARGE",
    422: "VALIDATION_ERROR",
    429: "TOO_MANY_REQUESTS",
}


def _response(status: int, code: str, message: str, params: dict[str, Any] | None = None, headers=None) -> JSONResponse:
    body = ErrorResponse(code=code, message=message, params=params or {})
    return JSONResponse(status_code=status, content=body.model_dump(), headers=headers)


def _error_status(exc: Exception) -> tuple[int, str] | None:
    for cls in type(exc).__mro__:
        if cls in SERVICE_ERRORS:
            return SERVICE_ERRORS[cls]
    return None


async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
    return _response(exc.status_code, exc.code, exc.message, exc.params, exc.headers)


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Only location, kind and message: pydantic's `input` would echo submitted values (passwords included).
    fields = [{"loc": list(e["loc"]), "code": e["type"], "message": e["msg"]} for e in exc.errors()]
    return _response(422, "VALIDATION_ERROR", "Request validation failed", {"fields": fields})


async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
    return _response(exc.status_code, code, str(exc.detail), headers=getattr(exc, "headers", None))


async def _ai_error(_: Request, exc: AiError) -> JSONResponse:
    return _response(400, exc.code, str(exc))


_KIND_STATUS = {
    "invalid": 422,
    "conflict": 409,
    "not_found": 404,
    "unauthorized": 401,
    "forbidden": 403,
    "rate_limited": 429,
}


async def _coded_service_error(_: Request, exc: ServiceError) -> JSONResponse:
    return _response(_KIND_STATUS[exc.kind], exc.code, str(exc), exc.params)


async def _service_error(_: Request, exc: Exception) -> JSONResponse:
    status, code = _error_status(exc) or (400, "BAD_REQUEST")
    return _response(status, code, str(exc))


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.error("Unhandled API error", exc_info=exc)
    return _response(500, "INTERNAL_ERROR", "Internal server error")


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_error)  # type: ignore[arg-type]
    app.add_exception_handler(AiError, _ai_error)  # type: ignore[arg-type]
    app.add_exception_handler(ServiceError, _coded_service_error)  # type: ignore[arg-type]
    for cls in SERVICE_ERRORS:
        app.add_exception_handler(cls, _service_error)
    app.add_exception_handler(Exception, _unhandled)
