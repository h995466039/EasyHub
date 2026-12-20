"""Rankings with stable tie handling and small-sample suppression."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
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
from ..services import (
    access,
    catalog,
    metrics,
    metrics_scope,
    metrics_sql,
    orgtree,
    pagination,
    toolstats,
)
from ..services.cache import cache_cleanup, cache_get, cache_set
from ..serializers import person_primary_department_map
from ..timeutil import iso, now_utc, report_period_bounds
from ..constants import METRIC_DEFINITIONS

router = APIRouter(prefix="/rankings", tags=["rankings"])

ENTITY_METRICS = {
    "tool": {"contribution", "active_users", "rating_avg", "favorites", "downloads", "updated_at"},
    "person": {"contribution"},
    "department": {"contribution", "per_capita", "coverage", "active_users"},
}

EVENT_METRICS = {"active_users", "downloads", "coverage", "effective_runs", "per_capita"}
TREND_METRICS = set(METRIC_DEFINITIONS) | {"updated_at"}
TREND_METRIC_UNITS = {
    "effective_runs": "次",
    "active_users": "人",
    "adopted_tools": "件",
    "coverage": "ratio",
    "cross_dept_rate": "ratio",
    "review_count": "人",
    "rating_avg": "星",
    "contribution": "分",
    "per_capita": "分/人",
    "downloads": "次",
    "downloaders": "人",
    "link_opens": "次",
    "first_releases": "件",
    "app_requests": "次",
    "success_rate": "ratio",
    "p95_ms": "ms",
    "stats_delay_minutes": "分钟",
    "queue_depth": "项",
    "service_status": "ratio",
    "tracked_tools": "件",
    "favorites": "个",
    "reviews_given": "条",
    "active_days": "天",
    "automation_runs": "次",
    "updated_at": "timestamp",
}


def _trend_meta(metric_id: str, *, basis: str) -> dict:
    if metric_id == "updated_at":
        definition = {
            "label": "最近更新",
            "source": "工具登记表",
            "deduplication": "按工具 ID 取最新更新时间",
        }
    else:
        definition = METRIC_DEFINITIONS[metric_id]
    return {
        "key": metric_id,
        "label": definition["label"],
        "unit": TREND_METRIC_UNITS.get(metric_id, ""),
        "basis": basis,
        "source": definition.get("source"),
        "deduplication": definition.get("deduplication"),
    }


def _assign_ranks(values: list[float]) -> list[int]:
    ranks = []
    for value in values:
        ranks.append(1 + sum(1 for other in values if other > value))
    return ranks


@router.get("")
@cache_cleanup
def get_rankings(
    request: Request,
    entity: str = Query("tool", pattern="^(tool|person|department)$"),
    metric: str = "contribution",
    trend_metric: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    department_id: str | None = None,
    domain_id: str | None = None,
    direction: str | None = Query(None, pattern="^(provider|consumer)$"),
    period_mode: str = Query(
        "current",
        pattern="^(current|period|natural_week|natural_month|natural_quarter|natural_year|custom)$",
    ),
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    scope_context = getattr(request.state, "mcp_scope_context", None)
    is_app_scope = bool(scope_context and scope_context.get("resource") == "rankings")
    scope_fingerprint = (
        {
            "app_scope": True,
            "scope_ids": sorted(scope_context.get("scope_ids") or []),
            "tool_ids": sorted(scope_context.get("tool_ids") or []),
            "label": scope_context.get("label"),
        }
        if is_app_scope
        else {"app_scope": False}
    )
    if is_app_scope:
        assignment = scope_context["assignment"]
    else:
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
    trend_metric_key = (trend_metric or metric).strip()
    if trend_metric_key not in TREND_METRICS:
        raise invalid(
            "未知趋势指标。",
            [{"path": "trend_metric", "message": "请选择已定义的趋势指标"}],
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
    elif effective_direction is not None and effective_direction != "provider":
        raise invalid(
            "该榜单只支持提供方向口径。",
            [{"path": "direction", "message": "仅支持 provider"}],
        )
    else:
        effective_direction = "provider"
    cache_key = (
        "rankings",
        person.id,
        assignment.id,
        entity,
        metric,
        trend_metric_key,
        from_,
        to,
        department_id,
        domain_id,
        direction,
        period_mode,
        cursor,
        limit,
        tuple(sorted((scope_context.get("tool_ids") or []) if is_app_scope else [])),
        tuple(sorted((scope_context.get("scope_ids") or []) if is_app_scope else [])),
    )
    cached_payload = cache_get(request.app, cache_key)
    if cached_payload is not None:
        return cached_payload
    needs_period = (
        period_mode != "current"
        or metric in EVENT_METRICS
        or (entity == "department" and metric in {"per_capita", "coverage", "active_users"})
    )
    if needs_period:
        effective_period_mode = (
            "period" if period_mode == "current" else period_mode
        )
        try:
            start, end = report_period_bounds(
                effective_period_mode,
                from_,
                to,
                settings.time_zone,
                default_days=30,
            )
        except ValueError as exc:
            raise invalid(str(exc)) from exc
    else:
        effective_period_mode = "current"
        start = None
        end = None

    departments = orgtree.all_departments(db, person.org_id)
    scope_ids: set[str] | None = None
    assignment_scope = (
        set(scope_context.get("scope_ids") or [])
        if is_app_scope
        else access.assignment_scope_departments(db, assignment, departments)
    )
    if department_id:
        department = db.get(Department, department_id)
        if department is None or department.org_id != person.org_id:
            raise invalid("部门不存在。")
        if is_app_scope:
            if department.id not in assignment_scope:
                raise forbidden("该部门不在当前应用授权范围内。", "OUT_OF_SCOPE")
        elif not access.assignment_covers_department(db, assignment, department.id, departments):
            raise forbidden("该部门不在当前任职范围内。", "OUT_OF_SCOPE")
        scope_ids = orgtree.subtree_ids(departments, department.id) & assignment_scope
    elif entity == "department":
        scope_ids = assignment_scope
    elif is_app_scope:
        scope_ids = assignment_scope

    if domain_id:
        domain = db.get(Domain, domain_id)
        if domain is None or domain.org_id != person.org_id:
            raise invalid(
                "领域不存在。",
                [{"path": "domain_id", "message": "请选择本组织的有效领域"}],
            )
    if entity == "department":
        # Department boards are management-history views. They aggregate
        # event-time snapshots across the authorized scope instead of being
        # truncated by what the manager can currently open as a reader.
        candidate_tools = list(
            db.scalars(
                select(Tool).where(Tool.org_id == person.org_id)
            ).all()
        )
        if is_app_scope:
            allowed_tools = set(scope_context.get("tool_ids") or [])
            candidate_tools = [
                tool for tool in candidate_tools if tool.id in allowed_tools
            ]
        population = "managed_history"
    elif is_app_scope:
        allowed_tools = set(scope_context.get("tool_ids") or [])
        candidate_tools = [
            tool
            for tool in db.scalars(
                select(Tool).where(Tool.org_id == person.org_id)
            ).all()
            if tool.id in allowed_tools
        ]
        population = "visible_listed"
    else:
        candidate_tools = catalog.visible_listed(db, person)
        population = "visible_listed"
    if domain_id:
        candidate_tools = [
            tool for tool in candidate_tools if tool.domain_id == domain_id
        ]
    # Public rankings stay on the visible listed set. Management department
    # rankings intentionally do not truncate by the viewer's own tool access.
    if (
        not is_app_scope
        and entity != "department"
        and scope_ids is not None
        and not (entity == "department" and effective_direction == "consumer")
    ):
        candidate_tools = [
            tool for tool in candidate_tools if tool.owner_dept_id in scope_ids
        ]
    tool_ids = {tool.id for tool in candidate_tools}
    tool_map = {tool.id: tool for tool in candidate_tools}

    if entity == "tool":
        items = _rank_tools(
            db,
            person,
            metric,
            candidate_tools,
            tool_ids,
            start,
            end,
            scope_ids,
            settings,
        )
    elif entity == "person":
        items = _rank_people(
            db,
            person,
            metric,
            tool_ids,
            tool_map,
            start,
            end,
            settings,
            scope_ids=scope_ids,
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
        trend_metric=trend_metric_key,
        from_=from_,
        to=to,
        department_id=department_id,
        domain_id=domain_id,
        direction=direction,
        period_mode=period_mode,
        effective_period_mode=effective_period_mode,
        person=person.id,
        assignment=assignment.id,
        scope=scope_fingerprint,
    )
    window, next_cursor = pagination.paginate(items, cursor, fp, limit)
    payload = {
        "items": window,
        "next_cursor": next_cursor,
        "total": len(items),
        "entity": entity,
        "metric": metric,
        "trend_metric": trend_metric_key,
        "trend_meta": _trend_meta(
            trend_metric_key,
            basis="current" if effective_period_mode == "current" else "period",
        ),
        "from": iso(start, settings.time_zone) if start else None,
        "to": iso(end, settings.time_zone) if end else None,
        "time_zone": settings.time_zone,
        "as_of": iso(now_utc(), settings.time_zone),
        "rule_version": "v1",
        "population": population,
        "period_mode": effective_period_mode,
        "breakdown_status": (
            "suppressed"
            if items and all(item.get("data_status") == "suppressed" for item in items)
            else (
                "partial"
                if any(item.get("data_status") == "suppressed" for item in items)
                else "complete"
            )
        ),
        "data_status": "ok",
        "direction": effective_direction,
        "scope": {
            "kind": assignment.scope_kind,
            "id": assignment.scope_id,
            "label": (
                scope_context.get("label") or "应用授权范围"
                if is_app_scope
                else access.scope_label(db, assignment)
            ),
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
    fields = {"reviews"}
    if metric == "favorites":
        fields.add("favorites")
    if metric == "downloads" and start is None:
        fields.add("downloads")
    stats = toolstats.stats_for(db, list(tool_ids), fields=fields)
    scores = (
        toolstats.scores_for(db, list(tool_ids))
        if metric == "contribution" and start is None
        else {}
    )
    exact = (
        toolstats.rating_exact(db, list(tool_ids))
        if metric == "rating_avg"
        else {}
    )
    domain_ids = {tool.domain_id for tool in tools if tool.domain_id}
    domain_map = (
        {
            row.id: row
            for row in db.scalars(
                select(Domain).where(Domain.id.in_(domain_ids))
            ).all()
        }
        if domain_ids
        else {}
    )
    owner_dept_ids = {tool.owner_dept_id for tool in tools if tool.owner_dept_id}
    department_map = (
        {
            row.id: row
            for row in db.scalars(
                select(Department).where(Department.id.in_(owner_dept_ids))
            ).all()
        }
        if owner_dept_ids
        else {}
    )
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
            scope_ids=scope_ids,
            direction="provider",
        )
        for row in metrics_scope.score_entries_for_scope(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            scope_ids=scope_ids,
            tool_ids=tool_ids,
        ):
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
        domain = (
            brief_domain(domain_map.get(tool.domain_id))
            if tool.domain_id and domain_map.get(tool.domain_id)
            else None
        )
        owner_department = brief_department(
            department_map.get(tool.owner_dept_id)
        )
        entries.append(
            {
                "tool": {
                    "id": tool.id,
                    "name": tool.name,
                    "kind": tool.kind,
                    "icon_key": tool.icon_key,
                    "summary": tool.summary,
                    "domain": domain,
                    "owner_department": owner_department,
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
    *,
    scope_ids: set[str] | None = None,
) -> list[dict]:
    if not tool_ids:
        return []
    entries_for_people = metrics_scope.score_entries_for_scope(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        tool_ids=tool_ids,
    )
    grouped: dict[str, dict] = {}
    for entry in entries_for_people:
        bucket = grouped.setdefault(
            entry.person_id, {"value": 0, "tools": set()}
        )
        bucket["value"] += int(entry.delta or 0)
        bucket["tools"].add(entry.tool_id)
    rows = [
        (person_id, bucket["value"], len(bucket["tools"]))
        for person_id, bucket in grouped.items()
    ]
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
    if not usable:
        return []
    usable_ids = {row.id for row in usable}
    department_map = {row.id: row for row in departments}

    contributions: dict[str, int] = {}
    contributors: dict[str, set[str]] = {}
    for entry in metrics_scope.score_entries_for_scope(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        tool_ids=tool_ids,
    ):
        for department_id in metrics_scope.score_path_ids(entry) & usable_ids:
            contributions[department_id] = contributions.get(department_id, 0) + int(
                entry.delta or 0
            )
            contributors.setdefault(department_id, set()).add(entry.person_id)

    users: dict[str, set[str]] = {}
    if tool_ids:
        facts = metrics.facts_between(db, person.org_id, start, end) if start and end else []
        if start is None or end is None:
            facts = list(
                db.scalars(
                    select(UsageFact).where(
                        UsageFact.org_id == person.org_id,
                        UsageFact.type == metrics.HUMAN,
                        UsageFact.status == "accepted",
                    )
                ).all()
            )
        for fact in facts:
            if (
                fact.tool_id not in tool_ids
                or fact.type != metrics.HUMAN
                or fact.status != "accepted"
                or not fact.person_id
            ):
                continue
            if start is not None and end is not None and not (
                start <= fact.occurred_at < end
            ):
                continue
            for department_id in (
                metrics_scope.fact_path_ids(fact, "consumer") & usable_ids
            ):
                users.setdefault(department_id, set()).add(fact.person_id)

    employees_by_department: dict[str, set[str]] = {
        department_id: set() for department_id in usable_ids
    }
    membership_stmt = select(Membership).where(
        Membership.org_id == person.org_id,
        Membership.is_primary.is_(True),
    )
    if start is not None and end is not None:
        membership_stmt = membership_stmt.where(
            Membership.valid_from < end,
            (Membership.valid_to.is_(None)) | (Membership.valid_to > start),
        )
    else:
        moment = now_utc()
        membership_stmt = membership_stmt.where(
            Membership.valid_from <= moment,
            (Membership.valid_to.is_(None)) | (Membership.valid_to > moment),
        )
    for membership in db.scalars(membership_stmt).all():
        membership_department = department_map.get(membership.department_id)
        path = (
            list(membership_department.path_ids or [])
            if membership_department is not None
            else []
        )
        for department_id in path:
            if department_id in employees_by_department:
                employees_by_department[department_id].add(membership.person_id)
    employees = {
        department_id: len(people)
        for department_id, people in employees_by_department.items()
    }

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
