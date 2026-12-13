"""Read-side catalog helpers shared by search, rankings and dashboards."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..models import Department, Person, Tool
from . import access, orgtree


def audience_visible(
    tool: Tool,
    viewer_dept_id: str | None,
    departments: list[Department],
) -> bool:
    if not viewer_dept_id:
        return False
    mode = tool.audience_mode
    if mode == "ORG":
        return True
    if mode == "OWNER_ONLY":
        return viewer_dept_id == tool.owner_dept_id
    if mode == "OWNER_TREE":
        return viewer_dept_id == tool.owner_dept_id or tool.owner_dept_id in orgtree.ancestor_ids(
            departments, viewer_dept_id
        )
    if mode == "SELECTED":
        return viewer_dept_id == tool.owner_dept_id or viewer_dept_id in (
            tool.audience_department_ids or []
        )
    return False


def visible_listed(
    db: OrmSession,
    person: Person,
    department: Department | None = None,
) -> list[Tool]:
    rows = list(
        db.scalars(
            select(Tool).where(Tool.org_id == person.org_id, Tool.status == "LISTED")
        ).all()
    )
    if department is None:
        department = access.primary_department(db, person)
    if department is None:
        return []
    departments = orgtree.all_departments(db, person.org_id)
    return [row for row in rows if audience_visible(row, department.id, departments)]


def creators(db: OrmSession, tools: list[Tool]) -> dict[str, Person]:
    ids = {row.creator_id for row in tools}
    if not ids:
        return {}
    rows = db.scalars(select(Person).where(Person.id.in_(ids))).all()
    return {row.id: row for row in rows}
