"""Rankings with stable tie handling and small-sample suppression."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import forbidden, invalid
from ..models import (
    Department,
    Domain,
    Membership,
    Person,
    ScoreEntry,
    Tool,
    UsageFact,
)
from ..serializers import brief_department, brief_domain, brief_person
from ..services import access, catalog, metrics_sql, orgtree, pagination, toolstats
from ..services.cache import cache_get, cache_set
from ..serializers import person_primary_department_map
from ..timeutil import iso, now_utc, period_bounds
from ..constants import METRIC_DEFINITIONS

router = APIRouter(prefix="/rankings", tags=["rankings"])

ENTITY_METRICS = {
    "tool": {"contribution", "active_users", "rating_avg", "favorites", "downloads", "updated_at"},
    "person": {"contribution"},
    "department": {"contribution", "per_capita", "coverage", "active_users"},
}

EVENT_METRICS = {"active_users", "downloads", "coverage", "effective_runs", "per_capita"}


def _assign_ranks(values: list[float]) -> list[int]:
    ranks = []
    for value in values:
        ranks.append(1 + sum(1 for other in values if other > value))
    return ranks


@router.get("")
def get_rankings(
    request: Request,
    entity: str = Query("tool", pattern="^(tool|person|department)$"),
    metric: str = "contribution",
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    department_id: str | None = None,
    domain_id: str | None = None,
    direction: str | None = Query(None, pattern="^(provider|consumer)$"),
    period_mode: str = Query("current", pattern="^(current|period)$"),
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db,
        person,
        "rankings.read",
        assignment_id=request.headers.get("X-Assignment-Id"),
    )
    if metric not in ENTITY_METRICS.get(entity, set()):
        raise invalid(
            f"{entity} 不支持指标 {metric}。",
            [{"path": "metric", "message": "请选择已定义的指标"}],
        )
    effective_direction = direction
    if entity == "department":
        if effective_direction is None:
            effective_direction = (
                "consumer" if metric in {"active_users", "coverage"} else "provider"
            )
        expected = "consumer" if metric in {"active_users", "coverage"} else "provider"
        if effective_direction != expected:
            raise invalid(
                "该部门指标只适用于对应方向。",
                [{"path": "direction", "message": f"{metric} 仅支持 {expected} 方向"}],
            )
    cache_key = (
        "rankings",
        person.id,
        assignment.id,
        entity,
        metric,
        from_,
        to,
        department_id,
        domain_id,
        direction,
        period_mode,
        cursor,
        limit,
    )
    cached_payload = cache_get(request.app, cache_key)
    if cached_payload is not None:
        return cached_payload
    needs_period = (
        period_mode == "period"
        or metric in EVENT_METRICS
        or (entity == "department" and metric in {"per_capita", "coverage", "active_users"})
    )
    try:
        start, end = period_bounds(from_, to, settings.time_zone, default_days=30)
    except ValueError as exc:
        raise invalid(str(exc)) from exc
    if not needs_period:
        start = None  # type: ignore[assignment]
        end = None  # type: ignore[assignment]

    departments = orgtree.all_departments(db, person.org_id)
    scope_ids: set[str] | None = None
    assignment_scope = access.assignment_scope_departments(db, assignment, departments)
    if department_id:
        department = db.get(Department, department_id)
        if department is None or department.org_id != person.org_id:
            raise invalid("部门不存在。")
        if not access.assignment_covers_department(db, assignment, department.id, departments):
            raise forbidden("该部门不在当前任职范围内。", "OUT_OF_SCOPE")
        scope_ids = orgtree.subtree_ids(departments, department.id)
    elif entity == "department":
        scope_ids = assignment_scope

    visible_tools = catalog.visible_listed(db, person)
    if domain_id:
        visible_tools = [tool for tool in visible_tools if tool.domain_id == domain_id]
    if scope_ids is not None:
        visible_tools = [tool for tool in visible_tools if tool.owner_dept_id in scope_ids]
    tool_ids = {tool.id for tool in visible_tools}
    tool_map = {tool.id: tool for tool in visible_tools}

    if entity == "tool":
        items = _rank_tools(
            db,
            person,
            metric,
            visible_tools,
            tool_ids,
            start,
            end,
            scope_ids,
            settings,
        )
    elif entity == "person":
        items = _rank_people(
            db, person, metric, tool_ids, tool_map, start, end, settings
        )
    else:
        items = _rank_departments(
            db,
            person,
            metric,
            departments,
            scope_ids,
            start,
            end,
            settings,
            tool_ids=tool_ids,
        )

    fp = pagination.fingerprint(
        kind="rankings",
        entity=entity,
        metric=metric,
        from_=from_,
        to=to,
        department_id=department_id,
        domain_id=domain_id,
        direction=direction,
        period_mode=period_mode,
        person=person.id,
        assignment=assignment.id,
    )
    window, next_cursor = pagination.paginate(items, cursor, fp, limit)
    payload = {
        "items": window,
        "next_cursor": next_cursor,
        "total": len(items),
        "entity": entity,
        "metric": metric,
        "from": iso(start, settings.time_zone) if start else None,
        "to": iso(end, settings.time_zone) if end else None,
        "time_zone": settings.time_zone,
        "as_of": iso(now_utc(), settings.time_zone),
        "rule_version": "v1",
        "data_status": "ok",
        "direction": effective_direction,
        "scope": {
            "kind": assignment.scope_kind,
            "id": assignment.scope_id,
            "label": access.scope_label(db, assignment),
        },
        "definition": METRIC_DEFINITIONS.get(metric),
    }
    cache_set(request.app, cache_key, payload, settings.cache_ttl_seconds)
    return payload


def _rank_tools(
    db: OrmSession,
    person: Person,
    metric: str,
    tools: list[Tool],
    tool_ids: set[str],
    start,
    end,
    scope_ids: set[str] | None,
    settings: Settings,
) -> list[dict]:
    stats = toolstats.stats_for(db, list(tool_ids))
    scores = toolstats.scores_for(db, list(tool_ids))
    exact = toolstats.rating_exact(db, list(tool_ids))
    period_scores: dict[str, int] = {}
    period_downloads: dict[str, int] = {}
    period_users: dict[str, int] = {}
    if start is not None and end is not None:
        period_users = metrics_sql.tool_active_users(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            tool_ids=tool_ids,
            scope_ids=scope_ids,
            direction="provider",
        )
        period_downloads = metrics_sql.tool_downloads(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            tool_ids=tool_ids,
        )
        for row in db.scalars(
            select(ScoreEntry).where(
                ScoreEntry.org_id == person.org_id,
                ScoreEntry.occurred_at >= start,
                ScoreEntry.occurred_at < end,
                ScoreEntry.tool_id.in_(tool_ids),
            )
        ).all():
            if scope_ids is not None and row.department_id not in scope_ids:
                continue
            period_scores[row.tool_id] = period_scores.get(row.tool_id, 0) + row.delta

    entries: list[dict] = []
    for tool in tools:
        bucket = stats.get(tool.id, {})
        count, total = exact.get(tool.id, (0, 0))
        if metric == "contribution":
            value = period_scores.get(tool.id, 0) if start else scores.get(tool.id, 0)
        elif metric == "active_users":
            value = period_users.get(tool.id, 0)
        elif metric == "downloads":
            value = period_downloads.get(tool.id, 0) if start else bucket.get("downloads", 0)
        elif metric == "favorites":
            value = bucket.get("favorites", 0)
        elif metric == "rating_avg":
            if count < settings.low_sample_threshold:
                continue
            rounded = round(total / count, 1)
            value = rounded
        else:  # updated_at
            value = tool.updated_at.timestamp()
        if value is None:
            continue
        sort_value = (
            total / count
            if metric == "rating_avg" and count
            else float(value)
        )
        entries.append(
            {
                "tool": {
                    "id": tool.id,
                    "name": tool.name,
                    "kind": tool.kind,
                    "icon_key": tool.icon_key,
                    "summary": tool.summary,
                    "domain": brief_domain(db.get(Domain, tool.domain_id) if tool.domain_id else None),
                    "owner_department": brief_department(db.get(Department, tool.owner_dept_id)),
                    "review_count": bucket.get("review_count", 0),
                    "active_users": period_users.get(tool.id, 0),
                },
                "value": value,
                "review_count": bucket.get("review_count", 0),
                "active_users": period_users.get(tool.id, 0),
                "metric": metric,
                "_sort": sort_value,
            }
        )
    entries.sort(key=lambda item: (-float(item["_sort"]), item["tool"]["id"]))
    values = [float(item["_sort"]) for item in entries]
    ranks = _assign_ranks(values)
    for item, rank in zip(entries, ranks, strict=False):
        item["rank"] = rank
    for item in entries:
        item.pop("_sort", None)
    return entries


def _rank_people(
    db: OrmSession,
    person: Person,
    metric: str,
    tool_ids: set[str],
    tool_map: dict[str, Tool],
    start,
    end,
    settings: Settings,
) -> list[dict]:
    if not tool_ids:
        return []
    stmt = (
        select(
            ScoreEntry.person_id,
            func.sum(ScoreEntry.delta),
            func.count(func.distinct(ScoreEntry.tool_id)),
        )
        .where(
            ScoreEntry.org_id == person.org_id,
            ScoreEntry.tool_id.in_(tool_ids),
        )
        .group_by(ScoreEntry.person_id)
    )
    if start is not None and end is not None:
        stmt = stmt.where(
            ScoreEntry.occurred_at >= start, ScoreEntry.occurred_at < end
        )
    rows = db.execute(stmt).all()
    people = {
        row.id: row
        for row in db.scalars(
            select(Person).where(Person.id.in_([row[0] for row in rows]))
        ).all()
    } if rows else {}
    people_departments = person_primary_department_map(db, set(people))
    entries = []
    for person_id, value, tool_count in rows:
        if person_id not in people:
            continue
        entries.append(
            {
                "person": brief_person(people[person_id], people_departments.get(person_id)),
                "value": int(value or 0),
                "tool_count": int(tool_count or 0),
            }
        )
    entries.sort(key=lambda item: (-float(item["value"]), item["person"]["id"]))
    values = [float(item["value"]) for item in entries]
    ranks = _assign_ranks(values)
    for item, rank in zip(entries, ranks, strict=False):
        item["rank"] = rank
    return entries


def _rank_departments(
    db: OrmSession,
    person: Person,
    metric: str,
    departments: list[Department],
    scope_ids: set[str] | None,
    start,
    end,
    settings: Settings,
    *,
    tool_ids: set[str],
) -> list[dict]:
    usable = [
        row
        for row in departments
        if row.status == "ACTIVE" and row.parent_id is not None
    ]
    if scope_ids is not None:
        usable = [row for row in usable if row.id in scope_ids]
    if not usable or not tool_ids:
        return []
    usable_ids = {row.id for row in usable}

    score_stmt = (
        select(
            ScoreEntry.department_id,
            ScoreEntry.person_id,
            func.sum(ScoreEntry.delta),
        )
        .where(
            ScoreEntry.org_id == person.org_id,
            ScoreEntry.department_id.in_(usable_ids),
            ScoreEntry.tool_id.in_(tool_ids),
        )
        .group_by(ScoreEntry.department_id, ScoreEntry.person_id)
    )
    if start is not None and end is not None:
        score_stmt = score_stmt.where(
            ScoreEntry.occurred_at >= start, ScoreEntry.occurred_at < end
        )
    contributions: dict[str, int] = {}
    contributors: dict[str, set[str]] = {}
    for department_id, person_id, delta in db.execute(score_stmt).all():
        contributions[department_id] = contributions.get(department_id, 0) + int(
            delta or 0
        )
        contributors.setdefault(department_id, set()).add(person_id)

    users: dict[str, set[str]] = {}
    use_stmt = (
        select(UsageFact.consumer_dept_id, UsageFact.person_id)
        .where(
            UsageFact.org_id == person.org_id,
            UsageFact.type == "USE_SUCCEEDED",
            UsageFact.status == "accepted",
            UsageFact.consumer_dept_id.in_(usable_ids),
            UsageFact.tool_id.in_(tool_ids),
            UsageFact.person_id.is_not(None),
        )
        .distinct()
    )
    if start is not None and end is not None:
        use_stmt = use_stmt.where(
            UsageFact.occurred_at >= start, UsageFact.occurred_at < end
        )
    for department_id, person_id in db.execute(use_stmt).all():
        users.setdefault(department_id, set()).add(person_id)

    employees: dict[str, int] = {}
    if start is not None and end is not None:
        rows = db.execute(
            select(
                Membership.department_id,
                func.count(func.distinct(Membership.person_id)),
            )
            .where(
                Membership.org_id == person.org_id,
                Membership.is_primary.is_(True),
                Membership.department_id.in_(usable_ids),
                Membership.valid_from < end,
                (Membership.valid_to.is_(None)) | (Membership.valid_to > start),
            )
            .group_by(Membership.department_id)
        ).all()
    else:
        moment = now_utc()
        rows = db.execute(
            select(
                Membership.department_id,
                func.count(func.distinct(Membership.person_id)),
            )
            .where(
                Membership.org_id == person.org_id,
                Membership.is_primary.is_(True),
                Membership.department_id.in_(usable_ids),
                Membership.valid_from <= moment,
                (Membership.valid_to.is_(None)) | (Membership.valid_to > moment),
            )
            .group_by(Membership.department_id)
        ).all()
    employees = {department_id: int(count or 0) for department_id, count in rows}

    entries = []
    for department in usable:
        dept_contributors = contributors.get(department.id, set())
        dept_users = users.get(department.id, set())
        contribution = contributions.get(department.id, 0)
        employee_count = employees.get(department.id, 0)
        if metric in {"contribution", "per_capita"}:
            # Provider-side sample is the distinct people with contribution
            # evidence in the same period and scope; consumers never count here.
            sample = len(dept_contributors)
        else:
            # Consumer-side sample is the distinct people with eligible usage.
            sample = len(dept_users)
        status = "ok" if sample >= settings.low_sample_threshold else "suppressed"
        raw: float | int | None
        if metric == "contribution":
            raw = contribution
        elif metric == "per_capita":
            raw = round(contribution / employee_count, 2) if employee_count else None
        elif metric == "coverage":
            raw = (
                round(len(dept_users) / employee_count, 4)
                if employee_count
                else None
            )
        else:  # active_users
            raw = len(dept_users)
        if raw is None:
            status = "suppressed" if sample < settings.low_sample_threshold else "not_applicable"
        value = raw if status == "ok" else None
        entries.append(
            {
                "department": brief_department(department),
                "value": value,
                "sample_size": sample if status == "ok" else None,
                "denominator": employee_count if status == "ok" else None,
                "data_status": status,
            }
        )
    visible = [
        entry
        for entry in entries
        if entry["data_status"] == "ok" and entry["value"] is not None
    ]
    suppressed = [entry for entry in entries if entry["data_status"] != "ok"]
    visible.sort(key=lambda item: (-float(item["value"]), item["department"]["id"]))
    values = [float(item["value"]) for item in visible]
    ranks = _assign_ranks(values)
    for item, rank in zip(visible, ranks, strict=False):
        item["rank"] = rank
    for item in suppressed:
        item["rank"] = None
    return visible + suppressed
