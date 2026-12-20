"""Metric computation shared by dashboards, statistics and rankings.

All numbers derive from append-only facts and memberships. Ratios return
``None`` when the denominator is zero; callers must distinguish that from a
real zero. Facts are filtered by their event-time department snapshots.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as OrmSession

from ..models import Membership, Review, ScoreEntry, Tool, UsageFact
from ..timeutil import iter_days, local

HUMAN = "USE_SUCCEEDED"
DOWNLOAD = "DOWNLOAD_COMPLETED"
LINK = "LINK_OPEN"


def facts_between(db: OrmSession, org_id: str, start: datetime, end: datetime) -> list[UsageFact]:
    return list(
        db.scalars(
            select(UsageFact)
            .where(
                UsageFact.org_id == org_id,
                UsageFact.occurred_at >= start,
                UsageFact.occurred_at < end,
            )
            .order_by(UsageFact.occurred_at)
        ).all()
    )


def _scope(facts: Iterable[UsageFact], scope_ids: set[str] | None, direction: str | None):
    if scope_ids is None:
        return list(facts)
    if direction == "provider":
        return [row for row in facts if row.provider_dept_id in scope_ids]
    if direction == "consumer":
        return [row for row in facts if row.consumer_dept_id in scope_ids]
    return [
        row
        for row in facts
        if row.provider_dept_id in scope_ids or row.consumer_dept_id in scope_ids
    ]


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
    facts: list[UsageFact] | None = None,
) -> dict:
    rows = facts if facts is not None else facts_between(db, org_id, start, end)
    uses = [row for row in rows if row.type == HUMAN and row.status == "accepted"]
    downloads = [row for row in rows if row.type == DOWNLOAD]
    if person_id:
        uses = [row for row in uses if row.person_id == person_id]
        downloads = [row for row in downloads if row.person_id == person_id]
    if tool_ids is not None:
        uses = [row for row in uses if row.tool_id in tool_ids]
        downloads = [row for row in downloads if row.tool_id in tool_ids]
    uses = _scope(uses, scope_ids, direction)
    downloads = _scope(downloads, scope_ids, direction)
    cross = [
        row
        for row in uses
        if row.provider_dept_id and row.consumer_dept_id and row.provider_dept_id != row.consumer_dept_id
    ]
    return {
        "effective_runs": len(uses),
        "active_users": len({row.person_id for row in uses if row.person_id}),
        "adopted_tools": len({row.tool_id for row in uses}),
        "downloads": len(downloads),
        "downloaders": len({row.person_id for row in downloads if row.person_id}),
        "cross_dept_runs": len(cross),
        "total_runs": len(uses),
        "uses": uses,
        "download_facts": downloads,
    }


def employee_count(
    db: OrmSession,
    org_id: str,
    scope_ids: set[str],
    start: datetime,
    end: datetime,
) -> int:
    if not scope_ids:
        return 0
    rows = db.scalars(
        select(Membership).where(
            Membership.org_id == org_id,
            Membership.is_primary.is_(True),
            Membership.department_id.in_(scope_ids),
            Membership.valid_from < end,
            or_(Membership.valid_to.is_(None), Membership.valid_to > start),
        )
    ).all()
    return len({row.person_id for row in rows})


def members_in_scope(
    db: OrmSession, org_id: str, scope_ids: set[str], at: datetime | None = None
) -> set[str]:
    moment = at
    stmt = select(Membership).where(
        Membership.org_id == org_id,
        Membership.is_primary.is_(True),
        Membership.department_id.in_(scope_ids),
    )
    if moment is not None:
        stmt = stmt.where(
            Membership.valid_from <= moment,
            or_(Membership.valid_to.is_(None), Membership.valid_to > moment),
        )
    else:
        from ..timeutil import now_utc

        moment = now_utc()
        stmt = stmt.where(
            Membership.valid_from <= moment,
            or_(Membership.valid_to.is_(None), Membership.valid_to > moment),
        )
    return {row.person_id for row in db.scalars(stmt).all()}


def review_aggregate(db: OrmSession, tool_ids: set[str]) -> tuple[int, int]:
    if not tool_ids:
        return 0, 0
    rows = db.execute(
        select(func.count(Review.id), func.sum(Review.score)).where(
            Review.tool_id.in_(tool_ids), Review.state == "ACTIVE"
        )
    ).one()
    return int(rows[0] or 0), int(rows[1] or 0)


def review_avg(count: int, total: int) -> float | None:
    return round(total / count, 2) if count else None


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
    stmt = select(func.coalesce(func.sum(ScoreEntry.delta), 0)).where(
        ScoreEntry.org_id == org_id
    )
    if start is not None:
        stmt = stmt.where(ScoreEntry.occurred_at >= start)
    if end is not None:
        stmt = stmt.where(ScoreEntry.occurred_at < end)
    if department_ids is not None:
        stmt = stmt.where(ScoreEntry.department_id.in_(department_ids))
    if person_id:
        stmt = stmt.where(ScoreEntry.person_id == person_id)
    if tool_ids is not None:
        stmt = stmt.where(ScoreEntry.tool_id.in_(tool_ids))
    return int(db.scalar(stmt) or 0)


def daily_values(
    start: datetime,
    end: datetime,
    tz: str,
    values: dict[date, float | int],
) -> list[dict]:
    return [
        {"date": day.isoformat(), "value": values.get(day)}
        for day in iter_days(start, end, tz)
    ]


def fact_day_map(facts: Iterable[UsageFact], tz: str) -> dict[date, int]:
    result: dict[date, int] = {}
    for fact in facts:
        day = local(fact.occurred_at, tz).date()
        result[day] = result.get(day, 0) + 1
    return result


def day_buckets(start: datetime, end: datetime, tz: str) -> list[date]:
    return list(iter_days(start, end, tz))


def score_day_map(
    db: OrmSession,
    org_id: str,
    start: datetime,
    end: datetime,
    *,
    department_ids: set[str] | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
    tz: str = "Asia/Shanghai",
) -> dict[date, int]:
    stmt = select(ScoreEntry).where(
        ScoreEntry.org_id == org_id,
        ScoreEntry.occurred_at >= start,
        ScoreEntry.occurred_at < end,
    )
    if department_ids is not None:
        stmt = stmt.where(ScoreEntry.department_id.in_(department_ids))
    if person_id:
        stmt = stmt.where(ScoreEntry.person_id == person_id)
    if tool_ids is not None:
        stmt = stmt.where(ScoreEntry.tool_id.in_(tool_ids))
    result: dict[date, int] = {}
    for row in db.scalars(stmt).all():
        day = local(row.occurred_at, tz).date()
        result[day] = result.get(day, 0) + row.delta
    return result


def tool_domain_mix(
    db: OrmSession, tools: list[Tool], used_tool_ids: set[str]
) -> list[dict]:
    # Fixed object: tools with at least one effective use in the period.
    # An empty usage set yields an empty distribution, never the whole stock.
    if not used_tool_ids:
        return []
    selected = [tool for tool in tools if tool.id in used_tool_ids]
    if not selected:
        return []
    from ..models import Domain

    counts: dict[str, int] = {}
    for tool in selected:
        key = tool.domain_id or "__none__"
        counts[key] = counts.get(key, 0) + 1
    domains = {
        row.id: row
        for row in db.scalars(
            select(Domain).where(Domain.id.in_([key for key in counts if key != "__none__"]))
        ).all()
    }
    total = sum(counts.values())
    result = []
    domain_entries = []
    for domain_id, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        if domain_id == "__none__":
            continue
        domain = domains.get(domain_id)
        domain_entries.append(
            {
                "domain_id": domain_id,
                "display_name": domain.display_name if domain else "未分类",
                "tool_count": count,
                "ratio": round(count / total, 4) if total else 0,
            }
        )
    result.extend(domain_entries)
    if "__none__" in counts:
        count = counts["__none__"]
        result.append(
            {
                "domain_id": None,
                "display_name": "未分类",
                "tool_count": count,
                "ratio": round(count / total, 4) if total else 0,
            }
        )
    return result


def tool_runs_in_period(
    facts: Iterable[UsageFact],
    *,
    direction: str | None = None,
) -> dict[str, dict]:
    """Aggregate effective runs and last use per tool within a fact slice."""
    result: dict[str, dict] = {}
    for fact in facts:
        if fact.type != HUMAN or fact.status != "accepted":
            continue
        bucket = result.setdefault(fact.tool_id, {"effective_runs": 0, "last_used_at": None})
        bucket["effective_runs"] += 1
        if bucket["last_used_at"] is None or fact.occurred_at > bucket["last_used_at"]:
            bucket["last_used_at"] = fact.occurred_at
    return result


def coverage_ratio(active: int, eligible: int) -> tuple[float | None, str]:
    if eligible <= 0:
        return None, "期间范围内没有有效在职人员"
    return round(active / eligible, 4), ""
