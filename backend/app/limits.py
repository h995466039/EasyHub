"""Request-size and rate-limit guards for the public HTTP surface.

These are intentionally in-process. A multi-instance production deployment
should move the counters to Redis (or the gateway) so all workers share state.
"""

from __future__ import annotations

import hashlib
import threading
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from .errors import ApiError, error_response

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LOGIN_PATHS = {"/api/v1/auth/dev-login", "/api/v1/auth/login"}


class BodyLimitMiddleware(BaseHTTPMiddleware):
    """Reject oversized JSON bodies before a route parses them."""

    async def dispatch(self, request: Request, call_next):
        if request.method in WRITE_METHODS:
            settings = request.app.state.settings
            limit = (
                settings.max_upload_bytes + 1024 * 1024
                if request.url.path.endswith("/api/v1/artifacts")
                else settings.max_json_bytes
            )
            length = request.headers.get("content-length")
            if length is not None:
                try:
                    size = int(length)
                except ValueError:
                    return error_response(
                        ApiError(400, "INVALID_CONTENT_LENGTH", "Content-Length 不合法。"),
                        request,
                    )
                if size > limit:
                    return error_response(
                        ApiError(
                            413,
                            "PAYLOAD_TOO_LARGE",
                            f"请求体超过限制（{limit} 字节）。",
                        ),
                        request,
                    )
        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Fixed-window limits keyed by principal (or IP before login).

    Defaults are deliberately generous for 200+ concurrent reads and become
    active only when ``EASYHUB_RATE_LIMIT_ENABLED=true`` (production default).
    """

    def __init__(self, app) -> None:
        super().__init__(app)
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[float, int]] = {}
        self._last_cleanup = time.monotonic()

    async def dispatch(self, request: Request, call_next):
        settings = request.app.state.settings
        if not settings.rate_limit_enabled or not request.url.path.startswith(
            "/api/v1"
        ):
            return await call_next(request)
        if request.url.path in {"/api/v1/auth/logout"}:
            return await call_next(request)

        is_login = request.url.path in LOGIN_PATHS
        is_write = request.method in WRITE_METHODS
        if is_login:
            limit = settings.rate_limit_login_per_minute
            identity = request.client.host if request.client else "unknown"
            bucket = f"login:{identity}"
        else:
            limit = (
                settings.rate_limit_write_per_minute
                if is_write
                else settings.rate_limit_read_per_minute
            )
            token = request.cookies.get(settings.cookie_name)
            if token:
                identity = hashlib.sha256(token.encode("utf-8")).hexdigest()[:24]
            else:
                identity = request.client.host if request.client else "unknown"
            bucket = f"{'write' if is_write else 'read'}:{identity}"

        now = time.monotonic()
        with self._lock:
            if now - self._last_cleanup > 300:
                cutoff = now - 120
                self._windows = {
                    key: value
                    for key, value in self._windows.items()
                    if value[0] > cutoff
                }
                self._last_cleanup = now
            window_start, count = self._windows.get(bucket, (now, 0))
            if now - window_start >= 60:
                window_start, count = now, 0
            if count >= limit:
                retry_after = max(1, int(60 - (now - window_start)) + 1)
                return error_response(
                    ApiError(
                        429,
                        "RATE_LIMITED",
                        "请求过于频繁，请稍后重试。",
                        headers={"Retry-After": str(retry_after)},
                    ),
                    request,
                )
            self._windows[bucket] = (window_start, count + 1)
        return await call_next(request)
