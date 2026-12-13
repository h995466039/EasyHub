"""ETag and precondition helpers."""

from __future__ import annotations

from fastapi import Request

from ..errors import precondition_required, revision_mismatch


def etag(revision: int) -> str:
    return f'"{revision}"'


def _split(header: str | None) -> list[str]:
    if not header:
        return []
    return [part.strip() for part in header.split(",") if part.strip()]


def if_match_revision(request: Request) -> int | None:
    values = _split(request.headers.get("If-Match"))
    if not values:
        return None
    for value in values:
        if value == "*":
            return -1
        cleaned = value.removeprefix("W/").strip('"')
        try:
            return int(cleaned)
        except ValueError:
            continue
    return -2


def require_if_match(request: Request, revision: int) -> None:
    parsed = if_match_revision(request)
    if parsed is None:
        raise precondition_required()
    if parsed == -1:
        return
    if parsed != revision:
        raise revision_mismatch()


def if_none_match_star(request: Request) -> bool:
    return "*" in _split(request.headers.get("If-None-Match"))
