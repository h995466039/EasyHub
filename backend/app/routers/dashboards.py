"""Dashboard templates.

Every template returns the same report header so that the frontend can switch
views without changing the time basis. ``X-Assignment-Id`` is mandatory and is
resolved against ``/me/views``; aggregates never grant download access.
"""

from __future__ import annotations

import math
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import METRIC_DEFINITIONS
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, invalid
from ..models import (
    AppRequestLog,
    Application,
    Approval,
    Department,
    Favorite,
    Person,
    Review,
    ScoreEntry,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..serializers import brief_department
from ..services import access, metrics, metrics_sql, orgtree, toolstats
from ..services.cache import cached
from ..timeutil import (
    iso,
    local,
    now_utc,
    period_bounds,
    previous_period,
)

router = APIRouter(tags=["dashboards"])


def _require_assignment(request: Request) -> str:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "驾驶舱请求必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    return assignment_id


def _metric(
    key: str,
    label: str,
    value,
    previous,
    unit: str,
    basis: str,
    *,
    data_status: str = "ok",
    reason: str | None = None,
    source: str | None = None,
    sampled_at: str | None = None,
    definition: str | None = None,
    numerator=None,
    denominator=None,
) -> dict:
    metrics_def = METRIC_DEFINITIONS.get(key, {})
    payload = {
        "key": key,
        "label": label,
        "value": value,
        "previous": previous,
        "unit": unit,
        "basis": basis,
        "data_status": data_status,
        "source": source or metrics_def.get("source"),
        "deduplication": metrics_def.get("deduplication"),
        "sampled_at": sampled_at,
        "definition": definition or metrics_def.get("definition"),
    }
    if numerator is not None:
        payload["numerator"] = numerator
    if denominator is not None:
        payload["denominator"] = denominator
    if reason:
        payload["reason"] = reason
    return payload


def _scope(assignment, label: str) -> dict:
    payload = {
        "kind": assignment.scope_kind,
        "id": assignment.scope_id,
        "label": label,
        "include_descendants": assignment.include_descendants,
    }
    if assignment.scope_kind == "SELF":
        payload.pop("include_descendants")
    return payload


def _trend(
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    current: dict,
    previous: dict,
    *,
    compare: bool,
) -> list[dict]:
    days = metrics.day_buckets(start, end, tz)
    prev_first = local(prev_start, tz).date()
    result = []
    for index, day in enumerate(days):
        point = {
            "date": day.isoformat(),
            "value": current.get(day, 0),
        }
        if compare:
            prev_day = prev_first + timedelta(days=index)
            point["previous_date"] = prev_day.isoformat()
            point["previous"] = previous.get(prev_day, 0)
        result.append(point)
    return result


def _visible_tool_items(
    db: OrmSession,
    person: Person,
    department: Department | None,
    runs: dict[str, dict],
    tz: str,
    limit: int = 20,
) -> dict:
    if not runs:
        return {"items": [], "next_cursor": None}
    tools = {
        row.id: row
        for row in db.scalars(select(Tool).where(Tool.id.in_(list(runs.keys())))).all()
    }
    departments = orgtree.all_departments(db, person.org_id)
    items = []
    for tool_id, bucket in runs.items():
        tool = tools.get(tool_id)
        if tool is None or not access.tool_visible(
            db, tool, person, department, departments
        ):
            continue
        items.append(
            {
                "tool_id": tool.id,
                "name": tool.name,
                "kind": tool.kind,
                "effective_runs": bucket["effective_runs"],
                "last_used_at": iso(bucket["last_used_at"], tz),
                "owner_department": brief_department(
                    db.get(Department, tool.owner_dept_id)
                ),
            }
        )
    items.sort(key=lambda item: (-item["effective_runs"], item["tool_id"]))
    return {"items": items[:limit], "next_cursor": None}


def _approval_task(db: OrmSession, person: Person, approval: Approval, tz: str) -> dict:
    tool = db.get(Tool, approval.tool_id)
    version = db.get(ToolVersion, approval.version_id) if approval.version_id else None
    actions: list[str] = []
    if approval.state == "OPEN":
        try:
            access.can_review(db, person, approval)
            actions = ["approvals.decision"]
        except ApiError:
            actions = []
    version_name = (
        version.name
        if version is not None and version.name is not None
        else (tool.name if tool else approval.tool_id)
    )
    title = f"「{version_name}」{version.semver if version else ''} 待审核"
    if approval.state == "UNASSIGNED":
        title = f"「{version_name}」{version.semver if version else ''} 待分派审核人"
    return {
        "id": approval.id,
        "type": "APPROVAL" if approval.state == "OPEN" else "UNASSIGNED",
        "title": title,
        "summary": f"审核范围：{approval.scope_label}",
        "target_type": "approval",
        "target_id": approval.id,
        "actions": actions,
    }


def _returned_tasks(db: OrmSession, person: Person, tool_ids: list[str], tz: str) -> list[dict]:
    if not tool_ids:
        return []
    rows = db.execute(
        select(ToolVersion, Tool)
        .join(Tool, Tool.id == ToolVersion.tool_id)
        .where(
            ToolVersion.tool_id.in_(tool_ids),
            ToolVersion.state == "RETURNED",
        )
        .order_by(ToolVersion.updated_at.desc())
    ).all()
    tasks = []
    for version, tool in rows:
        name = version.name if version.name is not None else tool.name
        actions = (
            ["versions.update", "versions.submit"]
            if tool.maintainer_id == person.id
            else []
        )
        tasks.append(
            {
                "id": version.id,
                "type": "RETURNED_VERSION",
                "title": f"「{name}」{version.semver} 已退回",
                "summary": version.returned_reason or "请修改后重新提交",
                "target_type": "version",
                "target_id": version.id,
                "actions": actions,
            }
        )
    return tasks


def _departments_for(assignment, db: OrmSession) -> set[str]:
    return access.assignment_scope_departments(db, assignment)


def _base(
    assignment,
    scope_label: str,
    start,
    end,
    tz: str,
    direction: str,
    metrics_payload: list[dict],
    trend: list[dict],
    domain_mix: list[dict],
    tools: dict,
    tasks: list[dict],
    **extra,
) -> dict:
    payload = {
        "from": iso(start, tz),
        "to": iso(end, tz),
        "time_zone": tz,
        "as_of": iso(now_utc(), tz),
        "scope": _scope(assignment, scope_label),
        "direction": direction,
        "rule_version": "v1",
        "data_status": "ok",
        "metrics": metrics_payload,
        "trend": trend,
        "domain_mix": domain_mix,
        "tools": tools,
        "tasks": tasks,
    }
    payload.update(extra)
    return payload


def _personal(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    compare: bool,
) -> dict:
    current = metrics_sql.core_counts(
        db, org_id=person.org_id, start=start, end=end, person_id=person.id
    )
    previous = metrics_sql.core_counts(
        db, org_id=person.org_id, start=prev_start, end=prev_end, person_id=person.id
    )
    day_map = metrics_sql.trend_counts(
        db, org_id=person.org_id, start=start, end=end, tz=tz, person_id=person.id
    )
    prev_day_map = metrics_sql.trend_counts(
        db, org_id=person.org_id, start=prev_start, end=prev_end, tz=tz, person_id=person.id
    )
    days = set(day_map)
    prev_days = set(prev_day_map)
    favorites = int(
        db.scalar(
            select(func.count(Favorite.id)).where(
                Favorite.person_id == person.id,
                Favorite.org_id == person.org_id,
                Favorite.active.is_(True),
            )
        )
        or 0
    )
    reviews = int(
        db.scalar(
            select(func.count(Review.id)).where(
                Review.person_id == person.id,
                Review.org_id == person.org_id,
                Review.state == "ACTIVE",
            )
        )
        or 0
    )
    contribution = metrics_sql.score_total(
        db, org_id=person.org_id, start=start, end=end, person_id=person.id
    )
    prev_contribution = metrics_sql.score_total(
        db, org_id=person.org_id, start=prev_start, end=prev_end, person_id=person.id
    )
    runs_map = metrics_sql.tool_runs(
        db, org_id=person.org_id, start=start, end=end, person_id=person.id
    )
    tool_ids = set(runs_map)
    tools = {
        row.id: row
        for row in db.scalars(select(Tool).where(Tool.id.in_(tool_ids))).all()
    } if tool_ids else {}
    return _base(
        assignment,
        "本人",
        start,
        end,
        tz,
        "consumer",
        [
            _metric("effective_runs", "有效使用", current["effective_runs"], previous["effective_runs"], "次", "period"),
            _metric("active_days", "活跃天数", len(days), len(prev_days), "天", "period"),
            _metric("favorites", "收藏", favorites, None, "个", "current"),
            _metric("reviews_given", "已发评价", reviews, None, "条", "current"),
            _metric("contribution", "个人积分", contribution, prev_contribution, "分", "period"),
        ],
        _trend(start, end, prev_start, prev_end, tz, day_map, prev_day_map, compare=compare),
        metrics.tool_domain_mix(db, list(tools.values()), tool_ids),
        _visible_tool_items(db, person, access.primary_department(db, person), runs_map, tz),
        _returned_tasks(db, person, toolstats.tool_ids_for(db, creator_id=person.id), tz),
    )


def _creator(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    compare: bool,
    version_id: str | None = None,
) -> dict:
    own_tools = list(
        db.scalars(
            select(Tool).where(
                Tool.org_id == person.org_id,
                (Tool.creator_id == person.id) | (Tool.maintainer_id == person.id),
            )
        ).all()
    )
    own_ids = {tool.id for tool in own_tools}
    versions = db.execute(
        select(ToolVersion, Tool)
        .join(Tool, Tool.id == ToolVersion.tool_id)
        .where(
            Tool.org_id == person.org_id,
            (Tool.creator_id == person.id) | (Tool.maintainer_id == person.id),
        )
        .order_by(Tool.name, ToolVersion.created_at.desc())
    ).all()
    selected_tool_id: str | None = None
    if version_id:
        selected = db.get(ToolVersion, version_id)
        if selected is None or selected.tool_id not in own_ids:
            raise invalid("所选版本不属于当前创作者可见作品。")
        selected_tool_id = selected.tool_id
        own_ids = {selected.tool_id}
        own_tools = [tool for tool in own_tools if tool.id == selected.tool_id]
    current = metrics_sql.core_counts(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        tool_ids=own_ids,
        version_id=version_id,
    )
    previous = metrics_sql.core_counts(
        db,
        org_id=person.org_id,
        start=prev_start,
        end=prev_end,
        tool_ids=own_ids,
        version_id=version_id,
    )
    if version_id:
        review_rows = db.execute(
            select(func.count(Review.id), func.sum(Review.score)).where(
                Review.org_id == person.org_id,
                Review.version_id == version_id,
                Review.state == "ACTIVE",
            )
        ).one()
        review_count, review_sum = int(review_rows[0] or 0), int(review_rows[1] or 0)
    else:
        review_count, review_sum = metrics.review_aggregate(db, own_ids)
    contribution = metrics_sql.score_total(
        db, org_id=person.org_id, start=start, end=end, person_id=person.id
    )
    prev_contribution = metrics_sql.score_total(
        db, org_id=person.org_id, start=prev_start, end=prev_end, person_id=person.id
    )
    listed = len([tool for tool in own_tools if tool.status == "LISTED"])
    runs_map = metrics_sql.tool_runs(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        tool_ids=own_ids,
        version_id=version_id,
    )
    day_map = metrics_sql.trend_counts(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        tz=tz,
        tool_ids=own_ids,
        version_id=version_id,
    )
    prev_day_map = metrics_sql.trend_counts(
        db,
        org_id=person.org_id,
        start=prev_start,
        end=prev_end,
        tz=tz,
        tool_ids=own_ids,
        version_id=version_id,
    )
    used_ids = set(runs_map)
    return _base(
        assignment,
        "本人贡献与维护",
        start,
        end,
        tz,
        "provider",
        [
            _metric("listed_tools", "已上架工具", listed, None, "个", "current"),
            _metric("effective_runs", "作品有效使用", current["effective_runs"], previous["effective_runs"], "次", "period"),
            _metric("active_users", "作品使用人数", current["active_users"], previous["active_users"], "人", "period"),
            _metric("downloads", "作品下载次数", current["downloads"], previous["downloads"], "次", "period"),
            _metric("rating_avg", "作品均分", metrics.review_avg(review_count, review_sum), None, "分", "current"),
            _metric("contribution", "个人积分", contribution, prev_contribution, "分", "period"),
        ],
        _trend(start, end, prev_start, prev_end, tz, day_map, prev_day_map, compare=compare),
        metrics.tool_domain_mix(db, own_tools, used_ids),
        _visible_tool_items(db, person, access.primary_department(db, person), runs_map, tz),
        _returned_tasks(db, person, list(own_ids), tz),
        versions=[
            {
                "id": version.id,
                "tool_id": tool.id,
                "tool_name": version.name if version.name is not None else tool.name,
                "semver": version.semver,
                "state": version.state,
            }
            for version, tool in versions
        ],
        selected_version_id=version_id,
        selected_tool_id=selected_tool_id,
    )


def _department(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    direction: str,
    compare: bool,
) -> dict:
    scope_ids = _departments_for(assignment, db)
    label = access.scope_label(db, assignment)
    current = metrics_sql.core_counts(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
    )
    previous = metrics_sql.core_counts(
        db,
        org_id=person.org_id,
        start=prev_start,
        end=prev_end,
        scope_ids=scope_ids,
        direction=direction,
    )
    employees = metrics_sql.employee_count(
        db, org_id=person.org_id, scope_ids=scope_ids, start=start, end=end
    )
    prev_employees = metrics_sql.employee_count(
        db, org_id=person.org_id, scope_ids=scope_ids, start=prev_start, end=prev_end
    )
    coverage, coverage_reason = metrics.coverage_ratio(current["active_users"], employees)
    prev_coverage, _ = metrics.coverage_ratio(
        previous["active_users"], prev_employees
    )
    contribution = metrics_sql.score_total(
        db, org_id=person.org_id, start=start, end=end, department_ids=scope_ids
    )
    prev_contribution = metrics_sql.score_total(
        db, org_id=person.org_id, start=prev_start, end=prev_end, department_ids=scope_ids
    )
    per_capita = round(contribution / employees, 2) if employees else None
    prev_per_capita = round(prev_contribution / prev_employees, 2) if prev_employees else None
    if direction == "provider":
        cross_value = (
            round(current["cross_dept_runs"] / current["total_runs"], 4)
            if current["total_runs"]
            else None
        )
        prev_cross = (
            round(previous["cross_dept_runs"] / previous["total_runs"], 4)
            if previous["total_runs"]
            else None
        )
    else:
        cross_value = None
        prev_cross = None

    if direction == "provider":
        in_scope_tools = {
            tool.id: tool
            for tool in db.scalars(
                select(Tool).where(
                    Tool.org_id == person.org_id,
                    Tool.owner_dept_id.in_(scope_ids),
                    Tool.status == "LISTED",
                )
            ).all()
        }
    runs_map = metrics_sql.tool_runs(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
    )
    used_ids = {
        tool_id for tool_id in runs_map if tool_id in in_scope_tools
    } if direction == "provider" else set(runs_map)
    if direction != "provider":
        in_scope_tools = {
            tool.id: tool
            for tool in db.scalars(
                select(Tool).where(
                    Tool.org_id == person.org_id,
                    Tool.id.in_(used_ids),
                    Tool.status == "LISTED",
                )
            ).all()
        } if used_ids else {}
    department = access.primary_department(db, person)
    payload = _base(
        assignment,
        label,
        start,
        end,
        tz,
        direction,
        [
            _metric("effective_runs", "有效使用", current["effective_runs"], previous["effective_runs"], "次", "period"),
            _metric("active_users", "有效使用人数", current["active_users"], previous["active_users"], "人", "period", numerator=current["active_users"], denominator=employees),
            _metric("adopted_tools", "采用工具数", current["adopted_tools"], previous["adopted_tools"], "个", "period"),
            _metric(
                "coverage",
                "应用覆盖率",
                coverage if direction == "consumer" else None,
                prev_coverage if direction == "consumer" else None,
                "ratio",
                "period",
                data_status="not_applicable" if direction == "provider" else "ok",
                reason=(
                    "仅消费方向统计应用覆盖率"
                    if direction == "provider"
                    else (coverage_reason or None)
                ),
                numerator=current["active_users"] if direction == "consumer" else None,
                denominator=employees if direction == "consumer" else None,
            ),
            _metric(
                "cross_dept_rate",
                "跨部门复用率",
                cross_value,
                prev_cross,
                "ratio",
                "period",
                data_status="not_applicable" if direction != "provider" else "ok",
                reason="内部应用方向不适用" if direction != "provider" else None,
                numerator=current["cross_dept_runs"] if direction == "provider" else None,
                denominator=current["total_runs"] if direction == "provider" else None,
            ),
            _metric(
                "contribution",
                "贡献积分",
                contribution if direction == "provider" else None,
                prev_contribution if direction == "provider" else None,
                "分",
                "period",
                data_status="not_applicable" if direction != "provider" else "ok",
                reason="内部应用方向不统计部门贡献分" if direction != "provider" else None,
            ),
            _metric(
                "per_capita",
                "人均贡献",
                per_capita if direction == "provider" else None,
                prev_per_capita if direction == "provider" else None,
                "分",
                "period",
                data_status="not_applicable" if direction != "provider" else "ok",
                reason="内部应用方向不统计人均贡献" if direction != "provider" else None,
                numerator=contribution if direction == "provider" else None,
                denominator=employees if direction == "provider" else None,
            ),
            _metric("downloads", "下载次数", current["downloads"], previous["downloads"], "次", "period"),
            _metric("downloaders", "下载人数", current["downloaders"], previous["downloaders"], "人", "period"),
        ],
        _trend(
            start,
            end,
            prev_start,
            prev_end,
            tz,
            metrics_sql.trend_counts(
                db,
                org_id=person.org_id,
                start=start,
                end=end,
                tz=tz,
                scope_ids=scope_ids,
                direction=direction,
            ),
            metrics_sql.trend_counts(
                db,
                org_id=person.org_id,
                start=prev_start,
                end=prev_end,
                tz=tz,
                scope_ids=scope_ids,
                direction=direction,
            ),
            compare=compare,
        ),
        metrics.tool_domain_mix(db, list(in_scope_tools.values()), used_ids),
        _visible_tool_items(db, person, department, runs_map, tz),
        _department_tasks(db, person, assignment, scope_ids, tz),
        employees=employees,
    )
    return payload


def _department_tasks(
    db: OrmSession, person: Person, assignment, scope_ids: set[str], tz: str
) -> list[dict]:
    approvals = db.scalars(
        select(Approval).where(
            Approval.org_id == person.org_id,
            Approval.scope_id.in_(scope_ids),
            Approval.state.in_(("OPEN", "UNASSIGNED")),
        )
    ).all()
    tasks = [_approval_task(db, person, row, tz) for row in approvals]
    tools = db.scalars(
        select(Tool).where(Tool.org_id == person.org_id, Tool.owner_dept_id.in_(scope_ids))
    ).all()
    tasks.extend(_returned_tasks(db, person, [tool.id for tool in tools], tz))
    return tasks


def _organization(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    direction: str,
    compare: bool,
    settings: Settings,
    can_compare: bool,
) -> dict:
    payload = _department(
        db,
        person,
        assignment,
        start,
        end,
        prev_start,
        prev_end,
        tz,
        direction,
        compare,
    )
    departments = orgtree.all_departments(db, person.org_id)
    root = orgtree.root_department(departments)
    rows = []
    listed_tools = {
        row.id: row
        for row in db.scalars(
            select(Tool).where(Tool.org_id == person.org_id, Tool.status == "LISTED")
        ).all()
    }
    if root is not None and can_compare:
        for child in [row for row in departments if row.parent_id == root.id and row.status == "ACTIVE"]:
            subtree = orgtree.subtree_ids(departments, child.id)
            subtree_tools = {
                tool_id for tool_id, tool in listed_tools.items() if tool.owner_dept_id in subtree
            }
            counts = metrics_sql.core_counts(
                db,
                org_id=person.org_id,
                start=start,
                end=end,
                scope_ids=subtree,
                direction=direction,
                tool_ids=subtree_tools if direction == "provider" else None,
            )
            employees = metrics_sql.employee_count(
                db, org_id=person.org_id, scope_ids=subtree, start=start, end=end
            )
            contribution = metrics_sql.score_total(
                db,
                org_id=person.org_id,
                start=start,
                end=end,
                department_ids=subtree,
                tool_ids=subtree_tools if direction == "provider" else None,
            )
            if direction == "provider":
                sample = int(
                    db.scalar(
                        select(func.count(func.distinct(ScoreEntry.person_id))).where(
                            ScoreEntry.org_id == person.org_id,
                            ScoreEntry.department_id.in_(subtree),
                            ScoreEntry.occurred_at >= start,
                            ScoreEntry.occurred_at < end,
                            ScoreEntry.tool_id.in_(subtree_tools) if subtree_tools else False,
                        )
                    )
                    or 0
                ) if subtree_tools else 0
            else:
                sample = int(
                    db.scalar(
                        select(func.count(func.distinct(UsageFact.person_id))).where(
                            UsageFact.org_id == person.org_id,
                            UsageFact.type == "USE_SUCCEEDED",
                            UsageFact.status == "accepted",
                            UsageFact.consumer_dept_id.in_(subtree),
                            UsageFact.occurred_at >= start,
                            UsageFact.occurred_at < end,
                            UsageFact.person_id.is_not(None),
                        )
                    )
                    or 0
                )
            suppressed = sample < settings.low_sample_threshold
            rows.append(
                {
                    "department": brief_department(child),
                    "effective_runs": None if suppressed else counts["effective_runs"],
                    "active_users": None if suppressed else counts["active_users"],
                    "contribution": (
                        None
                        if suppressed or direction != "provider"
                        else contribution
                    ),
                    "per_capita": (
                        None
                        if suppressed or direction != "provider" or not employees
                        else round(contribution / employees, 2)
                    ),
                    "sample_size": None if suppressed else sample,
                    "denominator": None if suppressed else employees,
                    "data_status": "suppressed" if suppressed else "ok",
                }
            )
    payload["department_compare"] = rows
    return payload


def _operations(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    compare: bool,
) -> dict:
    scope_ids = _departments_for(assignment, db)
    approvals = list(
        db.scalars(
            select(Approval).where(
                Approval.org_id == person.org_id,
                Approval.scope_id.in_(scope_ids),
                Approval.state.in_(("OPEN", "UNASSIGNED", "RETURNED")),
            )
        ).all()
    )
    visible = []
    role_allows_review = access.assignment_has_permission(db, assignment, "release.review")
    for row in approvals:
        if row.state == "UNASSIGNED":
            # Unassigned tasks belong to the responsible scope, not only to
            # people who happen to be eligible candidates today.
            if access.assignment_covers_department(db, assignment, row.scope_id):
                visible.append(row)
            continue
        if row.state != "OPEN":
            continue
        if not role_allows_review:
            continue
        if not access.assignment_covers_department(db, assignment, row.scope_id):
            continue
        candidates = access.reviewer_candidates(db, row)
        if any(candidate.id == person.id for _assignment, candidate in candidates):
            visible.append(row)
    pending = [row for row in visible if row.state == "OPEN"]
    unassigned = [row for row in visible if row.state == "UNASSIGNED"]
    now = now_utc()
    overdue = [row for row in pending if row.due_at is not None and row.due_at < now]
    has_due_dates = any(row.due_at is not None for row in pending)
    returned_tools = list(
        db.scalars(
            select(Tool).where(
                Tool.org_id == person.org_id, Tool.owner_dept_id.in_(scope_ids)
            )
        ).all()
    )
    returned_tasks = _returned_tasks(db, person, [tool.id for tool in returned_tools], tz)
    tasks = [_approval_task(db, person, row, tz) for row in visible] + returned_tasks
    return _base(
        assignment,
        access.scope_label(db, assignment),
        start,
        end,
        tz,
        "provider",
        [
            _metric("pending_approvals", "待审核", len(pending), None, "个", "current"),
            _metric(
                "overdue_approvals",
                "逾期任务",
                len(overdue) if has_due_dates or not pending else None,
                None,
                "个",
                "current",
                data_status="ok" if has_due_dates or not pending else "not_applicable",
                reason=None if has_due_dates or not pending else "未设置受理时限",
            ),
            _metric("unassigned_approvals", "待分派", len(unassigned), None, "个", "current"),
            _metric("returned_versions", "退回待改", len(returned_tasks), None, "个", "current"),
        ],
        [],
        [],
        {"items": [], "next_cursor": None},
        tasks,
    )


def _platform(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    compare: bool,
) -> dict:
    scope_ids = _departments_for(assignment, db)
    tracked_tools = int(
        db.scalar(
            select(func.count(Tool.id)).where(
                Tool.org_id == person.org_id,
                Tool.owner_dept_id.in_(scope_ids),
            )
        )
        or 0
    )
    # No monitoring collector is connected in the pilot. Never present fake
    # zero delay/queue or a 100% health ratio.
    return _base(
        assignment,
        access.scope_label(db, assignment),
        start,
        end,
        tz,
        "provider",
        [
            _metric(
                "stats_delay_minutes",
                "统计延迟",
                None,
                None,
                "分钟",
                "as_of",
                data_status="not_connected",
                reason="尚未接入统计投影延迟采集",
            ),
            _metric(
                "queue_depth",
                "待处理队列",
                None,
                None,
                "个",
                "current",
                data_status="not_connected",
                reason="尚未接入队列监控",
            ),
            _metric(
                "service_status",
                "服务状态",
                None,
                None,
                "ratio",
                "as_of",
                data_status="not_connected",
                reason="尚未接入服务健康检查",
            ),
            _metric(
                "tracked_tools",
                "纳管工具（全状态）",
                tracked_tools,
                None,
                "个",
                "current",
                sampled_at=iso(now_utc(), tz),
                definition="当前任职范围内的平台登记工具总数（含草稿、在架、归档与暂停）。",
            ),
        ],
        [],
        [],
        {"items": [], "next_cursor": None},
        [],
        monitoring={"status": "not_connected", "source": None, "sampled_at": None},
    )


def _p95(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return int(ordered[index])


def _application(
    db: OrmSession,
    person: Person,
    assignment,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    compare: bool,
    app_id: str | None = None,
) -> dict:
    from ..models import ApplicationGrant

    apps = list(
        db.scalars(
            select(Application).where(
                Application.org_id == person.org_id,
                Application.owner_id == person.id,
            )
        ).all()
    )
    if app_id:
        apps = [app for app in apps if app.id == app_id]
        if not apps:
            raise invalid("应用不存在或不在你的负责范围内。")
    app_ids = [app.id for app in apps]
    now = now_utc()
    grants = list(
        db.scalars(
            select(ApplicationGrant).where(
                ApplicationGrant.org_id == person.org_id,
                ApplicationGrant.app_id.in_(app_ids),
                ApplicationGrant.status == "ACTIVE",
            )
        ).all()
    ) if app_ids else []
    active_grants = [
        grant for grant in grants if grant.valid_to is None or grant.valid_to > now
    ]
    connected_app_ids = {grant.app_id for grant in active_grants}
    connected = bool(connected_app_ids)
    current_logs = []
    previous_logs = []
    if app_ids:
        current_logs = list(
            db.scalars(
                select(AppRequestLog).where(
                    AppRequestLog.org_id == person.org_id,
                    AppRequestLog.app_id.in_(app_ids),
                    AppRequestLog.created_at >= start,
                    AppRequestLog.created_at < end,
                )
            ).all()
        )
        previous_logs = list(
            db.scalars(
                select(AppRequestLog).where(
                    AppRequestLog.org_id == person.org_id,
                    AppRequestLog.app_id.in_(app_ids),
                    AppRequestLog.created_at >= prev_start,
                    AppRequestLog.created_at < prev_end,
                )
            ).all()
        )

    def summarize(logs):
        if logs is None:
            return None, None, None
        total = len(logs)
        if total == 0:
            return 0, None, None
        successes = sum(1 for row in logs if row.success)
        return (
            total,
            round(successes / total, 4),
            _p95([row.duration_ms for row in logs]),
        )

    if not connected:
        total = success_rate = p95 = None
        prev_total = prev_success_rate = prev_p95 = None
        base_status = "not_connected"
        reason = "当前账号没有获得有效授权的应用"
    else:
        total, success_rate, p95 = summarize(current_logs)
        prev_total, prev_success_rate, prev_p95 = summarize(previous_logs)
        base_status = "ok"
        reason = None
    no_sample = connected and total == 0
    payload = _base(
        assignment,
        access.scope_label(db, assignment),
        start,
        end,
        tz,
        "consumer",
        [
            _metric(
                "app_requests",
                "应用请求数",
                total,
                prev_total,
                "次",
                "period",
                data_status=base_status,
                reason=reason,
            ),
            _metric(
                "success_rate",
                "成功率",
                success_rate,
                prev_success_rate,
                "ratio",
                "period",
                data_status=base_status,
                reason=reason if not connected else ("无样本：期间没有应用请求" if no_sample else None),
            ),
            _metric(
                "p95_ms",
                "P95 耗时",
                p95,
                prev_p95,
                "毫秒",
                "period",
                data_status=base_status,
                reason=reason if not connected else ("无样本：期间没有应用请求" if no_sample else None),
            ),
            _metric(
                "active_apps",
                "有效应用",
                len([app for app in apps if app.status == "ACTIVE"]),
                None,
                "个",
                "current",
            ),
        ],
        [],
        [],
        {"items": [], "next_cursor": None},
        [],
        applications=[],
        applications_status="ok" if connected else "not_connected",
    )
    def channel_rows(logs) -> list[dict]:
        result = []
        by_channel: dict[str, list] = {}
        for row in logs:
            by_channel.setdefault(row.channel or "REST", []).append(row)
        for channel, rows in sorted(by_channel.items()):
            total = len(rows)
            successes = sum(1 for row in rows if row.success)
            result.append(
                {
                    "channel": channel,
                    "request_count": total,
                    "success_rate": round(successes / total, 4) if total else None,
                    "p95_ms": _p95([row.duration_ms for row in rows]),
                }
            )
        return result

    app_rows = []
    for app in apps:
        app_logs = [row for row in current_logs if row.app_id == app.id]
        app_total, app_success, app_p95 = summarize(app_logs)
        app_grants = [grant for grant in active_grants if grant.app_id == app.id]
        nearest = min(
            [grant.valid_to for grant in app_grants if grant.valid_to is not None],
            default=None,
        )
        app_rows.append(
            {
                "id": app.id,
                "name": app.name,
                "status": app.status,
                "connected": app.id in connected_app_ids,
                "valid_to": iso(nearest, tz) if nearest else None,
                "grant_valid_to": iso(nearest, tz) if nearest else None,
                "expiring_soon": bool(
                    nearest is not None and nearest <= now + timedelta(days=7)
                ),
                "request_count": app_total if app_total is not None else None,
                "success_rate": app_success,
                "p95_ms": app_p95,
                "channels": channel_rows(app_logs),
            }
        )
    payload["applications"] = app_rows
    payload["channels"] = channel_rows(current_logs)
    return payload


@router.get("/dashboards/{template_key}")
def get_dashboard(
    template_key: str,
    request: Request,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    direction: str = Query("provider", pattern="^(provider|consumer)$"),
    interval: str = "day",
    compare: str = Query("previous", pattern="^(previous|none)$"),
    tools_limit: int = Query(20, ge=1, le=100),
    app_id: str | None = None,
    version_id: str | None = None,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment_id = _require_assignment(request)
    assignment, role = access.resolve_view(db, person, assignment_id, template_key)
    try:
        start, end = period_bounds(from_, to, settings.time_zone, default_days=7)
    except ValueError as exc:
        raise invalid(str(exc)) from exc
    prev_start, prev_end = previous_period(start, end)
    compare_flag = compare == "previous"
    tz = settings.time_zone

    def build() -> dict:
        if template_key == "personal":
            payload = _personal(
                db, person, assignment, start, end, prev_start, prev_end, tz, compare_flag
            )
        elif template_key == "creator":
            payload = _creator(
                db,
                person,
                assignment,
                start,
                end,
                prev_start,
                prev_end,
                tz,
                compare_flag,
                version_id=version_id,
            )
        elif template_key == "department":
            payload = _department(
                db, person, assignment, start, end, prev_start, prev_end, tz, direction, compare_flag
            )
        elif template_key == "organization":
            payload = _organization(
                db,
                person,
                assignment,
                start,
                end,
                prev_start,
                prev_end,
                tz,
                direction,
                compare_flag,
                settings,
                "stats.compare" in set(access.effective_capabilities(assignment, role)),
            )
        elif template_key == "operations":
            payload = _operations(
                db, person, assignment, start, end, prev_start, prev_end, tz, compare_flag
            )
        elif template_key == "platform":
            payload = _platform(
                db, person, assignment, start, end, prev_start, prev_end, tz, compare_flag
            )
        elif template_key == "application":
            payload = _application(
                db,
                person,
                assignment,
                start,
                end,
                prev_start,
                prev_end,
                tz,
                compare_flag,
                app_id=app_id,
            )
        else:
            raise invalid("未知的工作台模板。")
        payload["interval"] = interval
        payload["components"] = access.components_for_assignment(
            template_key, assignment, role
        )
        payload["role"] = {
            "id": role.id,
            "display_name": role.display_name,
            "management_name": role.management_name,
        }
        if payload["tools"]["items"]:
            payload["tools"]["items"] = payload["tools"]["items"][:tools_limit]
        return payload

    return cached(
        request.app,
        (
            "dashboard",
            person.id,
            assignment.id,
            template_key,
            direction,
            from_,
            to,
            compare,
            interval,
            tools_limit,
            app_id,
            version_id,
        ),
        settings.cache_ttl_seconds,
        build,
    )
