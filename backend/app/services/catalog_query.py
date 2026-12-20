"""Shared catalog filtering, sorting and pagination for web and applications."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..constants import KINDS
from ..errors import invalid
from ..models import Domain, Person, Tool
from . import catalog, pagination, toolstats
from .validation import normalize_key

SORTS = {"score", "downloads", "rating", "favorites", "updated_at"}


def _filtered_rows(
    db: OrmSession,
    rows: list[Tool],
    *,
    q: str | None = None,
    kind: str | None = None,
    domain_id: str | None = None,
    owner_dept_id: str | None = None,
    author_id: str | None = None,
    tag: str | None = None,
    min_rating: float | None = None,
    limited_only: bool = False,
    ignore_domain: bool = False,
    ignore_tag: bool = False,
) -> list[Tool]:
    if kind and kind not in KINDS:
        raise invalid(
            "不支持的工具类型。",
            [{"path": "kind", "message": "请选择已定义的工具类型"}],
        )
    if min_rating is not None and not 0 <= min_rating <= 5:
        raise invalid(
            "评分筛选必须在 0 到 5 之间。",
            [{"path": "min_rating", "message": "请输入 0 至 5 的评分"}],
        )
    terms = [normalize_key(part) for part in (q or "").split() if part.strip()]
    creators = catalog.creators(db, rows) if terms else {}
    stats = toolstats.stats_for(db, [row.id for row in rows]) if min_rating is not None else {}
    normalized_tag = normalize_key(tag) if tag else None

    def matches(tool: Tool) -> bool:
        if kind and tool.kind != kind:
            return False
        if domain_id and not ignore_domain and tool.domain_id != domain_id:
            return False
        if owner_dept_id and tool.owner_dept_id != owner_dept_id:
            return False
        if author_id and tool.creator_id != author_id:
            return False
        if limited_only and tool.audience_mode == "ORG":
            return False
        if terms:
            creator = creators.get(tool.creator_id)
            haystack = " ".join(
                [
                    tool.name,
                    tool.summary,
                    tool.instructions,
                    creator.display_name if creator else "",
                    " ".join(tool.tags or []),
                ]
            ).casefold()
            if not all(term in haystack for term in terms):
                return False
        if normalized_tag and not ignore_tag and not any(
            normalize_key(item) == normalized_tag for item in (tool.tags or [])
        ):
            return False
        if min_rating is not None:
            value = stats.get(tool.id, {}).get("rating_avg")
            if value is None or value < min_rating:
                return False
        return True

    return [row for row in rows if matches(row)]


def _sorted_rows(db: OrmSession, rows: list[Tool], sort: str) -> list[Tool]:
    if sort not in SORTS:
        raise invalid(
            "不支持的排序方式。",
            [{"path": "sort", "message": "请选择已定义的排序值"}],
        )
    result = list(rows)
    if sort == "score":
        scores = toolstats.scores_for(db, [row.id for row in result])
        result.sort(key=lambda row: (-scores.get(row.id, 0), row.id))
    elif sort == "downloads":
        stats = toolstats.stats_for(db, [row.id for row in result])
        result.sort(key=lambda row: (-stats.get(row.id, {}).get("downloads", 0), row.id))
    elif sort == "favorites":
        stats = toolstats.stats_for(db, [row.id for row in result])
        result.sort(key=lambda row: (-stats.get(row.id, {}).get("favorites", 0), row.id))
    elif sort == "updated_at":
        result.sort(key=lambda row: (-row.updated_at.timestamp(), row.id))
    else:
        exact = toolstats.rating_exact(db, [row.id for row in result])

        def rating_key(row: Tool) -> tuple[int, float, str]:
            count, total = exact.get(row.id, (0, 0))
            if not count:
                return (1, 0.0, row.id)
            return (0, -(total / count), row.id)

        result.sort(key=rating_key)
    return result


def query_tools(
    db: OrmSession,
    tools: Iterable[Tool],
    *,
    person: Person | None = None,
    q: str | None = None,
    kind: str | None = None,
    domain_id: str | None = None,
    owner_dept_id: str | None = None,
    author_id: str | None = None,
    tag: str | None = None,
    min_rating: float | None = None,
    limited_only: bool = False,
    sort: str = "score",
    cursor: str | None = None,
    limit: int | None = None,
    fingerprint_kind: str = "tools",
):
    if sort not in SORTS:
        raise invalid("不支持的排序方式。", [{"path": "sort", "message": "请选择已定义的排序值"}])
    rows = list(tools)
    snapshot_rows = tuple(
        sorted(
            (
                row.id,
                row.revision,
                row.status,
                row.current_version_id or "",
                row.updated_at.isoformat() if row.updated_at else "",
                row.name or "",
                row.kind,
                row.owner_dept_id,
                row.creator_id,
                row.domain_id or "",
                row.audience_mode,
                tuple(sorted(row.audience_department_ids or [])),
            )
            for row in rows
        )
    )
    filtered = _filtered_rows(
        db,
        rows,
        q=q,
        kind=kind,
        domain_id=domain_id,
        owner_dept_id=owner_dept_id,
        author_id=author_id,
        tag=tag,
        min_rating=min_rating,
        limited_only=limited_only,
    )
    filtered = _sorted_rows(db, filtered, sort)
    ordered_ids = tuple(row.id for row in filtered)
    fp = pagination.fingerprint(
        kind=fingerprint_kind,
        person=getattr(person, "id", None),
        q=q,
        kind_filter=kind,
        domain_id=domain_id,
        owner_dept_id=owner_dept_id,
        author_id=author_id,
        tag=tag,
        min_rating=min_rating,
        limited_only=limited_only,
        sort=sort,
        snapshot=snapshot_rows,
        ordered=ordered_ids,
    )
    return pagination.paginate(filtered, cursor, fp, limit), len(filtered)


def facets_for(
    db: OrmSession,
    tools: Iterable[Tool],
    *,
    q: str | None = None,
    kind: str | None = None,
    domain_id: str | None = None,
    owner_dept_id: str | None = None,
    author_id: str | None = None,
    tag: str | None = None,
    min_rating: float | None = None,
    limited_only: bool = False,
) -> dict:
    """Return domain/tag facet counts over the already-authorized set.

    Each facet ignores its own selected filter while preserving all others,
    so users can switch facets without losing the current search context.
    """
    rows = list(tools)
    no_domain = _filtered_rows(
        db,
        rows,
        q=q,
        kind=kind,
        owner_dept_id=owner_dept_id,
        author_id=author_id,
        tag=tag,
        min_rating=min_rating,
        limited_only=limited_only,
        ignore_domain=True,
    )
    no_tag = _filtered_rows(
        db,
        rows,
        q=q,
        kind=kind,
        domain_id=domain_id,
        owner_dept_id=owner_dept_id,
        author_id=author_id,
        min_rating=min_rating,
        limited_only=limited_only,
        ignore_tag=True,
    )
    domain_counts: dict[str, int] = {}
    for row in no_domain:
        if row.domain_id:
            domain_counts[row.domain_id] = domain_counts.get(row.domain_id, 0) + 1
    domains = {
        row.id: row
        for row in db.scalars(
            select(Domain).where(Domain.id.in_(list(domain_counts.keys())))
        ).all()
    } if domain_counts else {}
    tag_counts: dict[str, int] = {}
    for row in no_tag:
        for item in row.tags or []:
            tag_counts[item] = tag_counts.get(item, 0) + 1
    return {
        "domains": [
            {
                "id": domain_id_value,
                "display_name": domains[domain_id_value].display_name,
                "count": count,
            }
            for domain_id_value, count in sorted(
                domain_counts.items(), key=lambda item: (-item[1], item[0])
            )
            if domain_id_value in domains
        ],
        "tags": [
            {"name": name, "count": count}
            for name, count in sorted(
                tag_counts.items(), key=lambda item: (-item[1], item[0])
            )[:20]
        ],
    }


def person_tools(db: OrmSession, person: Person):
    from . import access
    return catalog.visible_listed(db, person, access.primary_department(db, person))
