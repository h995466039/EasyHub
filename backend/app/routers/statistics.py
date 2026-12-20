"""Metric explanation endpoint.

Returns numerator, denominator, sample size and data quality so every number
can be explained. Unsupported measurements are ``not_connected`` rather than a
fake zero, and low-sample ratings hide their components.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import or_, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import METRIC_DEFINITIONS
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, invalid
from ..models import (
    AppRequestLog,
    Application,
    ApplicationGrant,
    Department,
    Domain,
    Person,
    Review,
    ReviewRevision,
    ScoreEntry,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..serializers import brief_department
from ..services import access, metrics, metrics_scope, metrics_sql, orgtree, score
from ..services.cache import cache_cleanup, cache_get, cache_set
from ..timeutil import day_start, iso, local, now_utc, report_period_bounds

router = APIRouter(tags=["statistics"])

GROUP_BY = {"department", "domain", "tool", "day", "flow"}
FACT_METRICS = {
    "effective_runs",
    "active_users",
    "adopted_tools",
    "coverage",
    "cross_dept_rate",
    "downloads",
    "downloaders",
    "link_opens",
    "automation_runs",
}
REVIEW_METRICS = {"review_count", "rating_avg"}
SCORE_METRICS = {"contribution", "per_capita"}
APP_METRICS = {"app_requests", "success_rate", "p95_ms"}
PERSONAL_ONLY_METRICS = {"favorites", "reviews_given", "active_days"}
MONITOR_METRICS = {
    "stats_delay_minutes": "尚未接入统计投影延迟采集",
    "queue_depth": "尚未接入队列监控",
    "service_status": "尚未接入服务健康检查",
}
AUTOMATION_METRIC_DEFINITION = {
    "label": "自动化运行次数",
    "definition": "核准应用无人值守执行任务的次数，不计入人工使用、覆盖、人工榜或积分。",
    "source": "授权接入方回传的 AUTOMATION_RUN 事实。",
    "deduplication": "按跨来源 execution_id 去重，并与人工事件分开统计。",
}
TREND_METRICS = set(METRIC_DEFINITIONS) | {"automation_runs"}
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
}


def _trend_meta(metric_id: str) -> dict:
    definition = METRIC_DEFINITIONS.get(metric_id, AUTOMATION_METRIC_DEFINITION)
    return {
        "key": metric_id,
        "label": definition["label"],
        "unit": TREND_METRIC_UNITS.get(metric_id, ""),
        "basis": "period",
        "source": definition.get("source"),
        "deduplication": definition.get("deduplication"),
    }


def _domain_key(value: str | None) -> str:
    return value or "__none__"


def _fact_domain_key(db: OrmSession, fact: UsageFact) -> str:
    return _domain_key(metrics_scope.tool_domain_id(db, fact))


def _review_domain_key(db: OrmSession, review: Review | _ReviewState) -> str:
    if not review.version_id:
        return "__none__"
    version = db.get(ToolVersion, review.version_id)
    return _domain_key(version.domain_id if version is not None else None)


@dataclass(frozen=True)
class _ReviewState:
    review_id: str
    tool_id: str
    person_id: str
    version_id: str | None
    score: int
    state: str
    changed_at: datetime


def _score_domain_key(db: OrmSession, entry: ScoreEntry) -> str:
    return _domain_key(
        metrics_scope.tool_domain_at(db, entry.tool_id, entry.occurred_at)
    )


def _first_release_domain_keys(
    db: OrmSession, tools: list[Tool]
) -> dict[str, str]:
    versions = metrics.first_release_versions(db, tools)
    return {
        tool.id: _domain_key(
            version.domain_id if version is not None else tool.domain_id
        )
        for tool in tools
        for version in (versions.get(tool.id),)
    }


def _tracked_tools(
    db: OrmSession,
    *,
    org_id: str,
    scope_ids: set[str] | None,
    tool_ids: set[str] | None = None,
    domain_filter: str | None = None,
) -> list[Tool]:
    if scope_ids is not None and not scope_ids:
        return []
    if tool_ids is not None and not tool_ids:
        return []
    stmt = select(Tool).where(Tool.org_id == org_id)
    if scope_ids is not None:
        stmt = stmt.where(Tool.owner_dept_id.in_(scope_ids))
    if tool_ids is not None:
        stmt = stmt.where(Tool.id.in_(tool_ids))
    rows = list(db.scalars(stmt.order_by(Tool.name, Tool.id)).all())
    if domain_filter is not None:
        rows = [
            tool
            for tool in rows
            if _domain_key(tool.domain_id) == domain_filter
        ]
    return rows


def _eligible_facts(
    db: OrmSession,
    *,
    org_id: str,
    metric: str,
    scope_ids: set[str] | None,
    direction: str,
    start,
    end,
    tool_ids: set[str] | None,
    version_id: str | None,
    domain_filter: str | None = None,
) -> list[UsageFact]:
    if metric in {"downloads", "downloaders"}:
        wanted_type = metrics.DOWNLOAD
    elif metric == "link_opens":
        wanted_type = metrics.LINK
    elif metric == "automation_runs":
        wanted_type = metrics.AUTOMATION
    else:
        wanted_type = metrics.HUMAN
    accepted_only = wanted_type in {metrics.HUMAN, metrics.AUTOMATION}
    rows = metrics_sql.filtered_facts(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=(
            None if domain_filter == "__none__" else domain_filter
        ),
        fact_type=wanted_type,
        accepted_only=accepted_only,
    )
    if domain_filter == "__none__":
        domains = metrics_scope.tool_domain_ids(db, rows)
        rows = [
            row
            for row in rows
            if _domain_key(domains.get(row.id)) == "__none__"
        ]
    return rows


def _eligible_reviews(
    db: OrmSession,
    *,
    org_id: str,
    scope_ids: set[str] | None,
    direction: str,
    tool_ids: set[str] | None,
    version_id: str | None,
    domain_filter: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[_ReviewState]:
    stmt = select(Review).where(Review.org_id == org_id)
    if tool_ids is not None:
        if not tool_ids:
            return []
        stmt = stmt.where(Review.tool_id.in_(tool_ids))
    reviews = list(db.scalars(stmt).all())
    if not reviews:
        return []
    review_ids = [row.id for row in reviews]
    revisions = list(
        db.scalars(
            select(ReviewRevision)
            .where(ReviewRevision.review_id.in_(review_ids))
            .order_by(
                ReviewRevision.review_id,
                ReviewRevision.created_at,
                ReviewRevision.id,
            )
        ).all()
    )
    revisions_by_review: dict[str, list[ReviewRevision]] = {}
    for revision in revisions:
        revisions_by_review.setdefault(revision.review_id, []).append(revision)
    result: list[_ReviewState] = []
    for review in reviews:
        history = revisions_by_review.get(review.id, [])
        if start is None and end is None:
            if review.state != "ACTIVE":
                continue
            effective = _ReviewState(
                review_id=review.id,
                tool_id=review.tool_id,
                person_id=review.person_id,
                version_id=review.version_id,
                score=review.score,
                state=review.state,
                changed_at=review.updated_at,
            )
        else:
            period_start = start or datetime.min.replace(tzinfo=None)
            period_end = end or datetime.max.replace(tzinfo=None)
            states: list[_ReviewState] = []
            if history:
                states = [
                    _ReviewState(
                        review_id=review.id,
                        tool_id=review.tool_id,
                        person_id=review.person_id,
                        version_id=item.version_id,
                        score=item.score,
                        state=item.state,
                        changed_at=item.created_at,
                    )
                    for item in history
                ]
            else:
                states = [
                    _ReviewState(
                        review_id=review.id,
                        tool_id=review.tool_id,
                        person_id=review.person_id,
                        version_id=review.version_id,
                        score=review.score,
                        state=review.state,
                        changed_at=review.updated_at,
                    )
                ]
            effective: _ReviewState | None = None
            rating_anchor: datetime | None = None
            rating_changed_in_period = False
            previous_key: tuple[str, int, str | None] | None = None
            for item in states:
                rating_key = (item.state, item.score, item.version_id)
                is_rating_change = (
                    previous_key is None or rating_key != previous_key
                )
                if is_rating_change:
                    rating_anchor = item.changed_at
                if item.changed_at < period_end:
                    if is_rating_change and item.changed_at >= period_start:
                        rating_changed_in_period = True
                    effective = _ReviewState(
                        review_id=item.review_id,
                        tool_id=item.tool_id,
                        person_id=item.person_id,
                        version_id=item.version_id,
                        score=item.score,
                        state=item.state,
                        changed_at=rating_anchor or item.changed_at,
                    )
                previous_key = rating_key
            if (
                effective is None
                or effective.state != "ACTIVE"
                or not rating_changed_in_period
            ):
                continue
        if version_id and effective.version_id != version_id:
            continue
        if (
            domain_filter is not None
            and _review_domain_key(db, effective) != _domain_key(domain_filter)
        ):
            continue
        tool = db.get(Tool, effective.tool_id)
        if tool is None or tool.org_id != org_id:
            continue
        if scope_ids is not None:
            if direction == "provider":
                if score.owner_at(db, tool, effective.changed_at) not in scope_ids:
                    continue
            else:
                membership = access.active_membership(
                    db, effective.person_id, effective.changed_at, org_id
                )
                if (
                    membership is None
                    or membership.department_id not in scope_ids
                ):
                    continue
        result.append(effective)
    return result


def _first_release_tools(
    db: OrmSession,
    *,
    org_id: str,
    start,
    end,
    scope_ids: set[str] | None,
    tool_ids: set[str] | None,
    version_id: str | None,
    domain_filter: str | None = None,
) -> list[Tool]:
    if tool_ids is not None and not tool_ids:
        return []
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
        return []
    versions = (
        metrics.first_release_versions(db, tools)
        if version_id or domain_filter is not None
        else {}
    )
    if version_id:
        tools = [
            tool
            for tool in tools
            if getattr(versions.get(tool.id), "id", None) == version_id
        ]
    if domain_filter is not None:
        wanted_domain = _domain_key(domain_filter)
        tools = [
            tool
            for tool in tools
            if _domain_key(
                versions[tool.id].domain_id
                if versions.get(tool.id) is not None
                else tool.domain_id
            )
            == wanted_domain
        ]
    if scope_ids is not None:
        if not scope_ids or not tools:
            return []
        owners = metrics.first_listing_owner_depts(db, tools)
        tools = [tool for tool in tools if owners[tool.id] in scope_ids]
    return tools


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
    domain_filter: str | None = None,
    facts_override: list[UsageFact] | None = None,
    reviews_override: list[Review | _ReviewState] | None = None,
    score_override: list[ScoreEntry] | None = None,
    first_release_tools_override: list[Tool] | None = None,
    application_id: str | None = None,
    core_override: dict | None = None,
    settings: Settings,
) -> dict:
    if metric in FACT_METRICS:
        core_facts = facts_override
        if core_override is not None:
            core = core_override
        else:
            if core_facts is None:
                core = metrics_sql.core_counts(
                    db,
                    org_id=org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    direction=direction,
                    tool_ids=tool_ids,
                    version_id=version_id,
                    domain_id=domain_filter,
                )
            else:
                core = metrics.core_counts(
                    db,
                    org_id=org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    direction=direction,
                    tool_ids=tool_ids,
                    version_id=version_id,
                    facts=core_facts,
                )
    else:
        core = {
            "effective_runs": 0,
            "active_users": 0,
            "adopted_tools": 0,
            "cross_dept_runs": 0,
            "total_runs": 0,
            "downloads": 0,
            "downloaders": 0,
            "link_opens": 0,
            "automation_runs": 0,
        }
    employees = (
        metrics_sql.employee_count(
            db, org_id=org_id, scope_ids=scope_ids, start=start, end=end
        )
        if metric in {"coverage", "per_capita"}
        else 0
    )
    result = {
        "numerator": None,
        "denominator": None,
        "value": None,
        "sample_size": None,
        "data_status": "ok",
        "reason": None,
    }

    if metric in MONITOR_METRICS:
        result.update(
            data_status="not_connected",
            reason=MONITOR_METRICS[metric],
        )
        return result
    if metric == "tracked_tools":
        tools = _tracked_tools(
            db,
            org_id=org_id,
            scope_ids=scope_ids,
            tool_ids=tool_ids,
            domain_filter=domain_filter,
        )
        count = len(tools)
        result.update(
            numerator=count,
            value=count,
            sample_size=count,
        )
        return result

    if metric in APP_METRICS:
        import math

        if direction != "consumer":
            result.update(
                data_status="not_applicable",
                reason="应用指标仅适用于消费方向",
            )
            return result
        # Application metrics cover granted applications in the authorized
        # management scope. A newly registered PENDING app is not connected.
        now = now_utc()
        app_stmt = select(Application).where(
            Application.org_id == org_id,
            Application.status == "ACTIVE",
            or_(
                Application.valid_to.is_(None),
                Application.valid_to > now,
            ),
        )
        if application_id:
            app_stmt = app_stmt.where(Application.id == application_id)
        else:
            app_stmt = app_stmt.where(Application.department_id.in_(scope_ids))
        scoped_app_ids = (
            {row.id for row in db.scalars(app_stmt).all()}
            if scope_ids or application_id
            else set()
        )
        app_ids = {
            row
            for row in db.scalars(
                select(ApplicationGrant.app_id).where(
                    ApplicationGrant.org_id == org_id,
                    ApplicationGrant.app_id.in_(scoped_app_ids),
                    ApplicationGrant.status == "ACTIVE",
                    or_(
                        ApplicationGrant.valid_to.is_(None),
                        ApplicationGrant.valid_to > now,
                    ),
                )
            ).all()
        } if scoped_app_ids else set()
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
                reason="当前范围没有有效授权的接入应用",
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
        if direction != "consumer":
            result.update(
                data_status="not_applicable",
                reason="采用工具数仅适用于消费方",
            )
        else:
            result.update(
                numerator=core["adopted_tools"],
                value=core["adopted_tools"],
                sample_size=core["active_users"],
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
    elif metric in REVIEW_METRICS:
        reviews = (
            reviews_override
            if reviews_override is not None
            else _eligible_reviews(
                db,
                org_id=org_id,
                scope_ids=scope_ids,
                direction=direction,
                tool_ids=tool_ids,
                version_id=version_id,
                domain_filter=domain_filter,
                start=start,
                end=end,
            )
        )
        count = len(reviews)
        total = sum(int(row.score or 0) for row in reviews)
        if metric == "review_count":
            result.update(numerator=count, value=count, sample_size=count)
        else:
            if count < settings.low_sample_threshold:
                result.update(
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
            entries = score_override if score_override is not None else (
                metrics_scope.score_entries_for_scope(
                    db,
                    org_id=org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_ids,
                )
            )
            if score_override is None and domain_filter is not None:
                wanted_domain = _domain_key(domain_filter)
                entries = [
                    entry
                    for entry in entries
                    if _score_domain_key(db, entry) == wanted_domain
                ]
            total = sum(int(entry.delta or 0) for entry in entries)
            contributors = len({entry.person_id for entry in entries})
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
            entries = score_override if score_override is not None else (
                metrics_scope.score_entries_for_scope(
                    db,
                    org_id=org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_ids,
                )
            )
            if score_override is None and domain_filter is not None:
                wanted_domain = _domain_key(domain_filter)
                entries = [
                    entry
                    for entry in entries
                    if _score_domain_key(db, entry) == wanted_domain
                ]
            total = sum(int(entry.delta or 0) for entry in entries)
            contributors = len({entry.person_id for entry in entries})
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
    elif metric == "link_opens":
        result.update(
            numerator=core["link_opens"],
            value=core["link_opens"],
            sample_size=core["link_opens"],
        )
    elif metric == "automation_runs":
        result.update(
            numerator=core["automation_runs"],
            value=core["automation_runs"],
            sample_size=core["automation_runs"],
        )
    elif metric == "first_releases":
        if direction != "provider":
            result.update(
                data_status="not_applicable",
                reason="内部应用方向不统计首次上架",
            )
        else:
            tools = (
                first_release_tools_override
                if first_release_tools_override is not None
                else _first_release_tools(
                    db,
                    org_id=org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_ids,
                    version_id=version_id,
                    domain_filter=domain_filter,
                )
            )
            count = len(tools)
            result.update(numerator=count, value=count, sample_size=count)
    return result


def _usage_facts(
    db: OrmSession,
    *,
    org_id: str,
    start,
    end,
    scope_ids: set[str] | None,
    direction: str,
    tool_ids: set[str] | None,
    version_id: str | None,
    domain_filter: str | None = None,
) -> list:
    rows = metrics.facts_between(db, org_id, start, end)
    terms = metrics_scope.scope_terms(db, org_id, scope_ids)
    rows = [
        row for row in rows
        if row.type == metrics.HUMAN and row.status == "accepted"
        and metrics_scope.fact_in_scope(
            row, scope_ids, direction, terms=terms
        )
    ]
    if tool_ids is not None:
        rows = [row for row in rows if row.tool_id in tool_ids]
    if version_id:
        rows = [row for row in rows if row.version_id == version_id]
    if domain_filter is not None:
        wanted_domain = _domain_key(domain_filter)
        rows = [
            row for row in rows if _fact_domain_key(db, row) == wanted_domain
        ]
    return rows


def _group_tool_ids(
    db: OrmSession,
    *,
    org_id: str,
    metric: str,
    direction: str,
    start,
    end,
    scope_ids: set[str],
    tool_ids: set[str] | None,
    version_id: str | None,
) -> set[str]:
    terms = metrics_scope.scope_terms(db, org_id, scope_ids)
    if metric in {"downloads", "downloaders", "link_opens"}:
        wanted_type = "LINK_OPEN" if metric == "link_opens" else metrics.DOWNLOAD
        rows = [
            row
            for row in metrics.facts_between(db, org_id, start, end)
            if row.type == wanted_type
            and (version_id is None or row.version_id == version_id)
            and metrics_scope.fact_in_scope(
                row, scope_ids, direction, terms=terms
            )
            and (tool_ids is None or row.tool_id in tool_ids)
        ]
        return {row.tool_id for row in rows}
    if metric == "automation_runs":
        rows = [
            row
            for row in metrics.facts_between(db, org_id, start, end)
            if row.type == metrics.AUTOMATION
            and row.status == "accepted"
            and (version_id is None or row.version_id == version_id)
            and metrics_scope.fact_in_scope(
                row, scope_ids, direction, terms=terms
            )
            and (tool_ids is None or row.tool_id in tool_ids)
        ]
        return {row.tool_id for row in rows}
    if metric in {"contribution", "per_capita"}:
        if direction != "provider":
            return set()
        return {
            entry.tool_id
            for entry in metrics_scope.score_entries_for_scope(
                db,
                org_id=org_id,
                start=start,
                end=end,
                scope_ids=scope_ids,
                tool_ids=tool_ids,
            )
        }
    if metric in {"review_count", "rating_avg"}:
        return {
            review.tool_id
            for review in _eligible_reviews(
                db,
                org_id=org_id,
                scope_ids=scope_ids,
                direction=direction,
                tool_ids=tool_ids,
                version_id=version_id,
                start=start,
                end=end,
            )
        }
    if metric == "first_releases":
        if direction != "provider":
            return set()
        return {
            tool.id
            for tool in _first_release_tools(
                db,
                org_id=org_id,
                start=start,
                end=end,
                scope_ids=scope_ids,
                tool_ids=tool_ids,
                version_id=version_id,
            )
        }
    if metric.startswith("app_"):
        return set()
    facts = _usage_facts(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        tool_ids=tool_ids,
        version_id=version_id,
    )
    return {fact.tool_id for fact in facts}


@router.get("/statistics")
@cache_cleanup
def get_statistics(
    request: Request,
    metric: str,
    trend_metric: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    period_mode: str = Query(
        "period",
        pattern="^(period|natural_week|natural_month|natural_quarter|natural_year|custom)$",
    ),
    direction: str = Query("provider", pattern="^(provider|consumer)$"),
    group_by: str | None = None,
    department_id: str | None = None,
    tool_id: str | None = None,
    version_id: str | None = None,
    domain_id: str | None = None,
    flow_only: bool = Query(False, alias="flow_only"),
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    scope_context = getattr(request.state, "mcp_scope_context", None)
    is_app_scope = bool(scope_context and scope_context.get("resource") == "statistics")
    if is_app_scope:
        assignment = scope_context["assignment"]
        precomputed_scope_ids = set(scope_context.get("scope_ids") or [])
        precomputed_tool_ids = set(scope_context.get("tool_ids") or [])
    else:
        assignment = access.require_permission(
            db, person, "statistics.read", assignment_id=_require_header(request)
        )
        precomputed_scope_ids = None
        precomputed_tool_ids = None
    if metric not in METRIC_DEFINITIONS and metric != "automation_runs":
        raise invalid(
            "未知指标。",
            [{"path": "metric", "message": "请选择已定义的指标"}],
        )
    if metric in PERSONAL_ONLY_METRICS:
        raise invalid(
            "该指标仅适用于个人驾驶舱，不支持管理统计。",
            [{"path": "metric", "message": "请选择组织、部门或应用统计指标"}],
        )
    trend_metric_key = (trend_metric or metric).strip()
    if trend_metric_key not in TREND_METRICS:
        raise invalid(
            "未知趋势指标。",
            [{"path": "trend_metric", "message": "请选择已定义的趋势指标"}],
        )
    if trend_metric_key in PERSONAL_ONLY_METRICS:
        raise invalid(
            "该趋势指标仅适用于个人驾驶舱，不支持管理统计。",
            [{"path": "trend_metric", "message": "请选择组织、部门或应用统计指标"}],
        )
    if group_by and group_by not in GROUP_BY:
        raise invalid("不支持的分组方式。", [{"path": "group_by", "message": "可选 department/domain/tool/day/flow"}])
    if metric == "tracked_tools" and group_by in {"day", "flow"}:
        raise invalid(
            "纳管工具为当前快照，不支持按日或流向分组。",
            [{"path": "group_by", "message": "请选择 department/domain/tool 或不分组"}],
        )
    if flow_only and group_by != "flow":
        raise invalid(
            "flow_only 仅适用于 group_by=flow。",
            [{"path": "flow_only", "message": "请选择按流向分组或移除该参数"}],
        )
    if metric in APP_METRICS:
        if tool_id or version_id or domain_id:
            raise invalid(
                "应用指标不支持工具、版本或领域筛选。",
                [{"path": "metric", "message": "请移除 tool_id/version_id/domain_id"}],
            )
        if group_by not in {None, "department", "day"}:
            raise invalid(
                "应用指标只支持按部门或按日分组。",
                [{"path": "group_by", "message": "请选择 department、day 或不分组"}],
            )
    if group_by == "flow" and metric not in {"effective_runs", "active_users"}:
        raise invalid(
            "流向分组只支持有效使用指标。",
            [{"path": "metric", "message": "请选择 effective_runs 或 active_users"}],
        )
    try:
        start, end = report_period_bounds(
            period_mode,
            from_,
            to,
            settings.time_zone,
            default_days=7,
        )
    except ValueError as exc:
        raise invalid(str(exc)) from exc

    departments = orgtree.all_departments(db, person.org_id)
    if is_app_scope:
        scope_ids = set(precomputed_scope_ids or set())
        scope_kind = "APPLICATION"
        scope_id = assignment.scope_id
    else:
        scope_ids = access.assignment_scope_departments(db, assignment, departments)
        scope_kind = assignment.scope_kind
        scope_id = assignment.scope_id
    assignment_scope_ids = set(scope_ids)
    if department_id:
        department = db.get(Department, department_id)
        if department is None or department.org_id != person.org_id:
            raise invalid("部门不存在。")
        if is_app_scope:
            if department.id not in scope_ids:
                raise ApiError(403, "OUT_OF_SCOPE", "该部门不在当前应用授权范围内。")
        elif not access.assignment_covers_department(db, assignment, department.id, departments):
            raise ApiError(403, "OUT_OF_SCOPE", "该部门不在当前任职范围内。")
        scope_ids = (
            orgtree.subtree_ids(departments, department.id)
            & assignment_scope_ids
        )
        scope_kind, scope_id = "DEPARTMENT", department.id
    if not scope_ids and assignment.scope_kind == "SELF":
        scope_ids = {row.id for row in departments if row.id == scope_id}

    domain_filter_key: str | None = None
    if domain_id:
        domain = db.get(Domain, domain_id)
        if domain is None or domain.org_id != person.org_id:
            raise invalid(
                "领域不存在。",
                [{"path": "domain_id", "message": "请选择本组织的有效领域"}],
            )
        domain_filter_key = _domain_key(domain.id)

    tool_filter: set[str] | None = None
    selected_tool: Tool | None = None
    selected_version: ToolVersion | None = None
    if tool_id:
        selected_tool = db.get(Tool, tool_id)
        if selected_tool is None or selected_tool.org_id != person.org_id:
            raise invalid(
                "工具不存在。",
                [{"path": "tool_id", "message": "请选择本组织的工具"}],
            )
        if is_app_scope and tool_id not in (precomputed_tool_ids or set()):
            raise ApiError(403, "OUT_OF_SCOPE", "该工具不在当前应用授权范围内。")
        tool_filter = {tool_id}

    version_filter_id: str | None = None
    if version_id:
        version = db.get(ToolVersion, version_id)
        version_tool = db.get(Tool, version.tool_id) if version is not None else None
        if version is None or version_tool is None or version_tool.org_id != person.org_id:
            raise invalid("版本不存在。")
        selected_version = version
        if tool_id and version.tool_id != tool_id:
            raise invalid("版本与工具筛选不一致。")
        if is_app_scope and version.tool_id not in (precomputed_tool_ids or set()):
            raise ApiError(403, "OUT_OF_SCOPE", "该版本不在当前应用授权范围内。")
        tool_filter = {version.tool_id}
        version_filter_id = version.id

    if is_app_scope:
        app_tools = set(precomputed_tool_ids or set())
        tool_filter = app_tools if tool_filter is None else tool_filter & app_tools

    if domain_filter_key is not None:
        if metric in FACT_METRICS:
            wanted_type = (
                metrics.DOWNLOAD
                if metric in {"downloads", "downloaders"}
                else metrics.LINK
                if metric == "link_opens"
                else metrics.AUTOMATION
                if metric == "automation_runs"
                else metrics.HUMAN
            )
            domain_candidates = {
                tool_id
                for tool_id in metrics_sql.fact_tool_ids(
                    db,
                    org_id=person.org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    direction=direction,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    domain_id=domain_filter_key,
                    fact_type=wanted_type,
                    accepted_only=wanted_type
                    in {metrics.HUMAN, metrics.AUTOMATION},
                )
                if tool_id
            }
        elif metric in REVIEW_METRICS:
            domain_candidates = {
                row.tool_id
                for row in _eligible_reviews(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    direction=direction,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    domain_filter=domain_filter_key,
                    start=start,
                    end=end,
                )
            }
        elif metric in SCORE_METRICS:
            domain_candidates = {
                entry.tool_id
                for entry in metrics_scope.score_entries_for_scope(
                    db,
                    org_id=person.org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                )
                if _score_domain_key(db, entry) == domain_filter_key
            }
        elif metric == "first_releases":
            domain_candidates = {
                tool.id
                for tool in _first_release_tools(
                    db,
                    org_id=person.org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    domain_filter=domain_filter_key,
                )
            }
        elif metric == "tracked_tools":
            domain_candidates = {
                tool.id
                for tool in _tracked_tools(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                    domain_filter=domain_filter_key,
                )
            }
        else:
            domain_candidates = set()
        if (
            selected_tool is not None
            and selected_tool.domain_id != domain_id
            and selected_tool.id not in domain_candidates
        ):
            raise invalid(
                "工具与领域筛选不一致。",
                [{"path": "domain_id", "message": "所选工具不属于该领域"}],
            )
        if (
            selected_version is not None
            and selected_version.domain_id != domain_id
            and selected_version.tool_id not in domain_candidates
        ):
            raise invalid(
                "版本与领域筛选不一致。",
                [{"path": "domain_id", "message": "所选版本不属于该领域"}],
            )
        tool_filter = (
            domain_candidates
            if tool_filter is None
            else tool_filter & domain_candidates
        )

    app_scope_id = assignment.scope_id if is_app_scope else None
    scoped_application_department_id: str | None = None
    if app_scope_id and metric in APP_METRICS:
        scoped_application = db.get(Application, app_scope_id)
        if scoped_application is not None:
            scoped_application_department_id = scoped_application.department_id
    cache_key = (
        "statistics",
        person.id,
        assignment.id,
        metric,
        trend_metric_key,
        direction,
        from_,
        to,
        period_mode,
        group_by,
        department_id,
        tool_id,
        version_id,
        domain_id,
        flow_only,
        tuple(sorted(scope_ids)),
        tuple(sorted(precomputed_tool_ids or [])),
        tuple(sorted(tool_filter or [])) if is_app_scope else None,
    )
    statistics_cache_ttl = (
        settings.statistics_cache_ttl_seconds
        if settings.cache_ttl_seconds > 0
        else 0
    )
    cached_payload = (
        cache_get(request.app, cache_key) if statistics_cache_ttl > 0 else None
    )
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
        domain_filter=domain_filter_key,
        application_id=app_scope_id,
        settings=settings,
    )
    rows = []
    if group_by:
        if group_by == "department":
            row_departments = []
            for department in departments:
                if department.status != "ACTIVE":
                    continue
                if department.parent_id is None and not (
                    app_scope_id
                    and metric in APP_METRICS
                    and department.id == scoped_application_department_id
                ):
                    continue
                if department.id not in scope_ids:
                    continue
                if (
                    app_scope_id
                    and metric in APP_METRICS
                    and department.id != scoped_application_department_id
                ):
                    continue
                row_departments.append(department)
            batch_cores: dict[str, dict] | None = None
            if metric in FACT_METRICS:
                terms = metrics_scope.scope_terms(
                    db, person.org_id, scope_ids
                )
                if terms is None or not terms.exact_ids:
                    batch_cores = metrics_sql.department_core_counts(
                        db,
                        org_id=person.org_id,
                        start=start,
                        end=end,
                        row_department_ids={
                            department.id for department in row_departments
                        },
                        direction=direction,
                        tool_ids=tool_filter,
                        version_id=version_filter_id,
                        domain_id=domain_filter_key,
                    )
            for department in row_departments:
                row_scope_ids = (
                    orgtree.subtree_ids(departments, department.id) & scope_ids
                )
                measured = _measure(
                    db,
                    org_id=person.org_id,
                    scope_ids=row_scope_ids,
                    direction=direction,
                    start=start,
                    end=end,
                    metric=metric,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    domain_filter=domain_filter_key,
                    application_id=app_scope_id,
                    core_override=(
                        batch_cores.get(department.id)
                        if batch_cores is not None
                        else None
                    ),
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
            buckets: dict[str, list] = {}
            if metric == "tracked_tools":
                for tool in _tracked_tools(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                ):
                    buckets.setdefault(
                        _domain_key(tool.domain_id), []
                    ).append(tool.id)
                override_kind = "tracked_tools"
            elif metric in FACT_METRICS:
                eligible_facts = _eligible_facts(
                    db,
                    org_id=person.org_id,
                    metric=metric,
                    scope_ids=scope_ids,
                    direction=direction,
                    start=start,
                    end=end,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                )
                fact_domains = metrics_scope.tool_domain_ids(
                    db, eligible_facts
                )
                for fact in eligible_facts:
                    buckets.setdefault(
                        _domain_key(fact_domains.get(fact.id)), []
                    ).append(fact)
                override_kind = "facts_override"
            elif metric in REVIEW_METRICS:
                for review in _eligible_reviews(
                    db,
                    org_id=person.org_id,
                    scope_ids=scope_ids,
                    direction=direction,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                    start=start,
                    end=end,
                ):
                    buckets.setdefault(_review_domain_key(db, review), []).append(
                        review
                    )
                override_kind = "reviews_override"
            elif metric in SCORE_METRICS:
                for entry in metrics_scope.score_entries_for_scope(
                    db,
                    org_id=person.org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                ):
                    buckets.setdefault(_score_domain_key(db, entry), []).append(
                        entry
                    )
                override_kind = "score_override"
            elif metric == "first_releases":
                release_tools = _first_release_tools(
                    db,
                    org_id=person.org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                )
                release_domains = _first_release_domain_keys(db, release_tools)
                for tool in release_tools:
                    buckets.setdefault(release_domains[tool.id], []).append(tool)
                override_kind = "first_release_tools_override"
            else:
                override_kind = ""

            domain_items = [
                item
                for item in buckets.items()
                if domain_filter_key is None or item[0] == domain_filter_key
            ]
            domain_items.sort(
                key=lambda item: (
                    1 if item[0] == "__none__" else 0,
                    domains[item[0]].sort_order if item[0] in domains else 999,
                    item[0],
                )
            )
            for domain_key, bucket in domain_items:
                domain = domains.get(domain_key)
                if override_kind == "tracked_tools":
                    measured = _measure(
                        db,
                        org_id=person.org_id,
                        scope_ids=scope_ids,
                        direction=direction,
                        start=start,
                        end=end,
                        metric=metric,
                        tool_ids=set(bucket),
                        version_id=version_filter_id,
                        application_id=app_scope_id,
                        settings=settings,
                    )
                else:
                    measured = _measure(
                        db,
                        org_id=person.org_id,
                        scope_ids=scope_ids,
                        direction=direction,
                        start=start,
                        end=end,
                        metric=metric,
                        tool_ids=tool_filter,
                        version_id=version_filter_id,
                        **({override_kind: bucket} if override_kind else {}),
                        application_id=app_scope_id,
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
            if metric == "tracked_tools":
                candidate_ids = {
                    tool.id
                    for tool in _tracked_tools(
                        db,
                        org_id=person.org_id,
                        scope_ids=scope_ids,
                        tool_ids=tool_filter,
                        domain_filter=domain_filter_key,
                    )
                }
            else:
                candidate_ids = _group_tool_ids(
                    db,
                    org_id=person.org_id,
                    metric=metric,
                    direction=direction,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    tool_ids=tool_filter,
                    version_id=version_filter_id,
                )
            tools = list(
                db.scalars(
                    select(Tool)
                    .where(
                        Tool.org_id == person.org_id,
                        Tool.id.in_(candidate_ids),
                    )
                    .order_by(Tool.name, Tool.id)
                ).all()
            ) if candidate_ids else []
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
                    domain_filter=domain_filter_key,
                    application_id=app_scope_id,
                    settings=settings,
                )
                rows.append(
                    {
                        "tool": {"id": tool.id, "name": tool.name, "kind": tool.kind},
                        **measured,
                    }
                )
        elif group_by == "flow":
            facts = _usage_facts(
                db, org_id=person.org_id, start=start, end=end,
                scope_ids=scope_ids, direction=direction,
                tool_ids=tool_filter, version_id=version_filter_id,
                domain_filter=domain_filter_key,
            )
            groups: dict[tuple[str, str], list] = {}
            included_facts = []
            for fact in facts:
                if not fact.provider_dept_id or not fact.consumer_dept_id:
                    continue
                is_cross = fact.provider_dept_id != fact.consumer_dept_id
                if flow_only and not is_cross:
                    continue
                included_facts.append(fact)
                groups.setdefault(
                    (fact.provider_dept_id, fact.consumer_dept_id), []
                ).append(fact)
            departments_by_id = {row.id: row for row in departments}
            for (provider_id, consumer_id), flow_facts in sorted(
                groups.items(), key=lambda item: item[0]
            ):
                sample = len({row.person_id for row in flow_facts if row.person_id})
                suppressed = sample < settings.low_sample_threshold
                value = len(flow_facts) if metric == "effective_runs" else sample
                rows.append({
                    "provider_department": brief_department(departments_by_id.get(provider_id)),
                    "consumer_department": brief_department(departments_by_id.get(consumer_id)),
                    "value": None if suppressed else value,
                    "active_users": None if suppressed else sample,
                    "data_status": "suppressed" if suppressed else "ok",
                    "sample_size": None if suppressed else sample,
                    "cross_department": provider_id != consumer_id,
                })
            flow_users = {row.person_id for row in included_facts if row.person_id}
            total_sample = len(flow_users)
            any_group_suppressed = any(
                row["data_status"] == "suppressed" for row in rows
            )
            flow_suppressed = bool(included_facts) and (
                total_sample < settings.low_sample_threshold
                or any_group_suppressed
            )
            total_value = (
                len(included_facts) if metric == "effective_runs" else total_sample
            )
            summary = {
                "numerator": None if flow_suppressed else total_value,
                "denominator": None,
                "value": None if flow_suppressed else total_value,
                "sample_size": None if flow_suppressed else total_sample,
                "data_status": "suppressed" if flow_suppressed else "ok",
                "reason": (
                    "存在低样本流向分组，已同步隐藏合计以避免反推"
                    if flow_suppressed
                    else None
                ),
            }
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
                    domain_filter=domain_filter_key,
                    application_id=app_scope_id,
                    settings=settings,
                )
                rows.append({"date": cursor.isoformat(), **measured})
                cursor += timedelta(days=1)

    definition = METRIC_DEFINITIONS.get(metric, AUTOMATION_METRIC_DEFINITION)
    suppressed_rows = [
        row for row in rows if row.get("data_status") == "suppressed"
    ]
    if group_by and suppressed_rows and summary.get("data_status") != "suppressed":
        summary = {
            "numerator": None,
            "denominator": None,
            "value": None,
            "sample_size": None,
            "data_status": "suppressed",
            "reason": "存在低样本分组，已同步隐藏合计以避免反推",
        }
    if not rows:
        breakdown_status = "complete"
    elif len(suppressed_rows) == len(rows):
        breakdown_status = "suppressed"
    elif suppressed_rows:
        breakdown_status = "partial"
    else:
        breakdown_status = "complete"
    if (
        group_by == "department"
        and app_scope_id
        and metric in APP_METRICS
        and summary.get("data_status") == "ok"
        and scoped_application_department_id not in scope_ids
    ):
        breakdown_status = "partial"
    payload = {
        "metric": metric,
        "trend_metric": trend_metric_key,
        "trend_meta": _trend_meta(trend_metric_key),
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
                else (scope_context.get("label") if is_app_scope else None)
                or "应用授权范围"
                if scope_kind == "APPLICATION"
                else brief_department(db.get(Department, scope_id))["name"]
                if db.get(Department, scope_id)
                else "本人"
            ),
        },
        "direction": direction,
        "rule_version": "v1",
        "population": "managed_history",
        "period_mode": period_mode,
        "breakdown_status": breakdown_status,
        "data_status": summary["data_status"],
        "flow_only": bool(flow_only),
        "flow_note": (
            (
                "仅跨部门流向：只含提供方与消费方直接部门不同的有效使用，"
                "不可与包含部门内使用的总有效使用直接比较。"
                if flow_only
                else "包含部门内使用与跨部门流向，按 cross_department 区分；"
                "不得将全部流向直接等同于跨部门流向。"
            )
            if group_by == "flow"
            else None
        ),
        **summary,
        "rows": rows,
    }
    if statistics_cache_ttl > 0:
        cache_set(request.app, cache_key, payload, statistics_cache_ttl)
    return payload
