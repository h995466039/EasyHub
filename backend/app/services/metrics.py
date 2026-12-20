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

from ..models import (
    Membership,
    OwnershipHistory,
    Review,
    ScoreEntry,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..timeutil import iter_days, local

HUMAN = "USE_SUCCEEDED"
DOWNLOAD = "DOWNLOAD_COMPLETED"
LINK = "LINK_OPEN"
AUTOMATION = "AUTOMATION_RUN"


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


def _scope(
    facts: Iterable[UsageFact],
    scope_ids: set[str] | None,
    direction: str | None,
    terms=None,
):
    from .metrics_scope import facts_for_scope

    return facts_for_scope(facts, scope_ids, direction, terms=terms)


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
    facts: list[UsageFact] | None = None,
) -> dict:
    rows = facts if facts is not None else facts_between(db, org_id, start, end)
    uses = [row for row in rows if row.type == HUMAN and row.status == "accepted"]
    downloads = [row for row in rows if row.type == DOWNLOAD]
    links = [row for row in rows if row.type == LINK]
    automations = [
        row for row in rows if row.type == AUTOMATION and row.status == "accepted"
    ]
    if person_id:
        uses = [row for row in uses if row.person_id == person_id]
        downloads = [row for row in downloads if row.person_id == person_id]
        links = [row for row in links if row.person_id == person_id]
        automations = [row for row in automations if row.person_id == person_id]
    if tool_ids is not None:
        uses = [row for row in uses if row.tool_id in tool_ids]
        downloads = [row for row in downloads if row.tool_id in tool_ids]
        links = [row for row in links if row.tool_id in tool_ids]
        automations = [row for row in automations if row.tool_id in tool_ids]
    if version_id:
        uses = [row for row in uses if row.version_id == version_id]
        downloads = [row for row in downloads if row.version_id == version_id]
        links = [row for row in links if row.version_id == version_id]
        automations = [row for row in automations if row.version_id == version_id]
    from .metrics_scope import scope_terms

    terms = scope_terms(db, org_id, scope_ids)
    uses = _scope(uses, scope_ids, direction, terms=terms)
    downloads = _scope(downloads, scope_ids, direction, terms=terms)
    links = _scope(links, scope_ids, direction, terms=terms)
    automations = _scope(automations, scope_ids, direction, terms=terms)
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
        "link_opens": len(links),
        "automation_runs": len(automations),
        "cross_dept_runs": len(cross),
        "total_runs": len(uses),
        "uses": uses,
        "download_facts": downloads,
        "link_facts": links,
        "automation_facts": automations,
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


def review_aggregate(
    db: OrmSession, tool_ids: set[str], *, version_id: str | None = None
) -> tuple[int, int]:
    if not tool_ids:
        return 0, 0
    stmt = select(func.count(Review.id), func.sum(Review.score)).where(
        Review.tool_id.in_(tool_ids), Review.state == "ACTIVE"
    )
    if version_id:
        stmt = stmt.where(Review.version_id == version_id)
    rows = db.execute(stmt).one()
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
    from .metrics_scope import score_total as scoped_score_total

    return scoped_score_total(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=department_ids,
        person_id=person_id,
        tool_ids=tool_ids,
    )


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
    from .metrics_scope import score_day_map as scoped_score_day_map

    return scoped_score_day_map(
        db,
        org_id=org_id,
        start=start,
        end=end,
        tz=tz,
        scope_ids=department_ids,
        person_id=person_id,
        tool_ids=tool_ids,
    )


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


def tool_domain_mix_from_facts(
    db: OrmSession, facts: Iterable[UsageFact]
) -> list[dict]:
    """Resolve domains from the version snapshot attached to each fact."""
    from .metrics_scope import tool_domain_ids
    from ..models import Domain

    pairs: set[tuple[str, str]] = set()
    latest: dict[str, UsageFact] = {}
    for fact in facts:
        if fact.type != HUMAN or fact.status != "accepted":
            continue
        current = latest.get(fact.tool_id)
        if (
            current is None
            or fact.occurred_at > current.occurred_at
            or (fact.occurred_at == current.occurred_at and fact.id > current.id)
        ):
            latest[fact.tool_id] = fact
    domains = tool_domain_ids(db, latest.values())
    for tool_id, fact in latest.items():
        pairs.add((domains.get(fact.id) or "__none__", tool_id))
    if not pairs:
        return []
    counts: dict[str, int] = {}
    for domain_key, _tool_id in pairs:
        counts[domain_key] = counts.get(domain_key, 0) + 1
    total = sum(counts.values())
    domain_ids = [key for key in counts if key != "__none__"]
    domains = {
        row.id: row
        for row in db.scalars(
            select(Domain).where(Domain.id.in_(domain_ids))
        ).all()
    } if domain_ids else {}
    result = []
    for domain_id, count in sorted(
        counts.items(), key=lambda item: (-item[1], item[0])
    ):
        if domain_id == "__none__":
            continue
        domain = domains.get(domain_id)
        result.append(
            {
                "domain_id": domain_id,
                "display_name": domain.display_name if domain else "未分类",
                "tool_count": count,
                "ratio": round(count / total, 4) if total else 0,
            }
        )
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


def first_release_count(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    scope_ids: set[str] | None = None,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
) -> int:
    if tool_ids is not None and not tool_ids:
        return 0
    if scope_ids is not None and not scope_ids:
        return 0
    stmt = select(Tool).where(
        Tool.org_id == org_id,
        Tool.first_listed_at.is_not(None),
        Tool.first_listed_at >= start,
        Tool.first_listed_at < end,
    )
    if tool_ids is not None:
        stmt = stmt.where(Tool.id.in_(tool_ids))
    tools = list(db.scalars(stmt).all())
    if not tools:
        return 0
    if version_id:
        release_versions = first_release_versions(db, tools)
        tools = [
            tool
            for tool in tools
            if getattr(release_versions.get(tool.id), "id", None) == version_id
        ]
    if scope_ids is not None and tools:
        owners = first_listing_owner_depts(db, tools)
        tools = [tool for tool in tools if owners[tool.id] in scope_ids]
    return len(tools)


def first_release_versions(
    db: OrmSession, tools: Iterable[Tool]
) -> dict[str, ToolVersion | None]:
    rows = [tool for tool in tools if tool.id]
    if not rows:
        return {}
    result: dict[str, ToolVersion | None] = {tool.id: None for tool in rows}
    versions = db.scalars(
        select(ToolVersion)
        .where(
            ToolVersion.tool_id.in_(result),
            ToolVersion.state == "APPROVED",
            ToolVersion.published_at.is_not(None),
        )
        .order_by(ToolVersion.tool_id, ToolVersion.published_at, ToolVersion.id)
    ).all()
    for version in versions:
        if result.get(version.tool_id) is None:
            result[version.tool_id] = version
    return result


def first_listing_owner_depts(
    db: OrmSession, tools: Iterable[Tool]
) -> dict[str, str]:
    rows = [tool for tool in tools if tool.first_listed_at is not None]
    if not rows:
        return {}
    histories = db.scalars(
        select(OwnershipHistory).where(
            OwnershipHistory.tool_id.in_({tool.id for tool in rows})
        )
    ).all()
    by_tool: dict[str, list[OwnershipHistory]] = {}
    for row in histories:
        by_tool.setdefault(row.tool_id, []).append(row)
    result: dict[str, str] = {}
    for tool in rows:
        moment = tool.first_listed_at
        candidates = [
            row
            for row in by_tool.get(tool.id, ())
            if row.valid_from <= moment
            and (row.valid_to is None or row.valid_to > moment)
        ]
        if candidates:
            effective = max(candidates, key=lambda item: (item.valid_from, item.id))
            result[tool.id] = effective.owner_dept_id
        else:
            result[tool.id] = tool.owner_dept_id
    return result


def first_release_version_id(db: OrmSession, tool: Tool) -> str | None:
    if tool.first_listed_at is None:
        return None
    version = first_release_versions(db, [tool]).get(tool.id)
    return version.id if version is not None else None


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
