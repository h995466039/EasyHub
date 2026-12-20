"""SQL aggregations for dashboards and statistics.

Loading every UsageFact into Python does not survive a 400-person department
under 200 concurrent dashboard requests. These helpers push counts, distinct
users, daily trends, per-tool runs and employee counts into the database.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from sqlalchemy import and_, case, exists, false, func, literal, literal_column, or_, select, text
from sqlalchemy.orm import Session as OrmSession

from ..models import Department, Domain, Membership, Tool, ToolVersion, UsageFact
from ..timeutil import UTC, local, zone
from . import metrics_scope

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
        "link_opens": 0,
        "automation_runs": 0,
    }


def _dialect(db: OrmSession) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else "sqlite"


def _dept_ids(db: OrmSession, org_id: str) -> frozenset[str]:
    key = ("metrics_dept_ids", org_id)
    cached = db.info.get(key)
    if cached is None:
        cached = frozenset(
            db.scalars(select(Department.id).where(Department.org_id == org_id)).all()
        )
        db.info[key] = cached
    return cached


def _path_overlaps(db: OrmSession, column, scope_ids: set[str]):
    if _dialect(db) == "mysql":
        return func.json_overlaps(column, func.json_array(*sorted(scope_ids)))
    if _dialect(db) == "sqlite":
        path_rows = func.json_each(column).table_valued("value").alias()
        return exists(
            select(literal(1))
            .select_from(path_rows)
            .where(path_rows.c.value.in_(sorted(scope_ids)))
        )
    return false()


def _path_is_empty(db: OrmSession, column):
    if _dialect(db) == "mysql":
        return or_(column.is_(None), func.json_length(column) == 0)
    if _dialect(db) == "sqlite":
        return or_(column.is_(None), func.json_array_length(column) == 0)
    return column.is_(None)


def _has_legacy_empty_paths(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    direct_column,
    path_column,
    scope_ids: set[str],
) -> bool:
    """Return whether legacy empty-path rows participate in this scope.

    Modern rows always carry immutable path snapshots and can use the
    multi-valued JSON index directly.  Only rows missing that snapshot need
    the direct-department fallback, so a cheap bounded probe avoids putting an
    OR branch into every aggregate query (which disables the path index).
    """

    key = (
        "metrics_legacy_empty_paths",
        org_id,
        start,
        end,
        direct_column.key,
        tuple(sorted(scope_ids)),
    )
    cached = db.info.get(key)
    if cached is not None:
        return bool(cached)
    probe = (
        select(literal(1))
        .select_from(UsageFact)
        .where(
            UsageFact.org_id == org_id,
            UsageFact.occurred_at >= start,
            UsageFact.occurred_at < end,
            _path_is_empty(db, path_column),
            direct_column.in_(sorted(scope_ids)),
        )
        .limit(1)
    )
    found = db.execute(probe).first() is not None
    db.info[key] = found
    return found


def _apply_scope(
    db: OrmSession,
    q,
    scope_ids: set[str] | None,
    direction: str | None,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
):
    if scope_ids is None:
        return q
    if not scope_ids:
        return q.where(false())
    terms = metrics_scope.scope_terms(db, org_id, scope_ids)
    assert terms is not None
    all_departments = _dept_ids(db, org_id)
    if all_departments and terms.scope_ids >= all_departments:
        if direction == "provider":
            return q.where(UsageFact.provider_dept_id.is_not(None))
        if direction == "consumer":
            return q.where(UsageFact.consumer_dept_id.is_not(None))
        return q.where(
            or_(
                UsageFact.provider_dept_id.is_not(None),
                UsageFact.consumer_dept_id.is_not(None),
            )
        )
    def match(direct_column, path_column):
        branches = []
        if terms.exact_ids:
            branches.append(direct_column.in_(sorted(terms.exact_ids)))
        if terms.tree_anchors:
            branches.append(
                _path_overlaps(db, path_column, set(terms.tree_anchors))
            )
        if _has_legacy_empty_paths(
            db,
            org_id=org_id,
            start=start,
            end=end,
            direct_column=direct_column,
            path_column=path_column,
            scope_ids=set(terms.scope_ids),
        ):
            branches.append(
                and_(
                    _path_is_empty(db, path_column),
                    direct_column.in_(sorted(terms.scope_ids)),
                )
            )
        if not branches:
            return false()
        return or_(*branches)

    if direction == "provider":
        return q.where(match(UsageFact.provider_dept_id, UsageFact.provider_path_ids))
    if direction == "consumer":
        return q.where(match(UsageFact.consumer_dept_id, UsageFact.consumer_path_ids))
    return q.where(
        or_(
            match(UsageFact.provider_dept_id, UsageFact.provider_path_ids),
            match(UsageFact.consumer_dept_id, UsageFact.consumer_path_ids),
        )
    )


def _base(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    scope_ids: set[str] | None,
    direction: str | None,
    person_id: str | None,
    tool_ids: set[str] | None,
    version_id: str | None = None,
    domain_id: str | None = None,
):
    q = select(UsageFact).where(
        UsageFact.org_id == org_id,
        UsageFact.occurred_at >= start,
        UsageFact.occurred_at < end,
    )
    q = _apply_scope(
        db,
        q,
        scope_ids,
        direction,
        org_id=org_id,
        start=start,
        end=end,
    )
    if person_id:
        q = q.where(UsageFact.person_id == person_id)
    if tool_ids is not None:
        q = q.where(UsageFact.tool_id.in_(tool_ids))
    if version_id:
        q = q.where(UsageFact.version_id == version_id)
    if domain_id is not None:
        q = q.join(
            ToolVersion, ToolVersion.id == UsageFact.version_id
        ).where(ToolVersion.domain_id == domain_id)
    if (
        _dialect(db) == "mysql"
        and scope_ids is not None
        and len(scope_ids) > 20
    ):
        q = q.with_hint(
            UsageFact, "USE INDEX (ix_fact_stats_cover)", dialect_name="mysql"
        )
    return q


def filtered_facts(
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
    domain_id: str | None = None,
    fact_type: str | None = None,
    accepted_only: bool = False,
) -> list[UsageFact]:
    if tool_ids is not None and not tool_ids:
        return []
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
    if fact_type is not None:
        q = q.where(UsageFact.type == fact_type)
    if accepted_only:
        q = q.where(UsageFact.status == "accepted")
    return list(db.scalars(q.order_by(UsageFact.occurred_at)).all())


def fact_tool_ids(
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
    domain_id: str | None = None,
    fact_type: str | None = None,
    accepted_only: bool = False,
) -> set[str]:
    if tool_ids is not None and not tool_ids:
        return set()
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
    if fact_type is not None:
        q = q.where(UsageFact.type == fact_type)
    if accepted_only:
        q = q.where(UsageFact.status == "accepted")
    return {
        tool_id
        for (tool_id,) in db.execute(
            q.with_only_columns(UsageFact.tool_id).distinct()
        ).all()
    }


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
    domain_id: str | None = None,
) -> dict[str, int]:
    if tool_ids is not None and not tool_ids:
        return _empty()
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
    use_condition = and_(UsageFact.type == _HUMAN, UsageFact.status == "accepted")
    cross_condition = and_(
        use_condition,
        UsageFact.provider_dept_id.is_not(None),
        UsageFact.consumer_dept_id.is_not(None),
        UsageFact.provider_dept_id != UsageFact.consumer_dept_id,
    )
    row = db.execute(
        q.with_only_columns(
            func.coalesce(func.sum(case((use_condition, 1), else_=0)), 0),
            func.count(
                func.distinct(
                    case((use_condition, UsageFact.person_id), else_=None)
                )
            ),
            func.count(
                func.distinct(
                    case((use_condition, UsageFact.tool_id), else_=None)
                )
            ),
            func.coalesce(func.sum(case((cross_condition, 1), else_=0)), 0),
            func.coalesce(
                func.sum(case((UsageFact.type == _DOWNLOAD, 1), else_=0)), 0
            ),
            func.count(
                func.distinct(
                    case(
                        (UsageFact.type == _DOWNLOAD, UsageFact.person_id),
                        else_=None,
                    )
                )
            ),
            func.coalesce(
                func.sum(case((UsageFact.type == "LINK_OPEN", 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            and_(
                                UsageFact.type == "AUTOMATION_RUN",
                                UsageFact.status == "accepted",
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
    ).one()
    effective_runs = int(row[0] or 0)
    return {
        "effective_runs": effective_runs,
        "active_users": int(row[1] or 0),
        "adopted_tools": int(row[2] or 0),
        "cross_dept_runs": int(row[3] or 0),
        "total_runs": effective_runs,
        "downloads": int(row[4] or 0),
        "downloaders": int(row[5] or 0),
        "link_opens": int(row[6] or 0),
        "automation_runs": int(row[7] or 0),
    }


def department_core_counts(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    row_department_ids: set[str],
    direction: str,
    tool_ids: set[str] | None = None,
    version_id: str | None = None,
    domain_id: str | None = None,
) -> dict[str, dict[str, int]]:
    """Aggregate core facts for every department row in one query.

    The current tree represents each department row as its full subtree.
    Facts contribute to a row when their immutable event-time path contains
    that department id.  Empty legacy paths fall back to the direct department
    and its current ancestors.  This mirrors ``scope_terms`` semantics without
    issuing a JSON-overlap query for every department.
    """

    row_ids = {row_id for row_id in row_department_ids if row_id}
    if not row_ids:
        return {}
    empty = _empty()
    if tool_ids is not None and not tool_ids:
        return {row_id: dict(empty) for row_id in row_ids}

    departments = {
        row.id: list(row.path_ids or [row.id])
        for row in db.scalars(
            select(Department).where(Department.org_id == org_id)
        ).all()
    }
    accum: dict[str, dict[str, Any]] = {
        row_id: {
            "effective_runs": 0,
            "total_runs": 0,
            "cross_dept_runs": 0,
            "downloads": 0,
            "link_opens": 0,
            "automation_runs": 0,
            "persons": set(),
            "tools": set(),
            "downloaders": set(),
        }
        for row_id in row_ids
    }

    q = select(UsageFact).where(
        UsageFact.org_id == org_id,
        UsageFact.occurred_at >= start,
        UsageFact.occurred_at < end,
        UsageFact.type.in_((_HUMAN, _DOWNLOAD, "LINK_OPEN", "AUTOMATION_RUN")),
    )
    if tool_ids is not None:
        q = q.where(UsageFact.tool_id.in_(sorted(tool_ids)))
    if version_id:
        q = q.where(UsageFact.version_id == version_id)
    if domain_id is not None:
        q = q.join(
            ToolVersion, ToolVersion.id == UsageFact.version_id
        ).where(ToolVersion.domain_id == domain_id)
    provider = direction == "provider"
    if (
        _dialect(db) == "mysql"
        and tool_ids is None
        and version_id is None
        and domain_id is None
    ):
        q = q.with_hint(
            UsageFact,
            "FORCE INDEX (ix_fact_type_time)",
            dialect_name="mysql",
        )
    path_column = (
        UsageFact.provider_path_ids if provider else UsageFact.consumer_path_ids
    )
    columns = (
        UsageFact.type,
        UsageFact.status,
        UsageFact.provider_dept_id,
        UsageFact.consumer_dept_id,
        path_column,
        UsageFact.person_id,
        UsageFact.tool_id,
    )
    parsed_paths: dict[str, list[str]] = {}
    for (
        fact_type,
        status,
        provider_dept_id,
        consumer_dept_id,
        raw_path,
        person_id,
        tool_id,
    ) in db.execute(q.with_only_columns(*columns)):
        direct = provider_dept_id if provider else consumer_dept_id
        if isinstance(raw_path, str):
            cached_path = parsed_paths.get(raw_path)
            if cached_path is None:
                try:
                    decoded = json.loads(raw_path)
                except ValueError:
                    decoded = []
                cached_path = [str(item) for item in (decoded or []) if item]
                parsed_paths[raw_path] = cached_path
            path = list(cached_path)
        else:
            path = [str(item) for item in (raw_path or []) if item]
        if not path:
            path = departments.get(str(direct or ""), [])
        elif direct and str(direct) not in path:
            path.append(str(direct))
        targets = [row_id for row_id in path if row_id in accum]
        if not targets:
            continue
        is_use = fact_type == _HUMAN and status == "accepted"
        is_cross = bool(
            is_use
            and provider_dept_id
            and consumer_dept_id
            and provider_dept_id != consumer_dept_id
        )
        is_download = fact_type == _DOWNLOAD
        is_link = fact_type == "LINK_OPEN"
        is_automation = (
            fact_type == "AUTOMATION_RUN" and status == "accepted"
        )
        for row_id in targets:
            item = accum[row_id]
            if is_use:
                item["effective_runs"] += 1
                item["total_runs"] += 1
                if is_cross:
                    item["cross_dept_runs"] += 1
                if person_id:
                    item["persons"].add(person_id)
                if tool_id:
                    item["tools"].add(tool_id)
            if is_download:
                item["downloads"] += 1
                if person_id:
                    item["downloaders"].add(person_id)
            if is_link:
                item["link_opens"] += 1
            if is_automation:
                item["automation_runs"] += 1

    result: dict[str, dict[str, int]] = {}
    for row_id, item in accum.items():
        result[row_id] = {
            "effective_runs": int(item["effective_runs"]),
            "active_users": len(item["persons"]),
            "adopted_tools": len(item["tools"]),
            "cross_dept_runs": int(item["cross_dept_runs"]),
            "total_runs": int(item["total_runs"]),
            "downloads": int(item["downloads"]),
            "downloaders": len(item["downloaders"]),
            "link_opens": int(item["link_opens"]),
            "automation_runs": int(item["automation_runs"]),
        }
    return result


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
    domain_id: str | None = None,
) -> dict[str, dict[str, Any]]:
    if tool_ids is not None and not tool_ids:
        return {}
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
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
    domain_id: str | None = None,
) -> dict[str, int]:
    if not tool_ids:
        return {}
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=None,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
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
    scope_ids: set[str] | None = None,
    direction: str | None = None,
    domain_id: str | None = None,
) -> dict[str, int]:
    if not tool_ids:
        return {}
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=None,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
    q = q.where(UsageFact.type == _DOWNLOAD)
    rows = db.execute(
        q.with_only_columns(
            UsageFact.tool_id,
            func.count(UsageFact.id),
        ).group_by(UsageFact.tool_id)
    ).all()
    return {tool_id: int(count or 0) for tool_id, count in rows}


def local_date_expr(db: OrmSession, tz: str):
    now_local = datetime.now(zone(tz))
    offset = now_local.utcoffset()
    hours = offset.total_seconds() / 3600 if offset is not None else 0
    dialect = _dialect(db)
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
    return func.date(UsageFact.occurred_at, literal(f"{hours:+g} hours"))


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
    domain_id: str | None = None,
) -> dict[date, int]:
    if tool_ids is not None and not tool_ids:
        return {}
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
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


def tool_domain_mix(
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
    domain_id: str | None = None,
) -> list[dict]:
    if tool_ids is not None and not tool_ids:
        return []
    q = _base(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        direction=direction,
        person_id=person_id,
        tool_ids=tool_ids,
        version_id=version_id,
        domain_id=domain_id,
    )
    q = q.where(UsageFact.type == _HUMAN, UsageFact.status == "accepted")
    ranked = q.with_only_columns(
        UsageFact.id.label("fact_id"),
        UsageFact.tool_id.label("tool_id"),
        UsageFact.version_id.label("version_id"),
        func.row_number()
        .over(
            partition_by=UsageFact.tool_id,
            order_by=(UsageFact.occurred_at.desc(), UsageFact.id.desc()),
        )
        .label("rn"),
    ).subquery()
    # Domain belongs to the approved version snapshot attached to the event.
    # Missing versions or null snapshots are "unclassified", never backfilled
    # from the tool's current domain.
    domain_id = ToolVersion.domain_id
    rows = db.execute(
        select(
            domain_id.label("domain_id"),
            Domain.display_name.label("display_name"),
            func.count(ranked.c.tool_id).label("tool_count"),
        )
        .select_from(ranked)
        .outerjoin(Tool, Tool.id == ranked.c.tool_id)
        .outerjoin(ToolVersion, ToolVersion.id == ranked.c.version_id)
        .outerjoin(Domain, Domain.id == domain_id)
        .where(ranked.c.rn == 1)
        .group_by(domain_id, Domain.display_name)
    ).all()
    counts = {row[0]: int(row[2] or 0) for row in rows}
    names = {row[0]: row[1] for row in rows if row[0] is not None}
    total = sum(counts.values())
    if not total:
        return []
    result = []
    for key, count in sorted(
        counts.items(), key=lambda item: (-item[1], item[0] or "")
    ):
        if key is None:
            continue
        result.append(
            {
                "domain_id": key,
                "display_name": names.get(key) or "未分类",
                "tool_count": count,
                "ratio": round(count / total, 4),
            }
        )
    if None in counts:
        count = counts[None]
        result.append(
            {
                "domain_id": None,
                "display_name": "未分类",
                "tool_count": count,
                "ratio": round(count / total, 4),
            }
        )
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
    from .metrics_scope import score_total as shared_score_total

    return shared_score_total(
        db, org_id=org_id, start=start, end=end, scope_ids=department_ids,
        person_id=person_id, tool_ids=tool_ids,
    )
