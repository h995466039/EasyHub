"""Offset cursors bound to the filter context. Opaque to the client."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from ..errors import ApiError


def fingerprint(**params: Any) -> str:
    normalized = json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def encode_cursor(offset: int, fp: str) -> str:
    payload = json.dumps({"o": offset, "h": fp}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str | None, fp: str) -> int:
    if not cursor:
        return 0
    try:
        padding = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + padding)
        payload = json.loads(raw)
        if payload.get("h") != fp:
            raise ValueError("cursor context mismatch")
        offset = payload.get("o", 0)
        if not isinstance(offset, int) or offset < 0:
            raise ValueError("bad offset")
        return offset
    except Exception as exc:  # noqa: BLE001 - converted to a contract error
        raise ApiError(
            422,
            "INVALID_CURSOR",
            "游标与当前筛选条件不匹配，请从第一页重新请求。",
        ) from exc


def normalize_limit(limit: int | None, default: int = 20, maximum: int = 100) -> int:
    if limit is None:
        return default
    if limit < 1:
        raise ApiError(422, "INVALID_LIMIT", "limit 必须为正整数。")
    return min(limit, maximum)


def paginate(items: list, cursor: str | None, fp: str, limit: int | None) -> tuple[list, str | None]:
    size = normalize_limit(limit)
    offset = decode_cursor(cursor, fp)
    window = items[offset : offset + size]
    next_cursor = None
    if offset + size < len(items):
        next_cursor = encode_cursor(offset + size, fp)
    return window, next_cursor


def page_response(items: list, next_cursor: str | None, total: int | None = None, **extra: Any) -> dict:
    payload: dict[str, Any] = {"items": items, "next_cursor": next_cursor}
    if total is not None:
        payload["total"] = total
    payload.update(extra)
    return payload
