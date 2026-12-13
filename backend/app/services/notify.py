"""In-app notifications. Delivery failures never roll back a business action."""

from __future__ import annotations

from sqlalchemy.orm import Session as OrmSession

from ..ids import new_id
from ..models import Notification
from ..timeutil import now_utc


def notify(
    db: OrmSession,
    *,
    person_id: str,
    org_id: str,
    type: str,
    text: str,
    target_type: str = "tool",
    target_id: str,
) -> Notification:
    row = Notification(
        id=new_id("n"),
        org_id=org_id,
        person_id=person_id,
        type=type,
        text=text,
        target_type=target_type,
        target_id=target_id,
    )
    db.add(row)
    return row


def unread_count(db: OrmSession, person_id: str, org_id: str) -> int:
    from sqlalchemy import func, select

    return int(
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.person_id == person_id,
                Notification.org_id == org_id,
                Notification.read_at.is_(None),
            )
        )
        or 0
    )


def mark_read(db: OrmSession, person_id: str, notification_id: str) -> Notification | None:
    from ..errors import not_found

    row = db.get(Notification, notification_id)
    if row is None or row.person_id != person_id:
        raise not_found("消息不存在或不可见。")
    if row.read_at is None:
        row.read_at = now_utc()
    return row
