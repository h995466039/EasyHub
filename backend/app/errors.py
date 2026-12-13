"""Uniform API error envelope: code, message, request_id and optional fields."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        fields: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or []
        self.headers = headers or {}
        self.details = details or {}


def request_id_of(request: Request | None) -> str:
    if request is None:
        return "req_unknown"
    return getattr(request.state, "request_id", None) or "req_unknown"


def error_payload(exc: ApiError, request: Request | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": exc.code,
        "message": exc.message,
        "request_id": request_id_of(request),
    }
    if exc.fields:
        payload["fields"] = exc.fields
    if exc.details:
        payload["details"] = exc.details
    return payload


def error_response(exc: ApiError, request: Request | None = None) -> JSONResponse:
    headers = dict(exc.headers)
    if request is not None:
        headers.setdefault("X-Request-Id", request_id_of(request))
    return JSONResponse(
        status_code=exc.status,
        content=error_payload(exc, request),
        headers=headers,
    )


# --- common constructors -------------------------------------------------


def unauthenticated(message: str = "登录已失效，请重新登录。") -> ApiError:
    return ApiError(401, "UNAUTHENTICATED", message)


def forbidden(message: str = "当前任职无权执行该操作。", code: str = "FORBIDDEN") -> ApiError:
    return ApiError(403, code, message)


def not_found(message: str = "此资源不存在或不在你的访问范围内。") -> ApiError:
    return ApiError(404, "NOT_FOUND", message)


def invalid(message: str, fields: list[dict[str, str]] | None = None) -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", message, fields)


def conflict(
    code: str,
    message: str,
    fields: list[dict[str, str]] | None = None,
    details: dict | None = None,
) -> ApiError:
    return ApiError(409, code, message, fields, details=details)


def precondition_required() -> ApiError:
    return ApiError(428, "PRECONDITION_REQUIRED", "请先加载最新版本，并携带 If-Match 再提交。")


def revision_mismatch() -> ApiError:
    return ApiError(412, "REVISION_MISMATCH", "该记录已更新，请重新加载后确认。")


def too_large(message: str = "文件超过服务端允许的大小。") -> ApiError:
    return ApiError(413, "PAYLOAD_TOO_LARGE", message)


def unsupported_media(message: str = "文件类型不在允许范围内。") -> ApiError:
    return ApiError(415, "UNSUPPORTED_MEDIA_TYPE", message)
