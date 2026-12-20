"""Read-side catalog helpers shared by search, rankings and dashboards."""
from __future__ import annotations
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session as OrmSession
from ..models import Department, Person, Tool
from . import access, orgtree


def audience_visible(
    db: OrmSession,
    tool: Tool,
    viewer_dept_id: str | None,
    departments: list[Department],
) -> bool:
    """Apply the same D1 audience policy as detail and download access.

    Catalog/search must not use a separate top-down approximation: otherwise
    a result can appear in search while the detail endpoint rejects it (or the
    reverse).  ``department_visible_under`` reads the connection-scoped
    inheritance policy, defaulting to the strict baseline.
    """
    return access.department_visible_under(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        viewer_dept_id,
        departments,
    )


def visible_listed(
    db: OrmSession,
    person: Person,
    department: Department | None = None,
    *,
    departments: list[Department] | None = None,
) -> list[Tool]:
    if department is None:
        department = access.primary_department(db, person, departments=departments)
    if department is None:
        return []
    if departments is None:
        departments = orgtree.all_departments(db, person.org_id)
    index = orgtree.index(departments)
    viewer = index.get(department.id)
    if viewer is None:
        return []
    base = select(Tool).where(Tool.org_id == person.org_id, Tool.status == "LISTED")
    if db.info.get("audience_inheritance_policy", "strict") != "strict":
        rows = list(db.scalars(base).all())
        return [row for row in rows if audience_visible(db, row, viewer.id, departments)]

    reachable_owners: set[str] = {viewer.id}
    if viewer.status == "ACTIVE":
        current = viewer
        while current.parent_id and current.parent_id in index:
            parent = index[current.parent_id]
            reachable_owners.add(parent.id)
            if parent.status != "ACTIVE":
                break
            current = parent
    conditions = [
        and_(Tool.audience_mode == "OWNER_ONLY", Tool.owner_dept_id == viewer.id),
        and_(
            Tool.audience_mode == "OWNER_TREE",
            Tool.owner_dept_id.in_(reachable_owners),
        ),
        Tool.audience_mode == "SELECTED",
    ]
    if viewer.status == "ACTIVE":
        conditions.append(Tool.audience_mode == "ORG")
    rows = list(
        db.scalars(
            base.where(Tool.owner_dept_id.in_(list(index)), or_(*conditions))
        ).all()
    )
    selected: list[Tool] = []
    for row in rows:
        if row.audience_mode != "SELECTED":
            selected.append(row)
        elif row.owner_dept_id == viewer.id or (
            viewer.status == "ACTIVE"
            and viewer.id in (row.audience_department_ids or [])
        ):
            selected.append(row)
    return selected


def creators(db: OrmSession, tools: list[Tool]) -> dict[str, Person]:
    ids = {row.creator_id for row in tools}
    if not ids:
        return {}
    rows = db.scalars(select(Person).where(Person.id.in_(ids))).all()
    return {row.id: row for row in rows}
