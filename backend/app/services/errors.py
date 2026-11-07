"""Base of service errors that carry a stable `code` (the panel translates it) and optional `params`.

`kind` tells the API which HTTP status fits: `invalid` (the input cannot be used, 422), `conflict` (the object is in the
wrong state, 409), `not_found` (404), `unauthorized` (401), `forbidden` (403), `rate_limited` (429),
`payment_required` (402, the plan does not allow it).
Services stay free of HTTP: they only classify.
"""

from typing import Any, Literal

ErrorKind = Literal["invalid", "conflict", "not_found", "unauthorized", "forbidden", "rate_limited", "payment_required"]


class ServiceError(Exception):
    code = "SERVICE_ERROR"
    kind: ErrorKind = "invalid"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        kind: ErrorKind | None = None,
        params: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        if kind is not None:
            self.kind = kind
        self.params = params or {}
