"""Department tree helpers computed from the current table state."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..models import Department


def all_departments(db: OrmSession, org_id: str) -> list[Department]:
    return list(
        db.scalars(
            select(Department)
            .where(Department.org_id == org_id)
            .order_by(Department.path_ids, Department.id)
        ).all()
    )


def index(departments: list[Department]) -> dict[str, Department]:
    return {row.id: row for row in departments}


def children_map(departments: list[Department]) -> dict[str | None, list[Department]]:
    result: dict[str | None, list[Department]] = {}
    for row in departments:
        result.setdefault(row.parent_id, []).append(row)
    return result


def subtree_ids(departments: list[Department], root_id: str, include_self: bool = True) -> set[str]:
    children = children_map(departments)
    found: set[str] = set()
    stack = [root_id]
    while stack:
        current = stack.pop()
        if current in found:
            continue
        found.add(current)
        for child in children.get(current, []):
            if child.status == "ACTIVE" or child.id == root_id:
                stack.append(child.id)
    if not include_self:
        found.discard(root_id)
    return found


def ancestor_ids(departments: list[Department], dept_id: str, include_self: bool = True) -> list[str]:
    return _ancestor_ids(index(departments), dept_id, include_self)


def _ancestor_ids(
    rows: dict[str, Department], dept_id: str, include_self: bool = True
) -> list[str]:
    chain: list[str] = []
    current = rows.get(dept_id)
    if include_self and current is not None:
        chain.append(current.id)
    while current is not None and current.parent_id:
        chain.append(current.parent_id)
        current = rows.get(current.parent_id)
    return chain


def is_ancestor(departments: list[Department], candidate: str, dept_id: str) -> bool:
    return candidate in ancestor_ids(departments, dept_id, include_self=True)


def lca(departments: list[Department], ids: set[str]) -> str | None:
    """Lowest common ancestor of the given department IDs."""
    if not ids:
        return None
    rows = index(departments)
    chains = [_ancestor_ids(rows, dept_id, include_self=True) for dept_id in ids]
    if not chains:
        return None
    common = set(chains[0])
    for chain in chains[1:]:
        common &= set(chain)
    for dept_id in chains[0]:
        if dept_id in common:
            return dept_id
    root_candidates = [dept_id for dept_id, row in rows.items() if row.parent_id is None]
    return root_candidates[0] if root_candidates else None


def root_department(departments: list[Department]) -> Department | None:
    for row in departments:
        if row.parent_id is None:
            return row
    return None


def depth(departments: list[Department], dept_id: str) -> int:
    return len(ancestor_ids(departments, dept_id, include_self=True)) - 1


def path_labels(departments: list[Department], dept_id: str) -> list[str]:
    rows = index(departments)
    return [rows[dept_id].name for dept_id in reversed(_ancestor_ids(rows, dept_id))]
