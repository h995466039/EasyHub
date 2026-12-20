"""Dashboard templates.

Every template returns the same report header so that the frontend can switch
views without changing the time basis. ``X-Assignment-Id`` is mandatory and is
resolved against ``/me/views``; aggregates never grant download access.
"""

from __future__ import annotations

import math
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import METRIC_DEFINITIONS
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, invalid
from ..models import (
    AppRequestLog,
    Application,
    ApplicationGrant,
    Approval,
    Department,
    Domain,
    Favorite,
    Membership,
    Person,
    Review,
    ReviewRevision,
    ScoreEntry,
    Tool,
    ToolVersion,
    Transfer,
    UsageConflict,
    UsageFact,
)
from ..serializers import brief_department, brief_person
from ..services import access, metrics, metrics_scope, metrics_sql, orgtree, recent, score, toolstats
from ..services.cache import cached
from ..timeutil import (
    iso,
    local,
    now_utc,
    previous_period,
    report_period_bounds,
)

router = APIRouter(tags=["dashboards"])

STATISTICS_DRILL_METRICS = {
    "effective_runs",
    "active_users",
    "adopted_tools",
    "coverage",
    "cross_dept_rate",
    "review_count",
    "rating_avg",
    "contribution",
    "per_capita",
    "downloads",
    "downloaders",
    "link_opens",
    "first_releases",
    "app_requests",
    "success_rate",
    "p95_ms",
    "automation_runs",
    "tracked_tools",
}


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


def _validate_dashboard_filters(
    db: OrmSession,
    person: Person,
    template_key: str,
    *,
    tool_id: str | None,
    version_id: str | None,
    domain_id: str | None,
) -> dict | None:
    if template_key == "creator":
        if domain_id:
            raise invalid(
                "创作者驾驶舱不支持领域筛选。",
                [{"path": "domain_id", "message": "请移除 domain_id"}],
            )
        return None
    if template_key not in {"department", "organization"}:
        if tool_id or version_id or domain_id:
            raise invalid(
                "当前工作台不支持工具、版本或领域筛选。",
                [
                    {
                        "path": next(
                            name
                            for name, value in (
                                ("tool_id", tool_id),
                                ("version_id", version_id),
                                ("domain_id", domain_id),
                            )
                            if value
                        ),
                        "message": "请移除该筛选参数",
                    }
                ],
            )
        return None
    if not (tool_id or version_id or domain_id):
        return None

    selected_tool: Tool | None = None
    if tool_id:
        selected_tool = db.get(Tool, tool_id)
        if selected_tool is None or selected_tool.org_id != person.org_id:
            raise invalid(
                "工具不存在。",
                [{"path": "tool_id", "message": "请选择本组织的工具"}],
            )

    selected_version: ToolVersion | None = None
    if version_id:
        selected_version = db.get(ToolVersion, version_id)
        version_tool = (
            db.get(Tool, selected_version.tool_id)
            if selected_version is not None
            else None
        )
        if (
            selected_version is None
            or version_tool is None
            or version_tool.org_id != person.org_id
        ):
            raise invalid(
                "版本不存在。",
                [{"path": "version_id", "message": "请选择本组织的版本"}],
            )
        if tool_id and selected_version.tool_id != tool_id:
            raise invalid(
                "版本与工具筛选不一致。",
                [{"path": "version_id", "message": "所选版本不属于该工具"}],
            )

    if domain_id:
        domain = db.get(Domain, domain_id)
        if domain is None or domain.org_id != person.org_id:
            raise invalid(
                "领域不存在。",
                [{"path": "domain_id", "message": "请选择本组织的有效领域"}],
            )
        if (
            selected_tool is not None
            and selected_tool.domain_id != domain_id
            and (
                selected_version is None
                or selected_version.domain_id != domain_id
            )
        ):
            raise invalid(
                "工具与领域筛选不一致。",
                [{"path": "domain_id", "message": "所选工具不属于该领域"}],
            )
        if (
            selected_version is not None
            and selected_version.domain_id != domain_id
            and (
                selected_tool is None
                or selected_tool.domain_id != domain_id
            )
        ):
            raise invalid(
                "版本与领域筛选不一致。",
                [{"path": "domain_id", "message": "所选版本不属于该领域"}],
            )

    tool_ids = {tool_id} if tool_id else None
    if selected_version is not None:
        tool_ids = {selected_version.tool_id}
    requested = {
        key: value
        for key, value in (
            ("tool_id", tool_id),
            ("version_id", version_id),
            ("domain_id", domain_id),
        )
        if value
    }
    return {
        "tool_ids": tool_ids,
        "version_id": version_id,
        "domain_id": domain_id,
        "requested": requested,
    }


def _fact_matches_filters(
    db: OrmSession,
    fact: UsageFact,
    filters: dict | None,
) -> bool:
    if not filters:
        return True
    if filters["tool_ids"] is not None and fact.tool_id not in filters["tool_ids"]:
        return False
    if filters["version_id"] and fact.version_id != filters["version_id"]:
        return False
    if (
        filters["domain_id"]
        and metrics_scope.tool_domain_id(db, fact) != filters["domain_id"]
    ):
        return False
    return True


def _filtered_facts(
    db: OrmSession,
    *,
    org_id: str,
    start,
    end,
    filters: dict | None,
) -> list[UsageFact]:
    if not filters:
        return metrics.facts_between(db, org_id, start, end)
    return metrics_sql.filtered_facts(
        db,
        org_id=org_id,
        start=start,
        end=end,
        tool_ids=filters["tool_ids"],
        version_id=filters["version_id"],
        domain_id=filters["domain_id"],
    )


def _filtered_score_entries(
    db: OrmSession,
    *,
    org_id: str,
    start,
    end,
    scope_ids: set[str] | None,
    filters: dict | None,
    person_id: str | None = None,
) -> list[ScoreEntry]:
    rows = metrics_scope.score_entries_for_scope(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        person_id=person_id,
        tool_ids=filters["tool_ids"] if filters else None,
    )
    if filters and filters["domain_id"]:
        domains = metrics_scope.tool_domains_at(
            db, [(row.tool_id, row.occurred_at) for row in rows]
        )
        rows = [
            row
            for row, domain in zip(rows, domains)
            if domain == filters["domain_id"]
        ]
    return rows


def _filtered_first_release_count(
    db: OrmSession,
    *,
    org_id: str,
    start,
    end,
    scope_ids: set[str] | None,
    filters: dict | None,
) -> int:
    if not filters:
        return metrics.first_release_count(
            db,
            org_id=org_id,
            start=start,
            end=end,
            scope_ids=scope_ids,
        )
    stmt = select(Tool).where(
        Tool.org_id == org_id,
        Tool.first_listed_at.is_not(None),
        Tool.first_listed_at >= start,
        Tool.first_listed_at < end,
    )
    if filters["tool_ids"] is not None:
        if not filters["tool_ids"]:
            return 0
        stmt = stmt.where(Tool.id.in_(filters["tool_ids"]))
    rows = list(db.scalars(stmt).all())
    if not rows:
        return 0
    versions = (
        metrics.first_release_versions(db, rows)
        if filters["version_id"] or filters["domain_id"]
        else {}
    )
    if filters["version_id"]:
        rows = [
            tool
            for tool in rows
            if getattr(versions.get(tool.id), "id", None)
            == filters["version_id"]
        ]
    if filters["domain_id"]:
        rows = [
            tool
            for tool in rows
            if (
                versions[tool.id].domain_id
                if versions.get(tool.id) is not None
                else tool.domain_id
            )
            == filters["domain_id"]
        ]
    if scope_ids is not None:
        if not scope_ids or not rows:
            return 0
        owners = metrics.first_listing_owner_depts(db, rows)
        rows = [tool for tool in rows if owners[tool.id] in scope_ids]
    return len(rows)


def _attach_drill_targets(
    payload: dict,
    *,
    template_key: str,
    filters: dict | None,
    can_statistics: bool,
) -> None:
    targets: dict[str, dict] = {}
    if template_key in {"department", "organization"} and can_statistics:
        requested_filters = filters["requested"] if filters else {}
        for metric in payload.get("metrics", []):
            key = metric.get("key")
            if (
                key not in STATISTICS_DRILL_METRICS
                or metric.get("data_status") in {"not_connected", "not_applicable"}
            ):
                continue
            if key in {"contribution", "per_capita", "tracked_tools"}:
                group_by = "department"
            elif key in {"app_requests", "success_rate", "p95_ms"}:
                group_by = "day"
            else:
                group_by = "tool"
            targets[key] = {
                "view": "statistics",
                "metric": key,
                "group_by": group_by,
                "direction": payload.get("direction"),
                "filters": requested_filters,
                "from": payload.get("from"),
                "to": payload.get("to"),
                "time_zone": payload.get("time_zone"),
                "period_mode": payload.get("period_mode"),
            }
    elif template_key == "personal":
        for metric in payload.get("metrics", []):
            key = metric.get("key")
            if key == "contribution":
                targets[key] = {
                    "view": "me_contributions",
                    "from": payload.get("from"),
                    "to": payload.get("to"),
                    "time_zone": payload.get("time_zone"),
                }
            elif key == "favorites":
                targets[key] = {"view": "workspace", "section": "favorites"}
            elif key == "reviews_given":
                targets[key] = {"view": "workspace", "section": "reviews"}
    elif template_key == "creator":
        for metric in payload.get("metrics", []):
            key = metric.get("key")
            if key == "contribution":
                targets[key] = {
                    "view": "me_contributions",
                    "from": payload.get("from"),
                    "to": payload.get("to"),
                    "time_zone": payload.get("time_zone"),
                }
    for metric in payload.get("metrics", []):
        target = targets.get(metric.get("key"))
        if target is not None:
            metric["drill_target"] = target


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


def _trend_for(
    db: OrmSession,
    *,
    org_id: str,
    start,
    end,
    prev_start,
    prev_end,
    tz: str,
    metric: str,
    scope_ids: set[str] | None = None,
    direction: str | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
    compare: bool,
    filters: dict | None = None,
    score_current: list[ScoreEntry] | None = None,
    score_previous: list[ScoreEntry] | None = None,
) -> list[dict]:
    if filters:
        if metric == "contribution":
            current_entries = (
                score_current
                if score_current is not None
                else _filtered_score_entries(
                    db,
                    org_id=org_id,
                    start=start,
                    end=end,
                    scope_ids=scope_ids,
                    filters=filters,
                    person_id=person_id,
                )
            )
            previous_entries = (
                score_previous
                if score_previous is not None
                else _filtered_score_entries(
                    db,
                    org_id=org_id,
                    start=prev_start,
                    end=prev_end,
                    scope_ids=scope_ids,
                    filters=filters,
                    person_id=person_id,
                )
            )
            current: dict = {}
            previous: dict = {}
            for entry in current_entries:
                day = local(entry.occurred_at, tz).date()
                current[day] = current.get(day, 0) + int(entry.delta or 0)
            for entry in previous_entries:
                day = local(entry.occurred_at, tz).date()
                previous[day] = previous.get(day, 0) + int(entry.delta or 0)
        else:
            current = metrics_sql.trend_counts(
                db,
                org_id=org_id,
                start=start,
                end=end,
                tz=tz,
                scope_ids=scope_ids,
                direction=direction,
                person_id=person_id,
                tool_ids=filters["tool_ids"],
                version_id=filters["version_id"],
                domain_id=filters["domain_id"],
            )
            previous = metrics_sql.trend_counts(
                db,
                org_id=org_id,
                start=prev_start,
                end=prev_end,
                tz=tz,
                scope_ids=scope_ids,
                direction=direction,
                person_id=person_id,
                tool_ids=filters["tool_ids"],
                version_id=filters["version_id"],
                domain_id=filters["domain_id"],
            )
    elif metric == "contribution":
        current = metrics_scope.score_day_map(
            db, org_id=org_id, start=start, end=end, tz=tz,
            scope_ids=scope_ids, person_id=person_id, tool_ids=tool_ids,
        )
        previous = metrics_scope.score_day_map(
            db, org_id=org_id, start=prev_start, end=prev_end, tz=tz,
            scope_ids=scope_ids, person_id=person_id, tool_ids=tool_ids,
        )
    else:
        current = metrics_sql.trend_counts(
            db, org_id=org_id, start=start, end=end, tz=tz,
            scope_ids=scope_ids, direction=direction, person_id=person_id,
            tool_ids=tool_ids, version_id=version_id,
        )
        previous = metrics_sql.trend_counts(
            db, org_id=org_id, start=prev_start, end=prev_end, tz=tz,
            scope_ids=scope_ids, direction=direction, person_id=person_id,
            tool_ids=tool_ids, version_id=version_id,
        )
    return _trend(start, end, prev_start, prev_end, tz, current, previous, compare=compare)


def _trend_meta(metric: str) -> dict:
    if metric == "contribution":
        return {
            "key": "contribution", "label": "贡献积分", "unit": "分",
            "basis": "period", "source": "积分账本", "deduplication": "按账本记录；冲销为反向记录",
        }
    return {
        "key": "effective_runs", "label": "有效使用", "unit": "次",
        "basis": "period", "source": "USE_SUCCEEDED 事实", "deduplication": "按事实 ID 去重",
    }


def _trend_metric_options(metrics_payload: list[dict]) -> list[dict]:
    supported = {"effective_runs", "contribution"}
    return [
        _trend_meta(row["key"])
        for row in metrics_payload
        if row.get("key") in supported
        and row.get("data_status") != "not_applicable"
    ]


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


def _deadline_fields(due_at, tz: str, now) -> dict:
    if due_at is None:
        return {
            "due_at": None,
            "overdue": None,
            "deadline_status": "NO_DEADLINE",
        }
    overdue = due_at < now
    return {
        "due_at": iso(due_at, tz),
        "overdue": overdue,
        "deadline_status": "OVERDUE" if overdue else "OPEN",
    }


def _maintainer_is_valid(db: OrmSession, org_id: str, person_id: str | None) -> bool:
    if not person_id:
        return False
    maintainer = db.get(Person, person_id)
    if (
        maintainer is None
        or maintainer.org_id != org_id
        or maintainer.status != "ACTIVE"
    ):
        return False
    return access.primary_department(db, maintainer) is not None


def _approval_task(
    db: OrmSession,
    person: Person,
    approval: Approval,
    tz: str,
    assignment=None,
    *,
    candidates=None,
    now=None,
) -> dict:
    tool = db.get(Tool, approval.tool_id)
    version = db.get(ToolVersion, approval.version_id) if approval.version_id else None
    actions: list[str] = []
    candidates = (
        access.reviewer_candidates(db, approval)
        if candidates is None
        else candidates
    )
    has_candidates = bool(candidates)
    now = now or now_utc()
    if approval.state == "OPEN":
        if assignment is not None:
            eligible = (
                access.assignment_has_permission(db, assignment, "release.review")
                and access.assignment_covers_department(
                    db, assignment, approval.scope_id
                )
                and any(candidate.id == person.id for _row, candidate in candidates)
            )
            actions = ["approvals.decision"] if eligible else []
        else:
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
    if approval.state == "UNASSIGNED" or (
        approval.state == "OPEN" and not has_candidates
    ):
        title = f"「{version_name}」{version.semver if version else ''} 待分派审核人"
    reviewer_status = (
        "UNASSIGNED"
        if approval.state == "UNASSIGNED"
        else ("READY" if has_candidates else "NO_CANDIDATE")
    )
    deadline = _deadline_fields(approval.due_at, tz, now)
    status_groups = []
    if reviewer_status in {"UNASSIGNED", "NO_CANDIDATE"}:
        status_groups.append("unassigned")
    elif approval.state == "OPEN":
        status_groups.append("pending")
    if deadline["overdue"]:
        status_groups.append("overdue")
    responsible_department = brief_department(
        db.get(Department, approval.scope_id)
    )
    owner_department = (
        brief_department(db.get(Department, tool.owner_dept_id))
        if tool is not None
        else None
    )
    reason = (
        "当前没有符合独立性与权限要求的候选审批人，已留待责任组分派"
        if approval.state == "UNASSIGNED" or not has_candidates
        else (
            None
            if actions
            else f"当前任职不是候选审批人，请转责任组（{approval.scope_label}）处理"
        )
    )
    return {
        "id": approval.id,
        "type": "APPROVAL" if approval.state == "OPEN" else "UNASSIGNED",
        "title": title,
        "summary": f"审核范围：{approval.scope_label}",
        "target_type": "approval",
        "target_id": approval.id,
        "actions": actions,
        "reviewer_status": reviewer_status,
        "responsible_scope": approval.scope_label,
        "responsible_group": approval.scope_label,
        "responsible_department": responsible_department,
        "owner_department": owner_department,
        "reason": reason,
        "state": approval.state,
        "status_groups": status_groups,
        "status_group": status_groups[0] if status_groups else approval.state,
        **deadline,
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
        owner_department = brief_department(
            db.get(Department, tool.owner_dept_id)
        )
        responsible_group = (
            owner_department["name"]
            if owner_department is not None
            else "所属部门未设置"
        )
        tasks.append(
            {
                "id": version.id,
                "type": "RETURNED_VERSION",
                "title": f"「{name}」{version.semver} 已退回",
                "summary": version.returned_reason or "请修改后重新提交",
                "target_type": "version",
                "target_id": version.id,
                "tool_id": tool.id,
                "actions": actions,
                "read_only": not bool(actions),
                "state": version.state,
                "due_at": None,
                "overdue": None,
                "deadline_status": "NO_DEADLINE",
                "status_groups": ["returned"],
                "status_group": "returned",
                "responsible_scope": responsible_group,
                "responsible_group": responsible_group,
                "responsible_department": owner_department,
                "owner_department": owner_department,
                "reason": (
                    None
                    if actions
                    else "仅当前维护人可编辑退回版本；其他人员只读查看"
                ),
            }
        )
    return tasks


def _transfer_task(
    db: OrmSession,
    person: Person,
    assignment,
    transfer: Transfer,
    tz: str,
    approval: Approval | None = None,
    *,
    candidates=None,
    now=None,
) -> dict:
    tool = db.get(Tool, transfer.tool_id)
    from_department = brief_department(db.get(Department, transfer.from_dept_id))
    to_department = brief_department(db.get(Department, transfer.to_dept_id))
    name = tool.name if tool is not None else transfer.tool_id
    now = now or now_utc()
    candidates = candidates or []
    actions: list[str] = []
    reviewer_status = "PENDING_CONFIRM"
    reason = None
    if transfer.state == "PENDING_CONFIRM":
        if (
            person.id == transfer.from_maintainer_id
            and transfer.sender_confirmed_at is None
        ) or (
            person.id == transfer.to_maintainer_id
            and transfer.receiver_confirmed_at is None
        ):
            actions = ["transfers.confirm"]
        else:
            actions = ["transfers.view"]
        reviewer_status = (
            "READY"
            if person.id in {transfer.from_maintainer_id, transfer.to_maintainer_id}
            else "PENDING_CONFIRM"
        )
        title = f"「{name}」归属移交待确认"
    elif transfer.state == "PENDING_APPROVAL":
        eligible = False
        transfer_candidates = (
            candidates
            if candidates
            else (
                access.reviewer_candidates(db, approval)
                if approval is not None and approval.state == "OPEN"
                else []
            )
        )
        if approval is not None and approval.state == "OPEN":
            eligible = (
                access.assignment_has_permission(db, assignment, "release.review")
                and access.assignment_covers_department(
                    db, assignment, approval.scope_id
                )
                and any(
                    candidate.id == person.id
                    for _row, candidate in transfer_candidates
                )
            )
        actions = ["approvals.decision"] if eligible else ["transfers.view"]
        if approval is not None and approval.state == "UNASSIGNED":
            reviewer_status = "UNASSIGNED"
            reason = f"待责任组（{approval.scope_label}）分派审批人"
        elif approval is not None and approval.state == "OPEN" and not transfer_candidates:
            reviewer_status = "NO_CANDIDATE"
            reason = f"当前没有候选审批人，请转责任组（{approval.scope_label}）处理"
        else:
            reviewer_status = (
                "READY" if approval is not None and approval.state == "OPEN" else "PENDING_APPROVAL"
            )
            if approval is not None and approval.state == "OPEN" and not eligible:
                reason = (
                    f"当前任职不是候选审批人，请转责任组"
                    f"（{approval.scope_label}）处理"
                )
        title = f"「{name}」归属移交待审批"
    else:
        actions = ["transfers.view"]
        title = f"「{name}」归属移交已处理"
    deadline = _deadline_fields(
        approval.due_at if approval is not None else None, tz, now
    )
    status_groups = ["transfer"]
    if transfer.state == "PENDING_APPROVAL":
        if reviewer_status in {"UNASSIGNED", "NO_CANDIDATE"}:
            status_groups.append("unassigned")
        else:
            status_groups.append("pending")
    if deadline["overdue"]:
        status_groups.append("overdue")
    responsible_department = (
        brief_department(db.get(Department, approval.scope_id))
        if approval is not None
        else to_department
    )
    responsible_group = (
        approval.scope_label
        if approval is not None
        else (
            f"{from_department['name']} → {to_department['name']}"
            if from_department is not None and to_department is not None
            else "未决交接责任组"
        )
    )
    return {
        "id": transfer.id,
        "type": "TRANSFER",
        "title": title,
        "summary": (
            f"{from_department['name'] if from_department else '—'} → "
            f"{to_department['name'] if to_department else '—'} · "
            f"{transfer.reason or '未填写移交原因'}"
        ),
        "target_type": "transfer",
        "target_id": transfer.id,
        "actions": actions,
        "state": transfer.state,
        "approval_state": approval.state if approval is not None else None,
        "reviewer_status": reviewer_status,
        "reason": reason,
        "status_groups": status_groups,
        "status_group": status_groups[0] if status_groups else transfer.state,
        "responsible_scope": responsible_group,
        "responsible_group": responsible_group,
        "responsible_department": responsible_department,
        "owner_department": from_department,
        **deadline,
        "from_department": from_department,
        "to_department": to_department,
        "from_maintainer": brief_person(db.get(Person, transfer.from_maintainer_id)),
        "to_maintainer": brief_person(db.get(Person, transfer.to_maintainer_id)),
        "approval_id": approval.id if approval is not None else None,
    }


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
    trend_metric: str = "effective_runs",
    population: str = "managed_history",
    period_mode: str = "period",
    breakdown_status: str = "complete",
    primary_metric_keys: list[str] | None = None,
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
        "population": population,
        "period_mode": period_mode,
        "trend_metric": trend_metric,
        "trend_meta": _trend_meta(trend_metric),
        "trend_metric_options": _trend_metric_options(metrics_payload),
        "breakdown_status": breakdown_status,
        "primary_metric_keys": primary_metric_keys or [],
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
    trend_metric: str = "effective_runs",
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
    recent_items, _recent_total = recent.recent_tool_rows(
        db,
        person,
        tz=tz,
        limit=6,
    )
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
        _trend_for(db, org_id=person.org_id, start=start, end=end, prev_start=prev_start, prev_end=prev_end,
                   tz=tz, metric=trend_metric, person_id=person.id, compare=compare),
        metrics.tool_domain_mix(db, list(tools.values()), tool_ids),
        _visible_tool_items(db, person, access.primary_department(db, person), runs_map, tz),
        _returned_tasks(
            db,
            person,
            list(
                set(toolstats.tool_ids_for(db, creator_id=person.id))
                | set(toolstats.tool_ids_for(db, maintainer_id=person.id))
            ),
            tz,
        ),
        trend_metric=trend_metric,
        population="self_ledger",
        primary_metric_keys=["effective_runs", "favorites", "reviews_given", "contribution"],
        recent_tools=recent_items,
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
    tool_id: str | None = None,
    trend_metric: str = "effective_runs",
) -> dict:
    departments = orgtree.all_departments(db, person.org_id)
    viewer_department = access.primary_department(db, person)
    related_tools = list(
        db.scalars(
            select(Tool).where(
                Tool.org_id == person.org_id,
                (Tool.creator_id == person.id) | (Tool.maintainer_id == person.id),
            )
        ).all()
    )
    readable_tools = [
        tool
        for tool in related_tools
        if access.tool_visible(
            db, tool, person, viewer_department, departments
        )
    ]
    readable_ids = {tool.id for tool in readable_tools}
    visible_tool_ids = {
        tool.id
        for tool in db.scalars(
            select(Tool).where(Tool.org_id == person.org_id)
        ).all()
        if access.tool_visible(
            db, tool, person, viewer_department, departments
        )
    }
    versions = db.execute(
        select(ToolVersion, Tool)
        .join(Tool, Tool.id == ToolVersion.tool_id)
        .where(
            Tool.org_id == person.org_id,
            Tool.id.in_(readable_ids),
        )
        .order_by(Tool.name, ToolVersion.created_at.desc())
    ).all() if readable_ids else []
    all_version_rows = [
        {
            "id": version.id,
            "tool_id": tool.id,
            "tool_name": version.name if version.name is not None else tool.name,
            "version_name": version.name if version.name is not None else tool.name,
            "semver": version.semver,
            "state": version.state,
        }
        for version, tool in versions
    ]
    own_tools = list(readable_tools)
    own_ids = set(readable_ids)
    selected_tool_id: str | None = None
    selected_tool = db.get(Tool, tool_id) if tool_id else None
    if tool_id:
        if selected_tool is None or selected_tool.id not in own_ids:
            raise invalid("所选工具不属于当前创作者可见作品。")
        selected_tool_id = selected_tool.id
        own_ids = {selected_tool.id}
        own_tools = [selected_tool]
    if version_id:
        selected = db.get(ToolVersion, version_id)
        if selected is None or selected.tool_id not in readable_ids:
            raise invalid("所选版本不属于当前创作者可见作品。")
        if selected_tool_id and selected.tool_id != selected_tool_id:
            raise invalid("所选版本不属于所选作品。")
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
    feedback_rows = db.execute(
        select(Review, Tool, ToolVersion)
        .join(Tool, Tool.id == Review.tool_id)
        .outerjoin(ToolVersion, ToolVersion.id == Review.version_id)
        .where(
            Review.org_id == person.org_id,
            Review.tool_id.in_(own_ids),
            Review.state == "ACTIVE",
            *([Review.version_id == version_id] if version_id else []),
        )
        .order_by(Review.updated_at.desc(), Review.id.desc())
    ).all() if own_ids else []
    sent_rows = db.execute(
        select(Review, Tool, ToolVersion)
        .join(Tool, Tool.id == Review.tool_id)
        .outerjoin(ToolVersion, ToolVersion.id == Review.version_id)
        .where(
            Review.org_id == person.org_id,
            Review.person_id == person.id,
            Review.state == "ACTIVE",
        )
        .order_by(Review.updated_at.desc(), Review.id.desc())
    ).all()
    sent_rows = [
        row for row in sent_rows if row[1].id in visible_tool_ids
    ]
    review_ids = {review.id for review, _tool, _version in feedback_rows}
    history_by_review: dict[str, list[dict]] = {}
    if review_ids:
        revision_rows = db.scalars(
            select(ReviewRevision)
            .where(ReviewRevision.review_id.in_(review_ids))
            .order_by(ReviewRevision.created_at.desc(), ReviewRevision.id.desc())
        ).all()
        for revision in revision_rows:
            history_by_review.setdefault(revision.review_id, []).append(
                {
                    "id": revision.id,
                    "version_id": revision.version_id,
                    "score": revision.score,
                    "text": revision.text,
                    "state": revision.state,
                    "created_at": iso(revision.created_at, tz),
                }
            )

    def _feedback_item(
        review: Review,
        tool: Tool,
        version: ToolVersion | None,
        *,
        include_history: bool,
    ) -> dict:
        maintainer = db.get(Person, tool.maintainer_id)
        author = db.get(Person, review.person_id)
        can_manage = tool.maintainer_id == person.id
        item = {
            "id": review.id,
            "tool_id": tool.id,
            "tool_name": tool.name,
            "version_id": review.version_id,
            "version_semver": version.semver if version is not None else None,
            "score": review.score,
            "text": review.text,
            "state": review.state,
            "author": brief_person(author),
            "created_at": iso(review.created_at, tz),
            "updated_at": iso(review.updated_at, tz),
            "maintainer": brief_person(maintainer),
            "can_manage": can_manage,
            "read_only": not can_manage,
        }
        if include_history:
            item["history"] = history_by_review.get(review.id, [])
        return item

    received_feedback = [
        _feedback_item(review, tool, version, include_history=True)
        for review, tool, version in feedback_rows
    ]
    sent_feedback = [
        _feedback_item(review, tool, version, include_history=False)
        for review, tool, version in sent_rows
    ]
    feedback_history = [
        {
            "review_id": review.id,
            "tool_id": tool.id,
            "tool_name": tool.name,
            **entry,
        }
        for review, tool, _version in feedback_rows
        for entry in history_by_review.get(review.id, [])
    ]
    tool_contribution = metrics_scope.score_total(
        db, org_id=person.org_id, start=start, end=end, tool_ids=own_ids,
    )
    listed_own_ids = {
        tool.id for tool in own_tools if tool.status == "LISTED"
    }
    tool_current_contribution = metrics_scope.score_total(
        db, org_id=person.org_id, tool_ids=listed_own_ids,
    )
    current_contribution_reason = None
    if selected_tool_id and selected_tool_id not in listed_own_ids:
        current_contribution_reason = (
            "仅统计在架工具当前累计；所选工具当前不在架，因此当前累计为 0"
        )
    elif any(tool.status != "LISTED" for tool in own_tools):
        current_contribution_reason = (
            "仅统计当前在架工具累计；已归档、暂停或未上架工具不计入当前累计"
        )
    breakdown = {}
    for entry in metrics_scope.score_entries_for_scope(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        tool_ids=own_ids,
    ):
        breakdown[entry.reason] = breakdown.get(entry.reason, 0) + int(entry.delta or 0)
    used_ids = set(runs_map)
    connected_tool_ids = set(
        db.scalars(
            select(UsageFact.tool_id)
            .where(
                UsageFact.org_id == person.org_id,
                UsageFact.tool_id.in_(own_ids),
                UsageFact.type == metrics.HUMAN,
                UsageFact.status == "accepted",
            )
            .distinct()
        ).all()
    ) if own_ids else set()
    connected_own_ids = own_ids & connected_tool_ids
    if not own_ids:
        performance_status = "not_applicable"
        performance_reason = "当前账号没有可分析的本人作品"
        performance_runs = None
        performance_users = None
    elif not connected_own_ids:
        performance_status = "not_connected"
        performance_reason = (
            "暂未观察到可验证使用回传，使用次数和人数不按 0 统计"
        )
        performance_runs = None
        performance_users = None
    elif connected_own_ids != own_ids:
        performance_status = "partial"
        performance_reason = (
            "部分所选工具暂未观察到可验证使用回传，合计仅包含已有回传部分"
        )
        performance_runs = current["effective_runs"]
        performance_users = current["active_users"]
    else:
        performance_status = "ok"
        performance_reason = None
        performance_runs = current["effective_runs"]
        performance_users = current["active_users"]

    adoption_version_rows = [
        (version, tool)
        for version, tool in versions
        if tool.id in own_ids
        and (
            version.id == version_id
            if version_id
            else version.state == "APPROVED"
        )
    ]
    adoption_fact_rows = [
        fact
        for fact in metrics.facts_between(db, person.org_id, start, end)
        if fact.tool_id in own_ids
    ] if adoption_version_rows else []
    adoption_version_ids = {version.id for version, _tool in adoption_version_rows}
    adoption_review_counts: dict[str, tuple[int, int]] = {}
    if adoption_version_ids:
        review_rows = db.execute(
            select(
                Review.version_id,
                func.count(Review.id),
                func.sum(Review.score),
            )
            .where(
                Review.org_id == person.org_id,
                Review.version_id.in_(adoption_version_ids),
                Review.state == "ACTIVE",
            )
            .group_by(Review.version_id)
        ).all()
        adoption_review_counts = {
            version_id_key: (int(count or 0), int(total or 0))
            for version_id_key, count, total in review_rows
            if version_id_key
        }
    adoption_rows = []
    for version, tool in adoption_version_rows:
        version_usage = metrics.core_counts(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            tool_ids={tool.id},
            version_id=version.id,
            facts=adoption_fact_rows,
        )
        version_review_count, version_review_sum = adoption_review_counts.get(
            version.id, (0, 0)
        )
        usage_connected = tool.id in connected_tool_ids
        if version.state != "APPROVED":
            adoption_status = "not_applicable"
            adoption_reason = "该版本尚未批准发布，不参与采用分布"
            effective_runs = None
            active_users = None
            downloads = None
            downloaders = None
            link_opens = None
        elif not usage_connected:
            adoption_status = "not_connected"
            adoption_reason = (
                "暂未观察到可验证使用回传，使用次数和人数不按 0 统计"
            )
            effective_runs = None
            active_users = None
            downloads = version_usage["downloads"]
            downloaders = version_usage["downloaders"]
            link_opens = version_usage["link_opens"]
        else:
            adoption_status = "ok"
            adoption_reason = None
            effective_runs = version_usage["effective_runs"]
            active_users = version_usage["active_users"]
            downloads = version_usage["downloads"]
            downloaders = version_usage["downloaders"]
            link_opens = version_usage["link_opens"]
        adoption_rows.append(
            {
                "version_id": version.id,
                "tool_id": tool.id,
                "tool_name": (
                    version.name if version.name is not None else tool.name
                ),
                "semver": version.semver,
                "state": version.state,
                "published_at": iso(version.published_at, tz),
                "is_current": tool.current_version_id == version.id,
                "source_type": version.source_type,
                "effective_runs": effective_runs,
                "active_users": active_users,
                "downloads": downloads,
                "downloaders": downloaders,
                "link_opens": link_opens,
                "review_count": version_review_count,
                "rating_avg": metrics.review_avg(
                    version_review_count, version_review_sum
                ),
                "usage_connected": usage_connected,
                "data_status": adoption_status,
                "reason": adoption_reason,
            }
        )
    adoption_statuses = {row["data_status"] for row in adoption_rows}
    if not adoption_rows:
        adoption_status = "ok"
        adoption_reason = "当前筛选范围内没有可展示的版本"
    elif adoption_statuses == {"not_connected"}:
        adoption_status = "not_connected"
        adoption_reason = (
            "暂未观察到可验证使用回传，不能将版本使用量解释为真实零使用"
        )
    elif adoption_statuses == {"not_applicable"}:
        adoption_status = "not_applicable"
        adoption_reason = "所选版本尚未批准发布，无采用分布"
    elif adoption_statuses - {"ok"}:
        adoption_status = "partial"
        adoption_reason = "部分版本尚未接入回传或尚未批准发布"
    else:
        adoption_status = "ok"
        adoption_reason = None
    adoption = {
        "scope": (
            "version"
            if version_id
            else ("tool" if selected_tool_id else "all_my_tools")
        ),
        "rows": adoption_rows,
        "data_status": adoption_status,
        "reason": adoption_reason,
        "summary": {
            "total_versions": len(adoption_rows),
            "connected_versions": sum(
                1
                for row in adoption_rows
                if row["state"] == "APPROVED" and row["usage_connected"]
            ),
            "not_connected_versions": sum(
                1
                for row in adoption_rows
                if row["state"] == "APPROVED" and not row["usage_connected"]
            ),
        },
    }
    trend_person_id = person.id if trend_metric == "contribution" else None
    trend_tool_ids = None if trend_metric == "contribution" else own_ids
    trend_version_id = None if trend_metric == "contribution" else version_id
    return _base(
        assignment,
        "本人贡献与维护",
        start,
        end,
        tz,
        "provider",
        [
            _metric("listed_tools", "已上架工具", listed, None, "个", "current"),
            _metric(
                "effective_runs",
                "作品有效使用",
                performance_runs,
                previous["effective_runs"] if performance_runs is not None else None,
                "次",
                "period",
                data_status=performance_status,
                reason=performance_reason,
            ),
            _metric(
                "active_users",
                "作品使用人数",
                performance_users,
                previous["active_users"] if performance_users is not None else None,
                "人",
                "period",
                data_status=performance_status,
                reason=performance_reason,
            ),
            _metric("downloads", "作品下载次数", current["downloads"], previous["downloads"], "次", "period"),
            _metric("rating_avg", "作品均分", metrics.review_avg(review_count, review_sum), None, "分", "current"),
            _metric("contribution", "个人积分", contribution, prev_contribution, "分", "period"),
        ],
        _trend_for(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            prev_start=prev_start,
            prev_end=prev_end,
            tz=tz,
            metric=trend_metric,
            person_id=trend_person_id,
            tool_ids=trend_tool_ids,
            version_id=trend_version_id,
            compare=compare,
        ),
        metrics.tool_domain_mix(db, own_tools, used_ids),
        _visible_tool_items(db, person, access.primary_department(db, person), runs_map, tz),
        _returned_tasks(db, person, list(own_ids), tz),
        versions=[
            *all_version_rows
        ],
        selected_version_id=version_id,
        selected_tool_id=selected_tool_id,
        trend_metric=trend_metric,
        population="own_tools",
        primary_metric_keys=["effective_runs", "active_users", "downloads", "rating_avg", "contribution"],
        outcome={
            "performance": {
                "scope": "version" if version_id else "tool_all_versions",
                "downloads": current["downloads"], "downloaders": current["downloaders"],
                "link_opens": current.get("link_opens", 0),
                "effective_runs": performance_runs,
                "active_users": performance_users,
                "value": performance_runs,
                "current_value": performance_runs,
                "usage_connected": bool(connected_own_ids),
                "review_count": review_count, "rating_avg": metrics.review_avg(review_count, review_sum),
                "data_status": performance_status,
                "reason": performance_reason,
            },
            "adoption": adoption,
            "tool_contribution": {
                "scope": "tool_all_versions",
                "basis": "period",
                "value": tool_contribution,
                "current_value": tool_current_contribution,
                "current_basis": "current",
                "current_scope": "listed_tools",
                "current_metric": "contribution",
                "current_data_status": "ok",
                "current_reason": current_contribution_reason,
                "listed_tool_count": len(listed_own_ids),
            },
            "personal_contribution": {
                "scope": "all_my_tools",
                "basis": "period",
                "value": contribution,
                "data_status": "ok",
            },
        },
        feedback={
            "items": received_feedback,
            "received": received_feedback,
            "sent": sent_feedback,
            "history": feedback_history,
            "total": len(received_feedback),
            "received_total": len(received_feedback),
            "sent_total": len(sent_feedback),
        },
        contribution_breakdown=breakdown,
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
    trend_metric: str = "effective_runs",
    filters: dict | None = None,
) -> dict:
    scope_ids = _departments_for(assignment, db)
    label = access.scope_label(db, assignment)
    current_scores: list[ScoreEntry] | None = None
    previous_scores: list[ScoreEntry] | None = None
    if filters and (direction == "provider" or trend_metric == "contribution"):
        current_scores = _filtered_score_entries(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            scope_ids=scope_ids,
            filters=filters,
        )
        previous_scores = _filtered_score_entries(
            db,
            org_id=person.org_id,
            start=prev_start,
            end=prev_end,
            scope_ids=scope_ids,
            filters=filters,
        )
    current = metrics_sql.core_counts(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        tool_ids=filters["tool_ids"] if filters else None,
        version_id=filters["version_id"] if filters else None,
        domain_id=filters["domain_id"] if filters else None,
    )
    previous = metrics_sql.core_counts(
        db,
        org_id=person.org_id,
        start=prev_start,
        end=prev_end,
        scope_ids=scope_ids,
        direction=direction,
        tool_ids=filters["tool_ids"] if filters else None,
        version_id=filters["version_id"] if filters else None,
        domain_id=filters["domain_id"] if filters else None,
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
    if direction == "provider":
        if filters:
            assert current_scores is not None and previous_scores is not None
            contribution = sum(
                int(row.delta or 0)
                for row in current_scores
            )
            prev_contribution = sum(
                int(row.delta or 0)
                for row in previous_scores
            )
        else:
            contribution = metrics_sql.score_total(
                db, org_id=person.org_id, start=start, end=end, department_ids=scope_ids
            )
            prev_contribution = metrics_sql.score_total(
                db, org_id=person.org_id, start=prev_start, end=prev_end, department_ids=scope_ids
            )
    else:
        contribution = 0
        prev_contribution = 0
    per_capita = round(contribution / employees, 2) if employees else None
    prev_per_capita = round(prev_contribution / prev_employees, 2) if prev_employees else None
    if direction == "provider":
        first_releases = _filtered_first_release_count(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            scope_ids=scope_ids,
            filters=filters,
        )
        prev_first_releases = _filtered_first_release_count(
            db,
            org_id=person.org_id,
            start=prev_start,
            end=prev_end,
            scope_ids=scope_ids,
            filters=filters,
        )
    else:
        first_releases = 0
        prev_first_releases = 0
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

    runs_map = metrics_sql.tool_runs(
        db,
        org_id=person.org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        tool_ids=filters["tool_ids"] if filters else None,
        version_id=filters["version_id"] if filters else None,
        domain_id=filters["domain_id"] if filters else None,
    )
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
            _metric(
                "first_releases",
                "首次上架",
                first_releases if direction == "provider" else None,
                prev_first_releases if direction == "provider" else None,
                "个",
                "period",
                data_status="ok" if direction == "provider" else "not_applicable",
                reason="内部应用方向不统计首次上架" if direction != "provider" else None,
            ),
            _metric("active_users", "有效使用人数", current["active_users"], previous["active_users"], "人", "period", numerator=current["active_users"], denominator=employees),
            _metric(
                "adopted_tools",
                "采用工具数",
                current["adopted_tools"] if direction == "consumer" else None,
                previous["adopted_tools"] if direction == "consumer" else None,
                "个",
                "period",
                data_status="ok" if direction == "consumer" else "not_applicable",
                reason=(
                    "仅消费方向统计采用工具数"
                    if direction != "consumer"
                    else None
                ),
            ),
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
        _trend_for(db, org_id=person.org_id, start=start, end=end, prev_start=prev_start, prev_end=prev_end,
                   tz=tz, metric=trend_metric, scope_ids=scope_ids, direction=direction, compare=compare,
                   filters=filters,
                   score_current=current_scores if trend_metric == "contribution" else None,
                   score_previous=previous_scores if trend_metric == "contribution" else None),
        metrics_sql.tool_domain_mix(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            scope_ids=scope_ids,
            direction=direction,
            tool_ids=filters["tool_ids"] if filters else None,
            version_id=filters["version_id"] if filters else None,
            domain_id=filters["domain_id"] if filters else None,
        ),
        _visible_tool_items(db, person, department, runs_map, tz),
        _department_tasks(db, person, assignment, scope_ids, tz),
        employees=employees,
        trend_metric=trend_metric,
        population="managed_history",
        primary_metric_keys=(
            ["effective_runs", "active_users", "adopted_tools", "coverage"]
            if direction == "consumer"
            else ["first_releases", "effective_runs", "cross_dept_rate", "contribution"]
        ),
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
        select(Tool)
        .join(ToolVersion, ToolVersion.tool_id == Tool.id)
        .where(
            Tool.org_id == person.org_id,
            Tool.owner_dept_id.in_(scope_ids),
            ToolVersion.state == "RETURNED",
        )
        .distinct()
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
    trend_metric: str = "effective_runs",
    filters: dict | None = None,
) -> dict:
    scope_ids = _departments_for(assignment, db)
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
        trend_metric=trend_metric,
        filters=filters,
    )
    departments = orgtree.all_departments(db, person.org_id)
    root = orgtree.root_department(departments)
    rows = []
    filtered_facts = (
        _filtered_facts(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            filters=filters,
        )
        if filters
        else None
    )
    all_score_entries: list[ScoreEntry] | None = None
    if root is not None and can_compare and direction == "provider":
        if filters:
            all_score_entries = _filtered_score_entries(
                db,
                org_id=person.org_id,
                start=start,
                end=end,
                scope_ids=scope_ids,
                filters=filters,
            )
        else:
            all_score_entries = metrics_scope.score_entries_for_scope(
                db,
                org_id=person.org_id,
                start=start,
                end=end,
                scope_ids=scope_ids,
            )
    root_children = (
        [
            row
            for row in departments
            if row.parent_id == root.id and row.status == "ACTIVE"
        ]
        if root is not None
        else []
    )
    child_counts = (
        metrics_sql.department_core_counts(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            row_department_ids={child.id for child in root_children},
            direction=direction,
            tool_ids=filters["tool_ids"] if filters else None,
            version_id=filters["version_id"] if filters else None,
            domain_id=filters["domain_id"] if filters else None,
        )
        if root is not None and can_compare and root_children
        else {}
    )
    if root is not None and can_compare:
        for child in root_children:
            subtree = orgtree.subtree_ids(departments, child.id)
            counts = child_counts.get(child.id, metrics_sql._empty())
            employees = metrics_sql.employee_count(
                db, org_id=person.org_id, scope_ids=subtree, start=start, end=end
            )
            if direction == "provider":
                assert all_score_entries is not None
                terms = metrics_scope.scope_terms(
                    db, person.org_id, subtree
                )
                child_entries = [
                    entry
                    for entry in all_score_entries
                    if metrics_scope.score_in_scope(
                        entry, subtree, terms=terms
                    )
                ]
                contribution = sum(
                    int(entry.delta or 0) for entry in child_entries
                )
                sample = len({entry.person_id for entry in child_entries})
            else:
                contribution = 0
                sample = counts["active_users"]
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
    # Management flow is intentionally a fact view, not a tool-owner view.
    # This keeps cross-department adoption visible even when the adopted tool
    # is owned by another branch.  Low-sample groups do not leak counts.
    scope_ids = _departments_for(assignment, db)
    scope = metrics_scope.scope_terms(db, person.org_id, scope_ids)
    flow_source_facts = (
        filtered_facts
        if filtered_facts is not None
        else _filtered_facts(
            db,
            org_id=person.org_id,
            start=start,
            end=end,
            filters=filters,
        )
    )
    assert flow_source_facts is not None
    facts = [
        row
        for row in flow_source_facts
        if row.type == metrics.HUMAN and row.status == "accepted"
        and metrics_scope.fact_in_scope(
            row, scope_ids, direction, terms=scope
        )
        and row.provider_dept_id and row.consumer_dept_id
        and row.provider_dept_id != row.consumer_dept_id
    ]
    flow_groups: dict[tuple[str, str], list] = {}
    for fact in facts:
        flow_groups.setdefault((fact.provider_dept_id, fact.consumer_dept_id), []).append(fact)
    by_dept = {row.id: row for row in departments}
    flow_rows = []
    for (provider_id, consumer_id), flow_facts in sorted(flow_groups.items()):
        users = {row.person_id for row in flow_facts if row.person_id}
        suppressed = len(users) < settings.low_sample_threshold
        flow_rows.append({
            "provider_department": brief_department(by_dept.get(provider_id)),
            "consumer_department": brief_department(by_dept.get(consumer_id)),
            "value": None if suppressed else len(flow_facts),
            "active_users": None if suppressed else len(users),
            "data_status": "suppressed" if suppressed else "ok",
            "sample_size": None if suppressed else len(users),
            "cross_department": True,
            "cross_label": "仅跨部门",
        })
    flow_users = {row.person_id for row in facts if row.person_id}
    flow_suppressed = bool(facts) and (
        len(flow_users) < settings.low_sample_threshold
    )
    any_row_suppressed = any(
        row["data_status"] == "suppressed" for row in flow_rows
    )
    summary_suppressed = flow_suppressed or any_row_suppressed
    flow_statuses = {row["data_status"] for row in flow_rows}
    if not flow_rows:
        flow_breakdown = "complete"
    elif flow_statuses == {"suppressed"}:
        flow_breakdown = "suppressed"
    elif "suppressed" in flow_statuses:
        flow_breakdown = "partial"
    else:
        flow_breakdown = "complete"
    payload["flow"] = {
        "rows": flow_rows,
        "value": None if summary_suppressed else len(facts),
        "active_users": None if summary_suppressed else len(flow_users),
        "data_status": "suppressed" if summary_suppressed else "ok",
        "reason": (
            "部分流向分组因低样本隐藏，组织合计同步隐藏，避免反推"
            if any_row_suppressed
            else ("跨部门流向合计低于样本阈值" if flow_suppressed else None)
        ),
        "breakdown_status": flow_breakdown,
        "direction": direction,
        "label": "仅跨部门流向",
        "cross_department_only": True,
    }
    listed = list(
        db.scalars(
            select(Tool).where(
                Tool.org_id == person.org_id,
                Tool.status == "LISTED",
                Tool.owner_dept_id.in_(scope_ids),
            )
        ).all()
    )
    if filters:
        listed = [
            tool
            for tool in listed
            if (filters["tool_ids"] is None or tool.id in filters["tool_ids"])
            and (
                filters["domain_id"] is None
                or tool.domain_id == filters["domain_id"]
            )
        ]
    department_by_id = {row.id: row for row in departments}
    maintainer_ids = {
        tool.maintainer_id for tool in listed if tool.maintainer_id
    }
    valid_maintainers: set[str] = set()
    if maintainer_ids:
        active_person_ids = set(
            db.scalars(
                select(Person.id).where(
                    Person.id.in_(maintainer_ids),
                    Person.org_id == person.org_id,
                    Person.status == "ACTIVE",
                )
            ).all()
        )
        moment = now_utc()
        if active_person_ids:
            member_person_ids = set(
                db.scalars(
                    select(Membership.person_id)
                    .where(
                        Membership.org_id == person.org_id,
                        Membership.person_id.in_(active_person_ids),
                        Membership.is_primary.is_(True),
                        Membership.valid_from <= moment,
                        or_(
                            Membership.valid_to.is_(None),
                            Membership.valid_to > moment,
                        ),
                        Membership.department_id.in_(department_by_id),
                    )
                    .distinct()
                ).all()
            )
            valid_maintainers = active_person_ids & member_person_ids

    pending_transfers = list(
        db.scalars(
            select(Transfer).where(
                Transfer.org_id == person.org_id,
                Transfer.state.in_(("PENDING_CONFIRM", "PENDING_APPROVAL")),
            )
        ).all()
    )
    pending_transfers = [
        row
        for row in pending_transfers
        if row.from_dept_id in scope_ids or row.to_dept_id in scope_ids
    ]
    pending_tool_ids = {row.tool_id for row in pending_transfers}
    can_read_directory = access.assignment_has_permission(
        db, assignment, "directory.read"
    )
    can_transfer = access.assignment_has_permission(
        db, assignment, "tools.transfer"
    )
    missing_tools = [
        tool for tool in listed if tool.maintainer_id not in valid_maintainers
    ]
    missing_count = len(missing_tools)
    maintenance_tools = []
    if can_read_directory and missing_tools:
        missing_person_ids = {
            tool.maintainer_id
            for tool in missing_tools
            if tool.maintainer_id
        }
        missing_people = (
            {
                row.id: row
                for row in db.scalars(
                    select(Person).where(Person.id.in_(missing_person_ids))
                ).all()
            }
            if missing_person_ids
            else {}
        )
        for tool in missing_tools:
            maintenance_tools.append({
                "tool_id": tool.id,
                "name": tool.name,
                "owner_id": tool.owner_dept_id,
                "owner_department": brief_department(
                    department_by_id.get(tool.owner_dept_id)
                ),
                "status": tool.status,
                "maintainer": brief_person(
                    missing_people.get(tool.maintainer_id)
                    if tool.maintainer_id
                    else None
                ),
                "pending_transfer": tool.id in pending_tool_ids,
                "actions": ["tools.transfer"] if can_transfer else [],
            })
    pending_transfer_items = []
    if can_read_directory:
        for transfer in pending_transfers:
            tool = db.get(Tool, transfer.tool_id)
            actions = ["transfers.view"]
            if transfer.state == "PENDING_CONFIRM" and (
                (
                    person.id == transfer.from_maintainer_id
                    and transfer.sender_confirmed_at is None
                )
                or (
                    person.id == transfer.to_maintainer_id
                    and transfer.receiver_confirmed_at is None
                )
            ):
                actions.append("transfers.confirm")
            pending_transfer_items.append({
                "id": transfer.id,
                "tool_id": transfer.tool_id,
                "tool_name": tool.name if tool is not None else None,
                "state": transfer.state,
                "from_department": brief_department(
                    db.get(Department, transfer.from_dept_id)
                ),
                "to_department": brief_department(
                    db.get(Department, transfer.to_dept_id)
                ),
                "from_maintainer": brief_person(
                    db.get(Person, transfer.from_maintainer_id)
                ),
                "to_maintainer": brief_person(
                    db.get(Person, transfer.to_maintainer_id)
                ),
                "created_at": iso(transfer.created_at, tz),
                "actions": actions,
            })
    payload["maintenance"] = {
        "count": missing_count,
        "items": maintenance_tools if can_read_directory else [],
        "pending_transfers": len(pending_transfers),
        "pending_transfer_items": pending_transfer_items,
        "has_directory_read": can_read_directory,
        "data_status": "ok",
        "reason": (
            "当前任职仅有汇总权，不返回资源名称、编号或正文"
            if missing_count and not can_read_directory
            else (
                "当前任职仅有汇总权，未决移交仅返回计数"
                if pending_transfers and not can_read_directory
                else None
            )
        ),
        "breakdown_status": (
            "partial"
            if (missing_count or pending_transfers) and not can_read_directory
            else "complete"
        ),
    }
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
    ops_status: str = "all",
    deadline: str = "all",
) -> dict:
    scope_ids = _departments_for(assignment, db)
    now = now_utc()
    role_allows_review = access.assignment_has_permission(
        db, assignment, "release.review"
    )
    role_allows_operations = access.assignment_has_permission(
        db, assignment, "ops.department"
    )
    approvals = list(
        db.scalars(
            select(Approval).where(
                Approval.org_id == person.org_id,
                Approval.scope_id.in_(scope_ids),
                Approval.state.in_(("OPEN", "UNASSIGNED")),
                Approval.subject_type != "TRANSFER",
            )
        ).all()
    )
    visible_approvals = []
    approval_candidates: dict[str, list] = {}
    for row in approvals:
        if not access.assignment_covers_department(
            db, assignment, row.scope_id
        ):
            continue
        if row.state == "UNASSIGNED":
            approval_candidates[row.id] = []
            visible_approvals.append(row)
            continue
        if row.state != "OPEN":
            continue
        candidates = access.reviewer_candidates(db, row)
        approval_candidates[row.id] = candidates
        if not candidates:
            if role_allows_review or role_allows_operations:
                visible_approvals.append(row)
            continue
        if role_allows_review and any(
            candidate.id == person.id
            for _assignment, candidate in candidates
        ):
            visible_approvals.append(row)
        elif role_allows_operations:
            visible_approvals.append(row)
    pending = [
        row
        for row in visible_approvals
        if row.state == "OPEN" and approval_candidates.get(row.id)
    ]
    no_candidate_approvals = [
        row
        for row in visible_approvals
        if row.state == "OPEN" and not approval_candidates.get(row.id)
    ]
    unassigned = [
        row for row in visible_approvals if row.state == "UNASSIGNED"
    ]

    pending_transfers = list(
        db.scalars(
            select(Transfer).where(
                Transfer.org_id == person.org_id,
                Transfer.state.in_(("PENDING_CONFIRM", "PENDING_APPROVAL")),
            )
            .order_by(Transfer.created_at.desc(), Transfer.id.desc())
        ).all()
    )
    pending_transfers = [
        row
        for row in pending_transfers
        if access.assignment_covers_department(
            db, assignment, row.from_dept_id
        )
        or access.assignment_covers_department(
            db, assignment, row.to_dept_id
        )
    ]
    transfer_ids = [row.id for row in pending_transfers]
    transfer_approvals = list(
        db.scalars(
            select(Approval).where(
                Approval.org_id == person.org_id,
                Approval.subject_type == "TRANSFER",
                Approval.transfer_id.in_(transfer_ids),
                Approval.state.in_(("OPEN", "UNASSIGNED")),
            )
        ).all()
    ) if transfer_ids else []
    transfer_approval_map = {
        row.transfer_id: row
        for row in transfer_approvals
        if row.transfer_id
    }
    transfer_candidates: dict[str, list] = {}
    for row in transfer_approvals:
        transfer_candidates[row.id] = (
            access.reviewer_candidates(db, row)
            if row.state == "OPEN"
            else []
        )
    unassigned_transfer_approvals = [
        row
        for row in transfer_approvals
        if row.state == "UNASSIGNED"
        or (
            row.state == "OPEN"
            and not transfer_candidates.get(row.id)
        )
    ]
    pending_with_due = [
        *visible_approvals,
        *transfer_approvals,
    ]
    overdue = [
        row
        for row in pending_with_due
        if row.due_at is not None and row.due_at < now
    ]
    dated_count = sum(
        1 for row in pending_with_due if row.due_at is not None
    )
    undated_count = len(pending_with_due) - dated_count
    has_due_dates = dated_count > 0
    overdue_known = has_due_dates
    overdue_data_status = (
        "ok"
        if has_due_dates or not pending_with_due
        else "not_applicable"
    )
    overdue_reason = (
        None
        if has_due_dates or not pending_with_due
        else "未设置受理时限，不能按 0 条逾期统计"
    )
    deadline_tracking = {
        "total": len(pending_with_due),
        "with_deadline": dated_count,
        "without_deadline": undated_count,
        "overdue": (
            len(overdue) if overdue_data_status == "ok" else None
        ),
        "data_status": overdue_data_status,
        "reason": overdue_reason,
    }

    returned_tools = list(
        db.scalars(
            select(Tool).where(
                Tool.org_id == person.org_id, Tool.owner_dept_id.in_(scope_ids)
            )
        ).all()
    )
    listed_tools = sorted(
        (
            tool
            for tool in returned_tools
            if tool.status == "LISTED"
        ),
        key=lambda tool: (tool.name, tool.id),
    )
    missing_tools = [
        tool
        for tool in listed_tools
        if not _maintainer_is_valid(db, person.org_id, tool.maintainer_id)
    ]
    missing_tool_ids = {tool.id for tool in missing_tools}
    can_read_directory = access.assignment_has_permission(
        db, assignment, "directory.read"
    )
    can_transfer = access.assignment_has_permission(
        db, assignment, "tools.transfer"
    )
    all_returned_tasks = _returned_tasks(
        db, person, [tool.id for tool in returned_tools], tz
    )
    returned_tasks = [
        task
        for task in all_returned_tasks
        if can_read_directory or task.get("tool_id") not in missing_tool_ids
    ]
    returned_count = len(all_returned_tasks)
    visible_transfer_rows = [
        row
        for row in pending_transfers
        if can_read_directory or row.tool_id not in missing_tool_ids
    ]
    transfer_tasks = [
        _transfer_task(
            db,
            person,
            assignment,
            row,
            tz,
            transfer_approval_map.get(row.id),
            candidates=transfer_candidates.get(
                transfer_approval_map.get(row.id).id
            ) if transfer_approval_map.get(row.id) is not None else None,
            now=now,
        )
        for row in visible_transfer_rows
    ]
    visible_approval_tasks = [
        row
        for row in visible_approvals
        if can_read_directory or row.tool_id not in missing_tool_ids
    ]
    approval_tasks = [
        _approval_task(
            db,
            person,
            row,
            tz,
            assignment,
            candidates=approval_candidates.get(row.id),
            now=now,
        )
        for row in visible_approval_tasks
    ]
    pending_transfer_by_tool = {
        row.tool_id: row for row in pending_transfers
    }
    missing_tasks = []
    if can_read_directory:
        for tool in missing_tools:
            owner_department = brief_department(
                db.get(Department, tool.owner_dept_id)
            )
            responsible_group = (
                owner_department["name"]
                if owner_department is not None
                else "所属部门未设置"
            )
            pending_transfer = pending_transfer_by_tool.get(tool.id)
            actions = []
            if can_transfer:
                actions.append("tools.transfer")
            if pending_transfer is not None:
                actions.append("transfers.view")
            if pending_transfer is not None:
                summary = (
                    f"所属部门：{responsible_group}；已有未决交接，请优先跟进"
                )
                reason = (
                    None
                    if can_transfer
                    else "当前任职可查看该未决交接，转交操作需具备工具转交权限"
                )
            else:
                summary = (
                    f"所属部门：{responsible_group}；请补充有效维护人并完成交接"
                )
                reason = (
                    None
                    if can_transfer
                    else "当前任职可查看缺岗，但没有转交权限，请责任组处理"
                )
            missing_tasks.append(
                {
                    "id": f"missing-maintainer:{tool.id}",
                    "type": "MISSING_MAINTAINER",
                    "title": f"「{tool.name}」缺少有效维护人",
                    "summary": summary,
                    "target_type": "tool",
                    "target_id": tool.id,
                    "tool_id": tool.id,
                    "actions": actions,
                    "read_only": not bool(actions),
                    "state": tool.status,
                    "missing_maintainer": True,
                    "pending_transfer": pending_transfer is not None,
                    "transfer_id": (
                        pending_transfer.id
                        if pending_transfer is not None
                        else None
                    ),
                    "reviewer_status": "MISSING_MAINTAINER",
                    "responsible_scope": responsible_group,
                    "responsible_group": responsible_group,
                    "responsible_department": owner_department,
                    "owner_department": owner_department,
                    "reason": reason,
                    "status_groups": ["missing_maintainer"],
                    "status_group": "missing_maintainer",
                    "due_at": None,
                    "overdue": None,
                    "deadline_status": "NO_DEADLINE",
                }
            )
    missing_maintainer_data = {
        "count": len(missing_tools),
        "has_directory_read": can_read_directory,
        "data_status": "ok",
        "detail_status": (
            "visible"
            if can_read_directory
            else ("redacted" if missing_tools else "empty")
        ),
        "breakdown_status": (
            "partial"
            if missing_tools and not can_read_directory
            else "complete"
        ),
        "reason": (
            "当前任职仅有汇总权，不返回资源名称、编号或正文"
            if missing_tools and not can_read_directory
            else None
        ),
        "source": "工具目录",
    }
    all_tasks = (
        approval_tasks
        + transfer_tasks
        + returned_tasks
        + missing_tasks
    )

    def _task_matches(task: dict) -> bool:
        if ops_status != "all":
            if ops_status == "overdue":
                if task.get("overdue") is not True:
                    return False
            elif ops_status not in set(task.get("status_groups") or []):
                return False
        if deadline == "overdue":
            if task.get("overdue") is not True:
                return False
        elif deadline == "has_due":
            if task.get("due_at") is None:
                return False
        elif deadline == "no_due":
            if task.get("due_at") is not None:
                return False
        return True

    filtered_tasks = [task for task in all_tasks if _task_matches(task)]
    unassigned_total = (
        len(unassigned)
        + len(no_candidate_approvals)
        + len(unassigned_transfer_approvals)
    )
    tasks = (
        filtered_tasks
    )
    payload = _base(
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
                len(overdue) if overdue_data_status == "ok" else None,
                None,
                "个",
                "current",
                data_status=overdue_data_status,
                reason=overdue_reason,
            ),
            _metric(
                "unassigned_approvals",
                "待分派",
                unassigned_total,
                None,
                "个",
                "current",
            ),
            _metric(
                "pending_transfers",
                "待处理交接",
                len(pending_transfers),
                None,
                "个",
                "current",
            ),
            _metric("returned_versions", "退回待改", returned_count, None, "个", "current"),
            _metric(
                "missing_maintainers",
                "缺岗工具",
                len(missing_tools),
                None,
                "个",
                "current",
                source="工具目录",
            ),
        ],
        [],
        [],
        {"items": [], "next_cursor": None},
        tasks,
        primary_metric_keys=[
            "pending_approvals",
            "unassigned_approvals",
            "pending_transfers",
            "overdue_approvals",
        ],
    )
    payload["operations"] = {
        "pending_approvals": len(pending),
        "unassigned_approvals": unassigned_total,
        "pending_transfers": len(pending_transfers),
        "returned_versions": returned_count,
        "missing_maintainers": len(missing_tools),
        "overdue_known": overdue_known,
        "overdue_count": (
            len(overdue) if overdue_data_status == "ok" else None
        ),
        "deadline_tracking": deadline_tracking,
        "missing_maintainer_data": missing_maintainer_data,
        "filters": {
            "status": ops_status,
            "ops_status": ops_status,
            "deadline": deadline,
            "applied_to_tasks": True,
        },
        "filters_applied_to_tasks": True,
        "total_tasks": len(all_tasks),
        "filtered_tasks": len(filtered_tasks),
    }
    return payload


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
    now = now_utc()
    tracked_tools = int(
        db.scalar(
            select(func.count(Tool.id)).where(
                Tool.org_id == person.org_id,
                Tool.owner_dept_id.in_(scope_ids),
            )
        )
        or 0
    )
    pending_fact_rows = list(
        db.scalars(
            select(UsageFact).where(
                UsageFact.org_id == person.org_id,
                UsageFact.status == "pending_review",
            )
        ).all()
    )
    pending_conflict_rows = list(
        db.scalars(
            select(UsageConflict).where(
                UsageConflict.org_id == person.org_id,
                UsageConflict.status == "pending_review",
            )
        ).all()
    )
    if assignment.scope_kind != "ROOT":
        pending_fact_rows = [
            row
            for row in pending_fact_rows
            if row.provider_dept_id in scope_ids
            or row.consumer_dept_id in scope_ids
            or row.consumer_dept_id is None
        ]
        scoped_conflicts = []
        for conflict in pending_conflict_rows:
            tool = db.get(Tool, conflict.tool_id)
            existing = db.get(UsageFact, conflict.existing_fact_id)
            if (
                (tool is not None and tool.owner_dept_id in scope_ids)
                or (
                    existing is not None
                    and (
                        existing.provider_dept_id in scope_ids
                        or existing.consumer_dept_id in scope_ids
                        or existing.consumer_dept_id is None
                    )
                )
            ):
                scoped_conflicts.append(conflict)
        pending_conflict_rows = scoped_conflicts
    can_audit = access.assignment_has_permission(db, assignment, "audit.read")
    can_resolve = any(
        access.assignment_has_permission(db, assignment, permission)
        for permission in ("ops.platform", "ops.department", "audit.read")
    )
    sampled_at = iso(now, tz)
    app_stmt = select(Application.id).where(
        Application.org_id == person.org_id,
    )
    if assignment.scope_kind != "ROOT":
        app_stmt = app_stmt.where(Application.department_id.in_(scope_ids))
    scoped_app_ids = set(db.scalars(app_stmt).all())
    if scoped_app_ids:
        scoped_app_logs = list(
            db.scalars(
                select(AppRequestLog).where(
                    AppRequestLog.org_id == person.org_id,
                    AppRequestLog.app_id.in_(scoped_app_ids),
                    AppRequestLog.created_at >= start,
                    AppRequestLog.created_at < end,
                )
            ).all()
        )
        distribution_failures = [
            row
            for row in scoped_app_logs
            if row.status_code >= 500
            and (
                "/downloads" in row.path
                or "/link-opens" in row.path
            )
        ]
        distribution_status = "partial"
        distribution_value: int | None = len(distribution_failures)
        distribution_reason = (
            "仅覆盖获准应用的 REST/MCP 分发请求（服务端 5xx）；"
            "网页下载与外链直连日志尚未接入，不能视为全渠道健康结论"
        )
    else:
        distribution_status = "not_connected"
        distribution_value = None
        distribution_reason = (
            "当前范围没有已登记应用，且网页分发日志尚未接入，"
            "无法判断分发异常"
        )
    sources = [
        {
            "key": "stats_delay",
            "label": "统计投影延迟",
            "status": "not_connected",
            "value": None,
            "reason": "尚未接入统计投影延迟采集",
            "sampled_at": None,
        },
        {
            "key": "queue",
            "label": "待处理队列",
            "status": "not_connected",
            "value": None,
            "reason": "尚未接入队列监控",
            "sampled_at": None,
        },
        {
            "key": "service",
            "label": "服务健康检查",
            "status": "not_connected",
            "value": None,
            "reason": "尚未接入服务健康检查",
            "sampled_at": None,
        },
        {
            "key": "distribution_anomalies",
            "label": "分发异常（服务端 5xx）",
            "status": distribution_status,
            "value": distribution_value,
            "reason": distribution_reason,
            "sampled_at": sampled_at if scoped_app_ids else None,
            "source": "应用请求日志（REST/MCP）",
        },
        {
            "key": "usage_exceptions",
            "label": "待核查使用事件",
            "status": "ok",
            "value": len(pending_fact_rows),
            "reason": None,
            "sampled_at": sampled_at,
        },
        {
            "key": "usage_conflicts",
            "label": "待核查执行冲突",
            "status": "ok",
            "value": len(pending_conflict_rows),
            "reason": None,
            "sampled_at": sampled_at,
        },
        {
            "key": "tracked_tools",
            "label": "纳管工具",
            "status": "ok",
            "value": tracked_tools,
            "reason": None,
            "sampled_at": sampled_at,
        },
    ]
    # No monitoring collector is connected in the pilot. Never present fake
    # zero delay/queue or a 100% health ratio.
    payload = _base(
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
            _metric(
                "pending_exceptions",
                "待核查使用事件",
                len(pending_fact_rows),
                None,
                "条",
                "current",
                data_status="ok" if can_resolve else "not_applicable",
                reason=(
                    None
                    if can_resolve
                    else "当前任职没有使用事件核查权限"
                ),
                sampled_at=sampled_at,
            ),
            _metric(
                "pending_conflicts",
                "待核查执行冲突",
                len(pending_conflict_rows),
                None,
                "条",
                "current",
                data_status="ok" if can_resolve else "not_applicable",
                reason=(
                    None
                    if can_resolve
                    else "当前任职没有执行冲突核查权限"
                ),
                sampled_at=sampled_at,
            ),
        ],
        [],
        [],
        {"items": [], "next_cursor": None},
        [],
        population="managed_history",
        primary_metric_keys=[
            "stats_delay_minutes",
            "pending_exceptions",
            "pending_conflicts",
            "tracked_tools",
        ],
        monitoring={
            "status": "not_connected",
            "source": None,
            "sampled_at": None,
            "sources": sources,
        },
        platform={
            "audit_access": can_audit,
            "can_resolve_exceptions": can_resolve,
            "pending_exceptions": len(pending_fact_rows),
            "pending_conflicts": len(pending_conflict_rows),
            "sampled_at": sampled_at,
            "sources": sources,
            "distribution_anomalies": {
                "count": distribution_value,
                "data_status": distribution_status,
                "reason": distribution_reason,
                "sampled_at": sampled_at if scoped_app_ids else None,
                "source": "应用请求日志（REST/MCP）",
                "covered_channels": ["REST", "MCP"] if scoped_app_ids else [],
                "uncovered_channels": ["WEB"],
                "window_from": iso(start, tz),
                "window_to": iso(end, tz),
            },
        },
    )
    return payload


def _p95(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return int(ordered[index])


def _failure_reason(row: AppRequestLog) -> str:
    code = int(row.status_code or 0)
    if code in (401, 403):
        return "认证或授权失败"
    if code == 404:
        return "目标不存在或不可见"
    if code == 409:
        return "业务冲突"
    if code in (410, 412):
        return "引用失效或修订过期"
    if code == 422:
        return "参数校验失败"
    if code == 428:
        return "缺少修订条件"
    if code == 429:
        return "请求频率受限"
    if code >= 500:
        return "服务异常"
    if (row.path or "").startswith("/mcp"):
        return "MCP 业务拒绝"
    return "业务请求失败"


def _summarize_request_logs(logs: list[AppRequestLog]) -> tuple[int, float | None, int | None]:
    total = len(logs)
    if total == 0:
        return 0, None, None
    successes = sum(1 for row in logs if row.success)
    return (
        total,
        round(successes / total, 4),
        _p95([int(row.duration_ms or 0) for row in logs]),
    )


def _failure_payload(logs: list[AppRequestLog], tz: str) -> dict:
    failures = sorted(
        [row for row in logs if not row.success],
        key=lambda row: (row.created_at or now_utc(), row.id),
        reverse=True,
    )
    counts: dict[str, int] = {}
    for row in failures:
        reason = _failure_reason(row)
        counts[reason] = counts.get(reason, 0) + 1
    return {
        "failure_count": len(failures),
        "failure_summary": [
            {"reason": reason, "count": count}
            for reason, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
        "recent_failures": [
            {
                "id": row.id,
                "method": row.method,
                "path": row.path,
                "channel": row.channel or "REST",
                "status_code": row.status_code,
                "reason": _failure_reason(row),
                "duration_ms": row.duration_ms,
                "created_at": iso(row.created_at, tz) if row.created_at else None,
            }
            for row in failures[:3]
        ],
    }


def _channel_rows(
    logs: list[AppRequestLog],
    *,
    connected: bool,
    channel_filter: str | None = None,
) -> list[dict]:
    if not connected:
        return []
    keys = {row.channel or "REST" for row in logs} | {"REST", "MCP"}
    if channel_filter:
        keys = {channel_filter}
    rows = []
    for channel in sorted(keys):
        matching = [row for row in logs if (row.channel or "REST") == channel]
        total, success_rate, p95 = _summarize_request_logs(matching)
        rows.append(
            {
                "channel": channel,
                "request_count": total,
                "success_rate": success_rate,
                "p95_ms": p95,
                "failure_count": sum(1 for row in matching if not row.success),
                "data_status": "ok",
            }
        )
    return rows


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
    application_status: str | None = None,
    expiry: str = "all",
    channel: str | None = None,
    result: str | None = None,
) -> dict:
    apps = list(
        db.scalars(
            select(Application).where(
                Application.org_id == person.org_id,
                Application.owner_id == person.id,
            ).order_by(Application.created_at.desc(), Application.id)
        ).all()
    )
    if app_id:
        apps = [app for app in apps if app.id == app_id]
        if not apps:
            raise invalid("应用不存在或不在你的负责范围内。")
    app_ids = [app.id for app in apps]
    now = now_utc()
    all_grants = list(
        db.scalars(
            select(ApplicationGrant).where(
                ApplicationGrant.org_id == person.org_id,
                ApplicationGrant.app_id.in_(app_ids),
                ApplicationGrant.status == "ACTIVE",
            )
        ).all()
    ) if app_ids else []
    grants_by_app: dict[str, list[ApplicationGrant]] = {}
    for grant in all_grants:
        grants_by_app.setdefault(grant.app_id, []).append(grant)
    app_meta: dict[str, dict] = {}
    for app in apps:
        app_grants = grants_by_app.get(app.id, [])
        valid_grants = [
            grant
            for grant in app_grants
            if grant.valid_to is None or grant.valid_to > now
        ]
        expiries = [
            value
            for value in [
                app.valid_to,
                *[grant.valid_to for grant in app_grants if grant.valid_to],
            ]
            if value is not None
        ]
        effective_valid_to = min(expiries) if expiries else None
        expired = bool(effective_valid_to is not None and effective_valid_to <= now)
        connected = (
            app.status == "ACTIVE"
            and bool(valid_grants)
            and not expired
        )
        expiring_soon = bool(
            connected
            and effective_valid_to is not None
            and effective_valid_to <= now + timedelta(days=7)
        )
        if app.status == "PENDING":
            expiry_status = "PENDING"
        elif app.status == "REVOKED":
            expiry_status = "REVOKED"
        elif app.status == "PAUSED":
            expiry_status = "PAUSED"
        elif expired:
            expiry_status = "EXPIRED"
        elif connected and expiring_soon:
            expiry_status = "EXPIRING_SOON"
        elif connected:
            expiry_status = "ACTIVE"
        else:
            expiry_status = "NOT_CONNECTED"
        if app.status == "PENDING":
            connected_reason = "应用尚未完成独立批准"
        elif app.status == "REVOKED":
            connected_reason = "应用已撤销"
        elif app.status == "PAUSED":
            connected_reason = "应用已暂停"
        elif expired:
            connected_reason = "应用或授权已到期"
        elif not valid_grants:
            connected_reason = "暂无有效授权"
        else:
            connected_reason = None
        app_meta[app.id] = {
            "valid_grants": valid_grants,
            "effective_valid_to": effective_valid_to,
            "grant_valid_to": min(
                [grant.valid_to for grant in app_grants if grant.valid_to],
                default=None,
            ),
            "expired": expired,
            "connected": connected,
            "expiring_soon": expiring_soon,
            "expiry_status": expiry_status,
            "connected_reason": connected_reason,
        }
    if application_status:
        wanted = application_status.upper()
        if wanted == "EXPIRED":
            apps = [app for app in apps if app_meta[app.id]["expired"]]
        else:
            apps = [app for app in apps if app.status == wanted]
    if expiry == "active":
        apps = [app for app in apps if app_meta[app.id]["connected"]]
    elif expiry == "expiring":
        apps = [app for app in apps if app_meta[app.id]["expiring_soon"]]
    elif expiry == "expired":
        apps = [app for app in apps if app_meta[app.id]["expired"]]
    connected_app_ids = {
        app.id for app in apps if app_meta[app.id]["connected"]
    }
    connected = bool(connected_app_ids)

    def _request_logs(start_at, end_at) -> list[AppRequestLog]:
        if not connected_app_ids:
            return []
        stmt = select(AppRequestLog).where(
            AppRequestLog.org_id == person.org_id,
            AppRequestLog.app_id.in_(connected_app_ids),
            AppRequestLog.created_at >= start_at,
            AppRequestLog.created_at < end_at,
        )
        if channel:
            stmt = stmt.where(func.upper(AppRequestLog.channel) == channel)
        if result:
            stmt = stmt.where(AppRequestLog.success.is_(result == "success"))
        return list(db.scalars(stmt).all())

    current_logs = _request_logs(start, end)
    previous_logs = _request_logs(prev_start, prev_end)
    if not connected:
        total = success_rate = p95 = None
        prev_total = prev_success_rate = prev_p95 = None
        base_status = "not_connected"
        reason = (
            "当前筛选范围没有已批准、未暂停、未撤销且未过期的应用"
            if apps
            else "当前筛选范围没有获准应用"
        )
    else:
        total, success_rate, p95 = _summarize_request_logs(current_logs)
        prev_total, prev_success_rate, prev_p95 = _summarize_request_logs(previous_logs)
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
                len(connected_app_ids),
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
        population="managed_history",
        primary_metric_keys=[
            "app_requests",
            "success_rate",
            "p95_ms",
            "active_apps",
        ],
    )
    payload["data_status"] = base_status

    app_rows = []
    for app in apps:
        meta = app_meta[app.id]
        is_connected = meta["connected"]
        app_logs = (
            [row for row in current_logs if row.app_id == app.id]
            if is_connected
            else []
        )
        app_total, app_success, app_p95 = _summarize_request_logs(app_logs)
        failure_info = (
            _failure_payload(app_logs, tz)
            if is_connected
            else {
                "failure_count": None,
                "failure_summary": [],
                "recent_failures": [],
            }
        )
        effective_valid_to = meta["effective_valid_to"]
        if meta["expired"]:
            renewal_hint = "授权已到期，请在应用管理提交重新授权申请"
        elif meta["expiring_soon"] and effective_valid_to is not None:
            renewal_hint = (
                f"授权将于 {iso(effective_valid_to, tz)} 到期，请提交续期申请"
            )
        elif app.status == "ACTIVE" and not is_connected:
            renewal_hint = "请在应用管理提交授权申请并由独立审批人批准"
        else:
            renewal_hint = None
        app_rows.append(
            {
                "id": app.id,
                "name": app.name,
                "purpose": app.purpose,
                "department": brief_department(db.get(Department, app.department_id)),
                "department_id": app.department_id,
                "status": app.status,
                "connected": is_connected,
                "connected_reason": meta["connected_reason"],
                "has_active_grant": bool(meta["valid_grants"]),
                "grant_count": len(meta["valid_grants"]),
                "scopes": list(app.scopes or []),
                "valid_to": iso(app.valid_to, tz) if app.valid_to else None,
                "grant_valid_to": (
                    iso(meta["grant_valid_to"], tz)
                    if meta["grant_valid_to"]
                    else None
                ),
                "effective_valid_to": (
                    iso(effective_valid_to, tz)
                    if effective_valid_to
                    else None
                ),
                "expired": meta["expired"],
                "expiring_soon": meta["expiring_soon"],
                "expiry_status": meta["expiry_status"],
                "request_count": app_total if is_connected else None,
                "success_rate": app_success if is_connected else None,
                "p95_ms": app_p95 if is_connected else None,
                "channels": _channel_rows(
                    app_logs,
                    connected=is_connected,
                    channel_filter=channel,
                ),
                "data_status": "ok" if is_connected else "not_connected",
                "renewal_hint": renewal_hint,
                **failure_info,
            }
        )
    payload["applications"] = app_rows
    payload["channels"] = _channel_rows(
        current_logs,
        connected=connected,
        channel_filter=channel,
    )
    payload["applications_total"] = len(app_rows)
    payload["application_filters"] = {
        "app_id": app_id,
        "application_status": application_status,
        "expiry": expiry,
        "channel": channel,
        "result": result,
    }
    return payload


@router.get("/dashboards/{template_key}")
def get_dashboard(
    template_key: str,
    request: Request,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    period_mode: str = Query(
        "period",
        pattern="^(period|natural_week|natural_month|natural_quarter|natural_year|custom)$",
    ),
    direction: str = Query("provider", pattern="^(provider|consumer)$"),
    interval: str = "day",
    compare: str = Query("previous", pattern="^(previous|none)$"),
    tools_limit: int = Query(20, ge=1, le=100),
    app_id: str | None = None,
    application_status: str | None = Query(
        None, pattern="^(PENDING|ACTIVE|PAUSED|REVOKED|EXPIRED)$"
    ),
    expiry: str = Query("all", pattern="^(all|active|expiring|expired)$"),
    channel: str | None = Query(None, pattern="^(REST|MCP)$"),
    result: str | None = Query(None, pattern="^(success|failure)$"),
    tool_id: str | None = None,
    version_id: str | None = None,
    domain_id: str | None = None,
    trend_metric: str = Query("effective_runs", pattern="^(effective_runs|contribution)$"),
    ops_status: str = Query(
        "all",
        pattern="^(all|pending|unassigned|overdue|returned|transfer|missing_maintainer)$",
    ),
    deadline: str = Query(
        "all",
        pattern="^(all|overdue|has_due|no_due)$",
    ),
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment_id = _require_assignment(request)
    assignment, role = access.resolve_view(db, person, assignment_id, template_key)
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
    prev_start, prev_end = previous_period(start, end)
    compare_flag = compare == "previous"
    tz = settings.time_zone
    filters = _validate_dashboard_filters(
        db,
        person,
        template_key,
        tool_id=tool_id,
        version_id=version_id,
        domain_id=domain_id,
    )
    can_statistics = access.assignment_has_permission(
        db, assignment, "statistics.read"
    )

    def build() -> dict:
        if template_key == "personal":
            payload = _personal(
                db, person, assignment, start, end, prev_start, prev_end, tz, compare_flag,
                trend_metric=trend_metric,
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
                tool_id=tool_id,
                version_id=version_id,
                trend_metric=trend_metric,
            )
        elif template_key == "department":
            payload = _department(
                db, person, assignment, start, end, prev_start, prev_end, tz, direction, compare_flag,
                trend_metric=trend_metric,
                filters=filters,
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
                trend_metric=trend_metric,
                filters=filters,
            )
        elif template_key == "operations":
            payload = _operations(
                db,
                person,
                assignment,
                start,
                end,
                prev_start,
                prev_end,
                tz,
                compare_flag,
                ops_status=ops_status,
                deadline=deadline,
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
                application_status=application_status,
                expiry=expiry,
                channel=channel,
                result=result,
            )
        else:
            raise invalid("未知的工作台模板。")
        payload["interval"] = interval
        payload["period_mode"] = period_mode
        payload["components"] = access.components_for_assignment(
            template_key, assignment, role
        )
        payload["role"] = {
            "id": role.id,
            "display_name": role.display_name,
            "management_name": role.management_name,
        }
        _attach_drill_targets(
            payload,
            template_key=template_key,
            filters=filters,
            can_statistics=can_statistics,
        )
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
            period_mode,
            compare,
            interval,
            tools_limit,
            app_id,
            application_status,
            expiry,
            channel,
            result,
            tool_id,
            version_id,
            domain_id,
            trend_metric,
            ops_status,
            deadline,
        ),
        settings.cache_ttl_seconds,
        build,
    )
