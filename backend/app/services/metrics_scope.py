"""Shared historical scope and contribution helpers.

The metric endpoints used to implement their own slightly different filters.
This module keeps the event-time department contract in one place.  New facts
carry immutable path snapshots; old rows (and local fixtures) fall back to the
direct department id and the current tree, so the read path remains backwards
compatible while migrated data is gradually backfilled.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..models import Department, ScoreEntry, Tool, ToolVersion, UsageFact
from ..timeutil import local


@dataclass(frozen=True)
class ScopeTerms:
    """A department scope split into event-time subtree anchors and exact ids.

    Expanded ``subtree_ids`` are not safe for historical matching: if a child
    department was moved into the subtree later, its old path contains the
    child id but not the subtree root.  Treating every expanded id as an anchor
    would therefore claim pre-move facts.  Anchors are only accepted when the
    node's complete current subtree is inside the requested scope.
    """

    scope_ids: frozenset[str]
    tree_anchors: frozenset[str]
    tree_covered_ids: frozenset[str]
    exact_ids: frozenset[str]


def scope_terms(
    db: OrmSession, org_id: str, scope_ids: set[str] | None
) -> ScopeTerms | None:
    if scope_ids is None:
        return None
    if not scope_ids:
        return ScopeTerms(frozenset(), frozenset(), frozenset(), frozenset())
    cache_key = ("scope_terms", org_id, tuple(sorted(scope_ids)))
    cached = db.info.get(cache_key)
    if isinstance(cached, ScopeTerms):
        return cached

    departments = list(
        db.scalars(select(Department).where(Department.org_id == org_id)).all()
    )
    by_id = {row.id: row for row in departments}
    children: dict[str | None, list[Department]] = defaultdict(list)
    for row in departments:
        children[row.parent_id].append(row)

    subtree_cache: dict[str, set[str]] = {}

    def subtree(dept_id: str) -> set[str]:
        found = subtree_cache.get(dept_id)
        if found is not None:
            return found
        found = {dept_id}
        for child in children.get(dept_id, []):
            if child.status == "ACTIVE":
                found |= subtree(child.id)
        subtree_cache[dept_id] = found
        return found

    ordered = sorted(
        scope_ids,
        key=lambda item: (
            len(by_id[item].path_ids or []) if item in by_id else 0,
            item,
        ),
    )
    anchors: set[str] = set()
    covered: set[str] = set()
    exact: set[str] = set()
    for dept_id in ordered:
        if dept_id in covered:
            continue
        if dept_id not in by_id:
            exact.add(dept_id)
            covered.add(dept_id)
            continue
        members = subtree(dept_id)
        if members <= scope_ids:
            anchors.add(dept_id)
            covered |= members
        else:
            exact.add(dept_id)
            covered.add(dept_id)

    result = ScopeTerms(
        frozenset(scope_ids),
        frozenset(anchors),
        frozenset(covered),
        frozenset(exact),
    )
    db.info[cache_key] = result
    return result


def _path_ids(row, direct_key: str, path_key: str) -> set[str]:
    values = getattr(row, path_key, None) or []
    result = {str(item) for item in values if item}
    direct = getattr(row, direct_key, None)
    if direct:
        result.add(str(direct))
    return result


def fact_path_ids(fact: UsageFact, direction: str) -> set[str]:
    if direction == "provider":
        return _path_ids(fact, "provider_dept_id", "provider_path_ids")
    if direction == "consumer":
        return _path_ids(fact, "consumer_dept_id", "consumer_path_ids")
    return _path_ids(fact, "provider_dept_id", "provider_path_ids") | _path_ids(
        fact, "consumer_dept_id", "consumer_path_ids"
    )


def _matches_side(
    direct: str | None,
    raw_path: list | None,
    terms: ScopeTerms,
) -> bool:
    if not direct and not raw_path:
        return False
    path = {str(item) for item in (raw_path or []) if item}
    if direct:
        path.add(str(direct))
    if direct and direct in terms.exact_ids:
        return True
    if path & terms.tree_anchors:
        return True
    # Legacy rows predate immutable path snapshots.  An empty snapshot can
    # only fall back to the direct department id; non-empty snapshots must
    # prove event-time membership.
    return not raw_path and direct in terms.scope_ids


def fact_in_scope(
    fact: UsageFact,
    scope_ids: set[str] | None,
    direction: str | None,
    *,
    terms: ScopeTerms | None = None,
) -> bool:
    if scope_ids is None:
        return True
    if not scope_ids:
        return False
    if terms is None:
        return bool(fact_path_ids(fact, direction or "both") & scope_ids)
    if direction in {"provider", None} and _matches_side(
        fact.provider_dept_id, fact.provider_path_ids, terms
    ):
        return True
    if direction in {"consumer", None} and _matches_side(
        fact.consumer_dept_id, fact.consumer_path_ids, terms
    ):
        return True
    return False


def score_path_ids(entry: ScoreEntry) -> set[str]:
    return _path_ids(entry, "department_id", "department_path_ids")


def score_in_scope(
    entry: ScoreEntry,
    scope_ids: set[str] | None,
    *,
    terms: ScopeTerms | None = None,
) -> bool:
    if scope_ids is None:
        return True
    if not scope_ids:
        return False
    if terms is None:
        return bool(score_path_ids(entry) & scope_ids)
    return _matches_side(
        entry.department_id, entry.department_path_ids, terms
    )


def facts_for_scope(
    facts: Iterable[UsageFact],
    scope_ids: set[str] | None,
    direction: str | None,
    *,
    terms: ScopeTerms | None = None,
) -> list[UsageFact]:
    return [
        row
        for row in facts
        if fact_in_scope(row, scope_ids, direction, terms=terms)
    ]


def score_entries_for_scope(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime | None = None,
    end: datetime | None = None,
    scope_ids: set[str] | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
) -> list[ScoreEntry]:
    stmt = select(ScoreEntry).where(ScoreEntry.org_id == org_id)
    if start is not None:
        stmt = stmt.where(ScoreEntry.occurred_at >= start)
    if end is not None:
        stmt = stmt.where(ScoreEntry.occurred_at < end)
    if person_id:
        stmt = stmt.where(ScoreEntry.person_id == person_id)
    if tool_ids is not None:
        if not tool_ids:
            return []
        stmt = stmt.where(ScoreEntry.tool_id.in_(tool_ids))
    rows = list(db.scalars(stmt.order_by(ScoreEntry.occurred_at, ScoreEntry.id)).all())
    terms = scope_terms(db, org_id, scope_ids)
    return [row for row in rows if score_in_scope(row, scope_ids, terms=terms)]


def score_total(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime | None = None,
    end: datetime | None = None,
    scope_ids: set[str] | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
) -> int:
    return sum(
        int(row.delta or 0)
        for row in score_entries_for_scope(
            db,
            org_id=org_id,
            start=start,
            end=end,
            scope_ids=scope_ids,
            person_id=person_id,
            tool_ids=tool_ids,
        )
    )


def score_day_map(
    db: OrmSession,
    *,
    org_id: str,
    start: datetime,
    end: datetime,
    tz: str,
    scope_ids: set[str] | None = None,
    person_id: str | None = None,
    tool_ids: set[str] | None = None,
) -> dict[date, int]:
    rows = score_entries_for_scope(
        db,
        org_id=org_id,
        start=start,
        end=end,
        scope_ids=scope_ids,
        person_id=person_id,
        tool_ids=tool_ids,
    )
    values: dict[date, int] = defaultdict(int)
    for row in rows:
        values[local(row.occurred_at, tz).date()] += int(row.delta or 0)
    return dict(values)


def tool_domain_id(db: OrmSession, fact: UsageFact) -> str | None:
    """Resolve the domain strictly from the event's version snapshot."""
    if not fact.version_id:
        return None
    version = db.get(ToolVersion, fact.version_id)
    return version.domain_id if version is not None else None


def tool_domain_ids(
    db: OrmSession, facts: Iterable[UsageFact]
) -> dict[str, str | None]:
    rows = list(facts)
    version_ids = {
        row.version_id for row in rows if row.version_id
    }
    domains = (
        dict(
            db.execute(
                select(ToolVersion.id, ToolVersion.domain_id).where(
                    ToolVersion.id.in_(version_ids)
                )
            ).all()
        )
        if version_ids
        else {}
    )
    return {
        row.id: domains.get(row.version_id) if row.version_id else None
        for row in rows
    }


def tool_domain_at(
    db: OrmSession, tool_id: str, occurred_at: datetime
) -> str | None:
    """Resolve the domain snapshot of the version active at an event time."""
    return tool_domains_at(db, [(tool_id, occurred_at)])[0]


def tool_domains_at(
    db: OrmSession,
    items: Iterable[tuple[str, datetime]],
) -> list[str | None]:
    """Batch-resolve event-time domains for score entries."""
    pairs = list(items)
    if not pairs:
        return []
    tool_ids = {tool_id for tool_id, _occurred_at in pairs if tool_id}
    if not tool_ids:
        return [None for _ in pairs]
    versions = db.scalars(
        select(ToolVersion)
        .where(
            ToolVersion.tool_id.in_(tool_ids),
            ToolVersion.state == "APPROVED",
            ToolVersion.published_at.is_not(None),
        )
        .order_by(
            ToolVersion.tool_id,
            ToolVersion.published_at,
            ToolVersion.id,
        )
    ).all()
    by_tool: dict[str, list[ToolVersion]] = defaultdict(list)
    for version in versions:
        by_tool[version.tool_id].append(version)
    unresolved: set[str] = set()
    needs_fallback: list[bool] = []
    result: list[str | None] = []
    for tool_id, occurred_at in pairs:
        if not tool_id:
            result.append(None)
            needs_fallback.append(False)
            continue
        selected: ToolVersion | None = None
        for version in by_tool.get(tool_id, ()):
            if version.published_at is not None and version.published_at <= occurred_at:
                selected = version
            else:
                break
        if selected is not None:
            result.append(selected.domain_id)
            needs_fallback.append(False)
        else:
            unresolved.add(tool_id)
            result.append(None)
            needs_fallback.append(True)
    if unresolved:
        fallback = dict(
            db.execute(
                select(Tool.id, Tool.domain_id).where(Tool.id.in_(unresolved))
            ).all()
        )
        result = [
            fallback.get(tool_id) if missing else domain
            for (tool_id, _occurred_at), domain, missing in zip(
                pairs, result, needs_fallback
            )
        ]
    return result


def department_path(db: OrmSession, department_id: str | None) -> list[str]:
    if not department_id:
        return []
    department = db.get(Department, department_id)
    return list(department.path_ids or []) if department is not None else [department_id]
