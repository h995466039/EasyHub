"""SQL aggregations for dashboards and statistics.

Loading every UsageFact into Python does not survive a 400-person department
under 200 concurrent dashboard requests. These helpers push counts, distinct
users, daily trends, per-tool runs and employee counts into the database.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import case, func, literal_column, or_, select, text
from sqlalchemy.orm import Session as OrmSession

from ..models import Membership, UsageFact
from ..timeutil import UTC, zone

_HUMAN = "USE_SUCCEEDED"
_DOWNLOAD = "DOWNLOAD_COMPLETED"


def _empty() -> dict[str, int]:
    return {
        "effective_runs": 0,
        "active_users": 0,
        "adopted_tools": 0,
        "cross_dept_runs": 0,
        "total_runs": 0,
        "downloads": 0,
        "downloaders": 0,
    }


def _apply_scope(q, scope_ids: set[str] | None, direction: str | None):
    if scope_ids is None:
        return q
    if not scope_ids:
        return q.where(literal_column("1 = 0"))
    if direction == "provider":
        return q.where(UsageFact.provider_dept_id.in_(scope_ids))
    if direction == "consumer":
        return q.where(UsageFact.consumer_dept_id.in_(scope_ids))
    return q.where(
        or_(
            UsageFact.provider_dept_id.in_(scope_ids),
            UsageFact.consumer_dept_id.in_(scope_ids),
        )
    )


def _base(
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    scope_ids: set[str] | None,
    direction: str | None,
    person_id: str | None,
    tool_ids: set[str] | None,
):
    q = select().where(
        UsageFact.org_id == org_id,
        UsageFact.occurred_at >= start,
        UsageFact.occurred_at < end,
    )
    q = _apply_scope(q, scope_ids, direction)
    if person_id:
        q = q.where(UsageFact.person_id == person_id)
    if tool_ids is not None:
        q = q.where(UsageFact.tool_id.in_(tool_ids))
    return q


def core_counts(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    scope_ids: set[str] | None = None,
    direction: str | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
) -> dict[str, int]:
    if tool_ids is not None and not tool_ids:
        return _empty()
    uses = _base(
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
    )
    if version_id:
        uses = uses.where(UsageFact.version_id == version_id)
    uses = uses.where(UsageFact.type == _HUMAN, UsageFact.status == "accepted")
    use_row = db.execute(
        uses.with_only_columns(
            func.count(UsageFact.id),
            func.count(func.distinct(UsageFact.person_id)),
            func.count(func.distinct(UsageFact.tool_id)),
            func.coalesce(
                func.sum(
                    case(
                        (
                            UsageFact.consumer_dept_id != UsageFact.provider_dept_id,
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
    ).one()
    downloads = _base(
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
    )
    if version_id:
        downloads = downloads.where(UsageFact.version_id == version_id)
    downloads = downloads.where(UsageFact.type == _DOWNLOAD)
    download_row = db.execute(
        downloads.with_only_columns(
            func.count(UsageFact.id),
            func.count(func.distinct(UsageFact.person_id)),
        )
    ).one()
    return {
        "effective_runs": int(use_row[0] or 0),
        "active_users": int(use_row[1] or 0),
        "adopted_tools": int(use_row[2] or 0),
        "cross_dept_runs": int(use_row[3] or 0),
        "total_runs": int(use_row[0] or 0),
        "downloads": int(download_row[0] or 0),
        "downloaders": int(download_row[1] or 0),
    }


def tool_runs(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    scope_ids: set[str] | None = None,
    direction: str | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    if tool_ids is not None and not tool_ids:
        return {}
    q = _base(
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
    )
    if version_id:
        q = q.where(UsageFact.version_id == version_id)
    q = q.where(UsageFact.type == _HUMAN, UsageFact.status == "accepted")
    rows = db.execute(
        q.with_only_columns(
            UsageFact.tool_id,
            func.count(UsageFact.id),
            func.max(UsageFact.occurred_at),
        ).group_by(UsageFact.tool_id)
    ).all()
    return {
        tool_id: {"effective_runs": int(count or 0), "last_used_at": last}
        for tool_id, count, last in rows
    }


def tool_active_users(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    tool_ids: set[str],
    scope_ids: set[str] | None = None,
    direction: str | None = None,
    version_id: str | None = None,
) -> dict[str, int]:
    if not tool_ids:
        return {}
    q = _base(
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=None,
        tool_ids=tool_ids,
    )
    if version_id:
        q = q.where(UsageFact.version_id == version_id)
    q = q.where(UsageFact.type == _HUMAN, UsageFact.status == "accepted")
    rows = db.execute(
        q.with_only_columns(
            UsageFact.tool_id,
            func.count(func.distinct(UsageFact.person_id)),
        ).group_by(UsageFact.tool_id)
    ).all()
    return {tool_id: int(count or 0) for tool_id, count in rows}


def tool_downloads(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    tool_ids: set[str],
    version_id: str | None = None,
) -> dict[str, int]:
    if not tool_ids:
        return {}
    q = _base(
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=None,
        direction=None,
        person_id=None,
        tool_ids=tool_ids,
    )
    if version_id:
        q = q.where(UsageFact.version_id == version_id)
    q = q.where(UsageFact.type == _DOWNLOAD)
    rows = db.execute(
        q.with_only_columns(UsageFact.tool_id, func.count(UsageFact.id)).group_by(
            UsageFact.tool_id
        )
    ).all()
    return {tool_id: int(count or 0) for tool_id, count in rows}


def local_date_expr(db: OrmSession, tz: str):
    now_local = datetime.now(zone(tz))
    offset = now_local.utcoffset()
    hours = offset.total_seconds() / 3600 if offset is not None else 0
    dialect = db.get_bind().dialect.name if db.get_bind() is not None else "sqlite"
    if dialect == "postgresql":
        return func.date(
            UsageFact.occurred_at
            + literal_column(f"interval '{hours} hours'")
        )
    if dialect == "mysql":
        return func.date(
            func.date_add(
                UsageFact.occurred_at,
                text(f"INTERVAL {hours:g} HOUR"),
            )
        )
    return func.date(UsageFact.occurred_at, f"+{hours} hours")


def trend_counts(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    tz: str,
    scope_ids: set[str] | None = None,
    direction: str | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
) -> dict[date, int]:
    if tool_ids is not None and not tool_ids:
        return {}
    q = _base(
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
    )
    if version_id:
        q = q.where(UsageFact.version_id == version_id)
    q = q.where(UsageFact.type == _HUMAN, UsageFact.status == "accepted")
    day = local_date_expr(db, tz).label("day")
    rows = db.execute(
        q.with_only_columns(day, func.count(UsageFact.id)).group_by(day)
    ).all()
    result: dict[date, int] = {}
    for value, count in rows:
        if isinstance(value, datetime):
            key = value.date()
        elif isinstance(value, date):
            key = value
        else:
            key = date.fromisoformat(str(value))
        result[key] = int(count or 0)
    return result


def employee_count(
    db: OrmSession,
    *,
    org_id: str,
    scope_ids: set[str],
    start: datetime,
    end: datetime,
) -> int:
    if not scope_ids:
        return 0
    return int(
        db.scalar(
            select(func.count(func.distinct(Membership.person_id))).where(
                Membership.org_id == org_id,
                Membership.is_primary.is_(True),
                Membership.department_id.in_(scope_ids),
                Membership.valid_from < end,
                or_(Membership.valid_to.is_(None), Membership.valid_to > start),
            )
        )
        or 0
    )


def members_in_scope(
    db: OrmSession,
    *,
    org_id: str,
    scope_ids: set[str],
    at: datetime | None = None,
) -> int:
    if not scope_ids:
        return 0
    moment = at or datetime.now(UTC).replace(tzinfo=None)
    return int(
        db.scalar(
            select(func.count(func.distinct(Membership.person_id))).where(
                Membership.org_id == org_id,
                Membership.is_primary.is_(True),
                Membership.department_id.in_(scope_ids),
                Membership.valid_from <= moment,
                or_(Membership.valid_to.is_(None), Membership.valid_to > moment),
            )
        )
        or 0
    )


def score_total(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime | None = None,
    end: datetime | None = None,
    department_ids: set[str] | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
) -> int:
    from ..models import ScoreEntry

    q = select(func.coalesce(func.sum(ScoreEntry.delta), 0)).where(
        ScoreEntry.org_id == org_id
    )
    if start is not None:
        q = q.where(ScoreEntry.occurred_at >= start)
    if end is not None:
        q = q.where(ScoreEntry.occurred_at < end)
    if department_ids is not None:
        if not department_ids:
            return 0
        q = q.where(ScoreEntry.department_id.in_(department_ids))
    if person_id:
        q = q.where(ScoreEntry.person_id == person_id)
    if tool_ids is not None:
        if not tool_ids:
            return 0
        q = q.where(ScoreEntry.tool_id.in_(tool_ids))
    return int(db.scalar(q) or 0)
