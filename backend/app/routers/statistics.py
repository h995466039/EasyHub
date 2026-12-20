"""Metric explanation endpoint.

Returns numerator, denominator, sample size and data quality so every number
can be explained. Unsupported measurements are ``not_connected`` rather than a
fake zero, and low-sample ratings hide their components.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import METRIC_DEFINITIONS
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, invalid
from ..models import (
    Department,
    Domain,
    Membership,
    Person,
    Review,
    ScoreEntry,
    Tool,
    ToolVersion,
)
from ..serializers import brief_department
from ..services import access, metrics, metrics_sql, orgtree, score
from ..services.cache import cache_get, cache_set
from ..timeutil import day_start, iso, local, now_utc, period_bounds

router = APIRouter(tags=["statistics"])

GROUP_BY = {"department", "domain", "tool", "day"}


def _require_header(request: Request) -> str:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "统计请求必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    return assignment_id


def _measure(
    db: OrmSession,
    *,
    org_id: str,
    scope_ids: set[str],
    direction: str,
    start,
    end,
    metric: str,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
    settings: Settings,
) -> dict:
    core = metrics_sql.core_counts(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        tool_ids=tool_ids,
        version_id=version_id,
    )
    employees = metrics_sql.employee_count(
        db, org_id=org_id, scope_ids=scope_ids, start=start, end=end
    )
    result = {
        "numerator": None,
        "denominator": None,
        "value": None,
        "sample_size": None,
        "data_status": "ok",
        "reason": None,
    }

    if metric in {"app_requests", "success_rate", "p95_ms"}:
        import math

        from ..models import AppRequestLog, Application

        if direction != "consumer":
            result.update(
                data_status="not_applicable",
                reason="应用指标仅适用于消费方向",
            )
            return result
        # Application metrics use all registered applications in the
        # organization and their request logs.
        app_ids = {
            row.id
            for row in db.scalars(
                select(Application).where(Application.org_id == org_id)
            ).all()
        }
        logs = list(
            db.scalars(
                select(AppRequestLog).where(
                    AppRequestLog.org_id == org_id,
                    AppRequestLog.app_id.in_(app_ids),
                    AppRequestLog.created_at >= start,
                    AppRequestLog.created_at < end,
                )
            ).all()
        ) if app_ids else []
        if not app_ids:
            result.update(
                data_status="not_connected",
                reason="当前组织尚未登记接入应用",
            )
            return result
        total = len(logs)
        if metric == "app_requests":
            result.update(
                numerator=total,
                value=total,
                sample_size=total,
                reason="期间没有应用请求" if total == 0 else None,
            )
        elif metric == "success_rate":
            if total == 0:
                result.update(
                    sample_size=0,
                    reason="无样本：期间没有应用请求",
                )
            else:
                successes = sum(1 for row in logs if row.success)
                result.update(
                    numerator=successes,
                    denominator=total,
                    value=round(successes / total, 4),
                    sample_size=total,
                )
        else:
            if total == 0:
                result.update(
                    sample_size=0,
                    reason="无样本：期间没有应用请求",
                )
            else:
                ordered = sorted(row.duration_ms for row in logs)
                index = max(0, min(total - 1, math.ceil(0.95 * total) - 1))
                result.update(
                    numerator=ordered[index],
                    value=ordered[index],
                    sample_size=total,
                )
        return result
    if metric == "effective_runs":
        result.update(
            numerator=core["effective_runs"],
            denominator=None,
            value=core["effective_runs"],
            sample_size=core["active_users"],
        )
    elif metric == "active_users":
        result.update(
            numerator=core["active_users"], value=core["active_users"], sample_size=core["active_users"]
        )
    elif metric == "adopted_tools":
        result.update(
            numerator=core["adopted_tools"], value=core["adopted_tools"], sample_size=core["active_users"]
        )
    elif metric == "coverage":
        if direction != "consumer":
            result.update(data_status="not_applicable", reason="仅消费方向统计应用覆盖率")
        else:
            result.update(
                numerator=core["active_users"],
                denominator=employees,
                value=(round(core["active_users"] / employees, 4) if employees else None),
                sample_size=core["active_users"],
                data_status="ok",
                reason=None if employees else "分母为零：期间范围内没有有效在职人员",
            )
    elif metric == "cross_dept_rate":
        if direction != "provider":
            result.update(data_status="not_applicable", reason="仅提供方向统计跨部门复用率")
        else:
            result.update(
                numerator=core["cross_dept_runs"],
                denominator=core["total_runs"],
                value=(
                    round(core["cross_dept_runs"] / core["total_runs"], 4)
                    if core["total_runs"]
                    else None
                ),
                sample_size=core["active_users"],
            )
    elif metric in {"review_count", "rating_avg"}:
        if tool_ids is not None:
            tool_set = tool_ids
        elif direction == "provider":
            tool_set = {
                row.id
                for row in db.scalars(
                    select(Tool).where(Tool.org_id == org_id, Tool.owner_dept_id.in_(scope_ids))
                ).all()
            }
        else:
            tool_set = set()
        count, total = metrics.review_aggregate(db, tool_set)
        if direction == "consumer" and tool_ids is None:
            member_ids = (
                select(Membership.person_id)
                .where(
                    Membership.org_id == org_id,
                    Membership.is_primary.is_(True),
                    Membership.department_id.in_(scope_ids),
                    Membership.valid_from <= end,
                    or_(
                        Membership.valid_to.is_(None),
                        Membership.valid_to > start,
                    ),
                )
                .distinct()
            )
            row = db.execute(
                select(
                    func.count(Review.id),
                    func.coalesce(func.sum(Review.score), 0),
                ).where(
                    Review.org_id == org_id,
                    Review.state == "ACTIVE",
                    Review.person_id.in_(member_ids),
                )
            ).one()
            count, total = int(row[0] or 0), int(row[1] or 0)
        if metric == "review_count":
            result.update(numerator=count, value=count, sample_size=count)
        else:
            if count < settings.low_sample_threshold:
                result.update(
                    sample_size=count,
                    data_status="suppressed",
                    reason=f"有效评价少于 {settings.low_sample_threshold} 人，隐藏均分",
                )
            else:
                result.update(
                    numerator=total,
                    denominator=count,
                    value=round(total / count, 2),
                    sample_size=count,
                )
    elif metric == "contribution":
        if direction != "provider":
            result.update(
                data_status="not_applicable",
                reason="内部应用方向不统计贡献分",
            )
        else:
            total = metrics_sql.score_total(
                db, org_id=org_id, start=start, end=end, department_ids=scope_ids, tool_ids=tool_ids
            )
            contributor_stmt = select(func.count(func.distinct(ScoreEntry.person_id))).where(
                ScoreEntry.org_id == org_id,
                ScoreEntry.occurred_at >= start,
                ScoreEntry.occurred_at < end,
                ScoreEntry.department_id.in_(scope_ids),
            )
            if tool_ids is not None:
                contributor_stmt = contributor_stmt.where(ScoreEntry.tool_id.in_(tool_ids))
            contributors = int(db.scalar(contributor_stmt) or 0) if scope_ids else 0
            result.update(
                numerator=total,
                value=total,
                sample_size=contributors,
            )
    elif metric == "per_capita":
        if direction != "provider":
            result.update(
                data_status="not_applicable",
                reason="内部应用方向不统计人均贡献",
            )
        else:
            total = metrics_sql.score_total(
                db, org_id=org_id, start=start, end=end, department_ids=scope_ids, tool_ids=tool_ids
            )
            contributor_stmt = select(func.count(func.distinct(ScoreEntry.person_id))).where(
                ScoreEntry.org_id == org_id,
                ScoreEntry.occurred_at >= start,
                ScoreEntry.occurred_at < end,
                ScoreEntry.department_id.in_(scope_ids),
            )
            if tool_ids is not None:
                contributor_stmt = contributor_stmt.where(ScoreEntry.tool_id.in_(tool_ids))
            contributors = int(db.scalar(contributor_stmt) or 0) if scope_ids else 0
            result.update(
                numerator=total,
                denominator=employees,
                value=(round(total / employees, 2) if employees else None),
                sample_size=contributors,
                reason=None if employees else "分母为零：期间范围内没有有效在职人员",
            )
    elif metric == "downloads":
        result.update(
            numerator=core["downloads"], value=core["downloads"], sample_size=core["downloaders"]
        )
    elif metric == "downloaders":
        result.update(numerator=core["downloaders"], value=core["downloaders"], sample_size=core["downloaders"])
    elif metric == "first_releases":
        rows = db.scalars(
            select(Tool).where(
                Tool.org_id == org_id,
                Tool.first_listed_at.is_not(None),
                Tool.first_listed_at >= start,
                Tool.first_listed_at < end,
            )
        ).all()
        count = 0
        for tool in rows:
            owner = score.owner_at(db, tool, tool.first_listed_at)
            if owner in scope_ids:
                count += 1
        result.update(numerator=count, value=count, sample_size=count)
    return result


@router.get("/statistics")
def get_statistics(
    request: Request,
    metric: str,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    direction: str = Query("provider", pattern="^(provider|consumer)$"),
    group_by: str | None = None,
    department_id: str | None = None,
    tool_id: str | None = None,
    version_id: str | None = None,
    domain_id: str | None = None,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "statistics.read", assignment_id=_require_header(request)
    )
    if metric not in METRIC_DEFINITIONS:
        raise invalid(
            "未知指标。",
            [{"path": "metric", "message": "请选择已定义的指标"}],
        )
    if group_by and group_by not in GROUP_BY:
        raise invalid("不支持的分组方式。", [{"path": "group_by", "message": "可选 department/domain/tool/day"}])
    try:
        start, end = period_bounds(from_, to, settings.time_zone, default_days=7)
    except ValueError as exc:
        raise invalid(str(exc)) from exc

    departments = orgtree.all_departments(db, person.org_id)
    scope_ids = access.assignment_scope_departments(db, assignment, departments)
    scope_kind = assignment.scope_kind
    scope_id = assignment.scope_id
    if department_id:
        department = db.get(Department, department_id)
        if department is None or department.org_id != person.org_id:
            raise invalid("部门不存在。")
        if not access.assignment_covers_department(db, assignment, department.id, departments):
            raise ApiError(403, "OUT_OF_SCOPE", "该部门不在当前任职范围内。")
        scope_ids = orgtree.subtree_ids(departments, department.id)
        scope_kind, scope_id = "DEPARTMENT", department.id
    if not scope_ids and assignment.scope_kind == "SELF":
        scope_ids = {row.id for row in departments if row.id == scope_id}

    tool_filter: set[str] | None = None
    if domain_id:
        tool_filter = {
            row.id
            for row in db.scalars(
                select(Tool).where(Tool.org_id == person.org_id, Tool.domain_id == domain_id)
            ).all()
        }
    if tool_id:
        tool_filter = ({tool_id} if tool_filter is None else tool_filter & {tool_id})
    version_filter_id: str | None = None
    if version_id:
        version = db.get(ToolVersion, version_id)
        if version is None:
            raise invalid("版本不存在。")
        if tool_filter is not None and version.tool_id not in tool_filter:
            raise invalid("版本与工具筛选不一致。")
        tool_filter = {version.tool_id}
        version_filter_id = version.id

    cache_key = (
        "statistics",
        person.id,
        assignment.id,
        metric,
        direction,
        from_,
        to,
        group_by,
        department_id,
        tool_id,
        version_id,
        domain_id,
    )
    cached_payload = cache_get(request.app, cache_key)
    if cached_payload is not None:
        return cached_payload

    summary = _measure(
        db,
        org_id=person.org_id,
        scope_ids=scope_ids,
        direction=direction,
        start=start,
        end=end,
        metric=metric,
        tool_ids=tool_filter,
        version_id=version_filter_id,
        settings=settings,
    )
    rows = []
    if group_by:
        if group_by == "department":
            for department in departments:
                if department.status != "ACTIVE" or department.parent_id is None:
                    continue
                if department.id not in scope_ids:
                    continue
                measured = _measure(
                    db,
                    org_id=person.org_id,
                    scope_ids={department.id},
                    direction=direction,
                    start=start,
                    end=end,
                    metric=metric,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    settings=settings,
                )
                rows.append({"department": brief_department(department), **measured})
        elif group_by == "domain":
            domains = {
                row.id: row
                for row in db.scalars(
                    select(Domain).where(Domain.org_id == person.org_id)
                ).all()
            }
            tools = db.scalars(
                select(Tool).where(
                    Tool.org_id == person.org_id,
                    Tool.owner_dept_id.in_(scope_ids),
                )
            ).all()
            by_domain: dict[str, set[str]] = {}
            for tool in tools:
                if tool_filter is not None and tool.id not in tool_filter:
                    continue
                by_domain.setdefault(tool.domain_id or "__none__", set()).add(tool.id)
            for domain_key, ids in by_domain.items():
                domain = domains.get(domain_key)
                measured = _measure(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    direction=direction,
                    start=start,
                    end=end,
                    metric=metric,
                    tool_ids=ids,
                    version_id=version_filter_id,
                    settings=settings,
                )
                rows.append(
                    {
                        "domain": {
                            "id": domain.id,
                            "display_name": domain.display_name,
                        }
                        if domain
                        else {"id": None, "display_name": "未分类"},
                        **measured,
                    }
                )
        elif group_by == "tool":
            tools = db.scalars(
                select(Tool).where(
                    Tool.org_id == person.org_id, Tool.owner_dept_id.in_(scope_ids)
                )
            ).all()
            for tool in tools:
                if tool_filter is not None and tool.id not in tool_filter:
                    continue
                measured = _measure(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    direction=direction,
                    start=start,
                    end=end,
                    metric=metric,
                    tool_ids={tool.id},
                    version_id=version_filter_id,
                    settings=settings,
                )
                rows.append(
                    {
                        "tool": {"id": tool.id, "name": tool.name, "kind": tool.kind},
                        **measured,
                    }
                )
        else:  # day
            from datetime import timedelta

            cursor = local(start, settings.time_zone).date()
            last = local(end, settings.time_zone).date()
            while cursor < last:
                day_start_value = day_start(cursor, settings.time_zone)
                day_end = day_start_value + timedelta(days=1)
                measured = _measure(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    direction=direction,
                    start=day_start_value,
                    end=day_end,
                    metric=metric,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    settings=settings,
                )
                rows.append({"date": cursor.isoformat(), **measured})
                cursor += timedelta(days=1)

    definition = METRIC_DEFINITIONS[metric]
    payload = {
        "metric": metric,
        "label": definition["label"],
        "definition": definition["definition"],
        "source": definition["source"],
        "deduplication": definition["deduplication"],
        "from": iso(start, settings.time_zone),
        "to": iso(end, settings.time_zone),
        "time_zone": settings.time_zone,
        "as_of": iso(now_utc(), settings.time_zone),
        "scope": {
            "kind": scope_kind,
            "id": scope_id,
            "label": (
                "全组织"
                if scope_kind == "ROOT"
                else brief_department(db.get(Department, scope_id))["name"]
                if db.get(Department, scope_id)
                else "本人"
            ),
        },
        "direction": direction,
        "rule_version": "v1",
        "data_status": summary["data_status"],
        **summary,
        "rows": rows,
    }
    cache_set(request.app, cache_key, payload, settings.cache_ttl_seconds)
    return payload
