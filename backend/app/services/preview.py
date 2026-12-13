"""Short-lived preview tokens bound to actor, object and revision."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..errors import ApiError, revision_mismatch
from ..ids import new_id
from ..models import Person, Preview
from ..timeutil import now_utc


def create(
    db: OrmSession,
    settings: Settings,
    *,
    kind: str,
    actor: Person,
    object_type: str,
    object_id: str,
    revision: int,
    payload: dict,
) -> Preview:
    row = Preview(
        id=new_id("pv"),
        org_id=actor.org_id,
        kind=kind,
        actor_id=actor.id,
        object_type=object_type,
        object_id=object_id,
        revision=revision,
        payload=payload,
        expires_at=now_utc() + timedelta(seconds=settings.preview_ttl_seconds),
    )
    db.add(row)
    db.flush()
    return row


def consume(
    db: OrmSession,
    *,
    preview_id: str,
    kind: str,
    actor: Person,
    object_id: str,
    revision: int | None = None,
) -> Preview:
    row = db.get(Preview, preview_id)
    if row is None or row.kind != kind or row.actor_id != actor.id or row.org_id != actor.org_id:
        raise ApiError(409, "PREVIEW_INVALID", "预览凭据无效，请重新预览。")
    if row.object_id != object_id:
        raise ApiError(409, "PREVIEW_INVALID", "预览凭据与当前对象不匹配，请重新预览。")
    if row.consumed_at is not None:
        raise ApiError(409, "PREVIEW_CONSUMED", "该预览已使用，请重新预览后再提交。")
    if row.expires_at <= now_utc():
        raise ApiError(410, "PREVIEW_EXPIRED", "预览已过期，请重新预览。")
    if revision is not None and row.revision != revision:
        raise revision_mismatch()
    row.consumed_at = now_utc()
    return row
