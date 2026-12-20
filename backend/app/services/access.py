"""Authorization primitives.

Granted actions come from exactly one effective assignment. Person-level
browsing uses the employee's primary department; management views must name an
assignment explicitly. Resource visibility additionally requires the tool to
be listed and the audience policy to include the viewer's primary department.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as OrmSession

from ..constants import TEMPLATE_CAPABILITY, TEMPLATE_COMPONENTS
from ..errors import forbidden
from ..models import (
    Approval,
    Assignment,
    Department,
    Membership,
    Person,
    Role,
    Tool,
    Transfer,
)
from ..timeutil import now_utc
from . import orgtree

# Organization-wide configuration permissions are reserved for the root
# department minister (ROOT scope); department-level ministers inherit all
# operational permissions inside their own subtree.
GLOBAL_PERMISSIONS = frozenset(
    {
        "role.create",
        "role.rename",
        "role.policy.manage",
        "role.disable",
        "domains.manage",
        "assignment.manage",
        "app.manage",
    }
)


# --- employment ----------------------------------------------------------


def active_membership(
    db: OrmSession,
    person_id: str,
    at: datetime | None = None,
    org_id: str | None = None,
) -> Membership | None:
    moment = at or now_utc()
    stmt = select(Membership).where(
        Membership.person_id == person_id,
        Membership.is_primary.is_(True),
        Membership.valid_from <= moment,
        or_(Membership.valid_to.is_(None), Membership.valid_to > moment),
    )
    if org_id:
        stmt = stmt.where(Membership.org_id == org_id)
    rows = db.scalars(stmt.order_by(Membership.valid_from.desc())).all()
    return rows[0] if rows else None


def primary_department(db: OrmSession, person: Person, at: datetime | None = None) -> Department | None:
    membership = active_membership(db, person.id, at, person.org_id)
    if membership is None:
        return None
    return db.get(Department, membership.department_id)


def person_status(db: OrmSession, person: Person) -> str:
    if person.status != "ACTIVE":
        return person.status
    if active_membership(db, person.id, None, person.org_id) is None:
        return "UNASSIGNED"
    return "ACTIVE"


def require_active_employment(db: OrmSession, person: Person) -> Department:
    status = person_status(db, person)
    if status == "DISABLED":
        raise forbidden("账号已停用。", "ACCOUNT_DISABLED")
    if status == "UNASSIGNED":
        raise forbidden("你的主属部门尚未分配，暂不能执行该操作。", "PRIMARY_MEMBERSHIP_REQUIRED")
    department = primary_department(db, person)
    if department is None:
        raise forbidden("你的主属部门尚未分配，暂不能执行该操作。", "PRIMARY_MEMBERSHIP_REQUIRED")
    return department


# --- assignments ---------------------------------------------------------


def assignment_effective(assignment: Assignment, at: datetime | None = None) -> bool:
    moment = at or now_utc()
    if assignment.revoked_at is not None:
        return False
    if assignment.valid_from > moment:
        return False
    if assignment.valid_to is not None and assignment.valid_to <= moment:
        return False
    return True


def active_assignments(
    db: OrmSession,
    person_id: str,
    org_id: str,
    at: datetime | None = None,
) -> list[Assignment]:
    moment = at or now_utc()
    rows = db.scalars(
        select(Assignment).where(
            Assignment.org_id == org_id,
            Assignment.person_id == person_id,
            Assignment.valid_from <= moment,
            or_(Assignment.valid_to.is_(None), Assignment.valid_to > moment),
            Assignment.revoked_at.is_(None),
        )
    ).all()
    return [row for row in rows if assignment_effective(row, moment)]


def roles_by_id(db: OrmSession, assignments: list[Assignment]) -> dict[str, Role]:
    ids = {row.role_id for row in assignments}
    if not ids:
        return {}
    rows = db.scalars(select(Role).where(Role.id.in_(ids))).all()
    return {row.id: row for row in rows}


def active_role(role: Role | None) -> bool:
    return role is not None and role.status == "ACTIVE"


def assignment_scope_departments(
    db: OrmSession,
    assignment: Assignment,
    departments: list[Department] | None = None,
) -> set[str]:
    rows = departments if departments is not None else orgtree.all_departments(db, assignment.org_id)
    if assignment.scope_kind == "SELF":
        return set()
    if assignment.scope_kind == "ROOT":
        root = orgtree.root_department(rows)
        return orgtree.subtree_ids(rows, root.id) if root else set()
    if assignment.scope_kind == "DEPARTMENT":
        if assignment.include_descendants:
            return orgtree.subtree_ids(rows, assignment.scope_id)
        return {assignment.scope_id}
    return set()


def assignment_covers_department(
    db: OrmSession,
    assignment: Assignment,
    department_id: str,
    departments: list[Department] | None = None,
) -> bool:
    if assignment.scope_kind == "ROOT":
        return True
    if assignment.scope_kind == "DEPARTMENT":
        if department_id == assignment.scope_id:
            return True
        if not assignment.include_descendants:
            return False
        rows = departments if departments is not None else orgtree.all_departments(db, assignment.org_id)
        return assignment.scope_id in orgtree.ancestor_ids(rows, department_id)
    return False


def scope_label(db: OrmSession, assignment: Assignment) -> str:
    """Always derive the label from the current department name.

    Persisted labels become stale after a department rename; the audit trail
    keeps the historical text, but live views must show the current name.
    """
    if assignment.scope_kind == "SELF":
        return "本人"
    if assignment.scope_kind == "ROOT":
        departments = orgtree.all_departments(db, assignment.org_id)
        root = orgtree.root_department(departments)
        return root.name if root is not None else "全组织"
    row = db.get(Department, assignment.scope_id)
    if row is None:
        return "未命名范围"
    return f"{row.name}及下级" if assignment.include_descendants else row.name


def assignment_has_permission(
    db: OrmSession, assignment: Assignment, permission: str
) -> bool:
    if not assignment_effective(assignment):
        return False
    role = db.get(Role, assignment.role_id)
    return active_role(role) and permission in (role.permission_keys or [])


def _assignment_pairs(db: OrmSession, person: Person) -> list[tuple[Assignment, Role]]:
    assignments = active_assignments(db, person.id, person.org_id)
    roles = roles_by_id(db, assignments)
    pairs: list[tuple[Assignment, Role]] = []
    for assignment in assignments:
        role = roles.get(assignment.role_id)
        if active_role(role):
            pairs.append((assignment, role))  # type: ignore[arg-type]
    return pairs


def permission_keys_for(db: OrmSession, person: Person) -> list[str]:
    keys: list[str] = []
    for _assignment, role in _assignment_pairs(db, person):
        for key in role.permission_keys:
            if key not in keys:
                keys.append(key)
    return keys


def permission_assignments(
    db: OrmSession,
    person: Person,
    permission: str,
    *,
    department_id: str | None = None,
    root_only: bool = False,
) -> list[Assignment]:
    result: list[Assignment] = []
    departments = orgtree.all_departments(db, person.org_id)
    for assignment, role in _assignment_pairs(db, person):
        if permission not in role.permission_keys:
            continue
        if root_only and assignment.scope_kind != "ROOT":
            continue
        if department_id and not assignment_covers_department(db, assignment, department_id, departments):
            continue
        result.append(assignment)
    # Prefer the narrowest applicable scope for deterministic audit attribution.
    result.sort(key=lambda row: (0 if row.scope_kind == "DEPARTMENT" else 1, row.scope_kind, row.id))
    return result


def require_permission(
    db: OrmSession,
    person: Person,
    permission: str,
    *,
    assignment_id: str | None = None,
    department_id: str | None = None,
    root_only: bool = False,
) -> Assignment:
    global_only = root_only or permission in GLOBAL_PERMISSIONS
    if assignment_id:
        assignment = db.get(Assignment, assignment_id)
        if (
            assignment is None
            or assignment.person_id != person.id
            or assignment.org_id != person.org_id
            or not assignment_effective(assignment)
        ):
            raise forbidden("当前任职已失效或不属于你。", "ASSIGNMENT_INVALID")
        role = db.get(Role, assignment.role_id)
        if not active_role(role) or permission not in (role.permission_keys if role else []):
            raise forbidden("当前任职无权执行该操作。")
        if department_id and not assignment_covers_department(db, assignment, department_id):
            raise forbidden("该操作超出当前任职范围。", "OUT_OF_SCOPE")
        if global_only and assignment.scope_kind != "ROOT":
            raise forbidden("该操作需要部门树更高层级的任职。", "OUT_OF_SCOPE")
        return assignment

    candidates = permission_assignments(
        db, person, permission, department_id=department_id, root_only=global_only
    )
    if not candidates:
        raise forbidden()
    return candidates[0]


def require_any_permission(
    db: OrmSession,
    person: Person,
    permissions: tuple[str, ...] | list[str] | set[str],
    *,
    assignment_id: str | None = None,
) -> Assignment:
    """Require one of several non-global permissions on a single assignment."""
    wanted = set(permissions)
    if assignment_id:
        assignment = db.get(Assignment, assignment_id)
        if (
            assignment is None
            or assignment.person_id != person.id
            or assignment.org_id != person.org_id
            or not assignment_effective(assignment)
        ):
            raise forbidden("当前任职已失效或不属于你。", "ASSIGNMENT_INVALID")
        role = db.get(Role, assignment.role_id)
        if not active_role(role) or not (wanted & set((role.permission_keys if role else []) or [])):
            raise forbidden("当前任职无权执行该操作。")
        return assignment

    candidates: dict[str, Assignment] = {}
    for permission in wanted:
        for row in permission_assignments(db, person, permission):
            candidates[row.id] = row
    if not candidates:
        raise forbidden()
    return sorted(
        candidates.values(),
        key=lambda row: (0 if row.scope_kind == "DEPARTMENT" else 1, row.scope_kind, row.id),
    )[0]


def has_permission_for_department(
    db: OrmSession, person: Person, permission: str, department_id: str
) -> Assignment | None:
    candidates = permission_assignments(
        db, person, permission, department_id=department_id
    )
    return candidates[0] if candidates else None


# --- views ---------------------------------------------------------------


def components_for(template_key: str) -> list[str]:
    return list(TEMPLATE_COMPONENTS.get(template_key, ()))


def effective_capabilities(assignment: Assignment, role: Role) -> list[str]:
    keys = list(role.permission_keys or [])
    if assignment.scope_kind != "ROOT":
        keys = [key for key in keys if key not in GLOBAL_PERMISSIONS]
    return keys


def components_for_assignment(template_key: str, assignment: Assignment, role: Role) -> list[str]:
    components = components_for(template_key)
    capabilities = set(effective_capabilities(assignment, role))
    if template_key == "department" and "stats.compare" not in capabilities:
        components = [item for item in components if item != "compare"]
    if template_key == "organization" and "stats.compare" not in capabilities:
        components = [item for item in components if item != "department_compare"]
    if template_key == "platform" and "audit.read" not in capabilities:
        components = [item for item in components if item != "audit"]
    return components


def assignment_contexts(db: OrmSession, person: Person) -> list[dict]:
    contexts: list[dict] = []
    for assignment, role in _assignment_pairs(db, person):
        contexts.append(
            {
                "assignment_id": assignment.id,
                "role_id": role.id,
                "display_name": role.display_name,
                "management_name": role.management_name,
                "scope_kind": assignment.scope_kind,
                "scope_id": assignment.scope_id,
                "scope_label": scope_label(db, assignment),
                "include_descendants": assignment.include_descendants,
                "capabilities": effective_capabilities(assignment, role),
                "templates": [
                    key
                    for key in (role.template_keys or [])
                    if template_allowed(role, key)
                    and not (key in {"personal", "creator"} and assignment.scope_kind != "SELF")
                    and not (
                        key == "organization" and assignment.scope_kind != "ROOT"
                    )
                    and not (
                        key == "department" and assignment.scope_kind == "ROOT"
                    )
                ],
                "revision": assignment.revision,
            }
        )
    order = {"ROOT": 0, "DEPARTMENT": 1, "SELF": 2}
    contexts.sort(key=lambda item: (order.get(item["scope_kind"], 9), item["assignment_id"]))
    return contexts


def template_allowed(role: Role, template_key: str) -> bool:
    if template_key == "personal":
        return "personal" in role.template_keys
    if template_key not in role.template_keys:
        return False
    capability = TEMPLATE_CAPABILITY.get(template_key)
    return capability is None or capability in role.permission_keys


def person_has_tools(db: OrmSession, person: Person) -> bool:
    """Any employee who created or maintains a tool gets a personal operations view."""
    return bool(
        db.scalar(
            select(func.count(Tool.id)).where(
                Tool.org_id == person.org_id,
                or_(Tool.creator_id == person.id, Tool.maintainer_id == person.id),
            )
        )
        or 0
    )


def views_for(db: OrmSession, person: Person) -> list[dict]:
    items: list[dict] = []
    self_assignment: tuple[Assignment, Role] | None = None
    for assignment, role in _assignment_pairs(db, person):
        if assignment.scope_kind == "SELF" and self_assignment is None:
            self_assignment = (assignment, role)
        for template_key in role.template_keys:
            if not template_allowed(role, template_key):
                continue
            if template_key in {"personal", "creator"} and assignment.scope_kind != "SELF":
                continue
            if template_key not in {"personal", "creator"} and assignment.scope_kind == "SELF":
                continue
            if template_key == "organization" and assignment.scope_kind != "ROOT":
                continue
            if template_key == "department" and assignment.scope_kind == "ROOT":
                continue
            label = scope_label(db, assignment)
            if template_key == "personal":
                label = "本人"
            view = {
                "assignment_id": assignment.id,
                "role_id": role.id,
                "display_name": role.display_name,
                "template_key": template_key,
                "scope_kind": assignment.scope_kind,
                "scope_id": assignment.scope_id,
                "scope_label": label,
                "include_descendants": assignment.include_descendants,
                "components": components_for_assignment(template_key, assignment, role),
                "actions": effective_capabilities(assignment, role),
                "etag": f'"{assignment.revision}"',
            }
            if assignment.scope_kind == "SELF":
                view.pop("include_descendants")
            items.append(view)
    if (
        self_assignment is not None
        and not any(item["template_key"] == "creator" for item in items)
        and person_has_tools(db, person)
    ):
        assignment, role = self_assignment
        actions = effective_capabilities(assignment, role)
        if "tool.stats.own" not in actions:
            actions.append("tool.stats.own")
        items.append(
            {
                "assignment_id": assignment.id,
                "role_id": role.id,
                "display_name": role.display_name,
                "template_key": "creator",
                "scope_kind": "SELF",
                "scope_id": person.id,
                "scope_label": "本人",
                "components": components_for_assignment("creator", assignment, role),
                "actions": actions,
                "etag": f'"{assignment.revision}"',
            }
        )
    order = {key: index for index, key in enumerate(TEMPLATE_CAPABILITY)}
    items.sort(key=lambda item: (0 if item["template_key"] == "personal" else 1, order.get(item["template_key"], 99), item["assignment_id"]))
    return items


def resolve_view(
    db: OrmSession, person: Person, assignment_id: str, template_key: str
) -> tuple[Assignment, Role]:
    assignment = db.get(Assignment, assignment_id)
    if (
        assignment is None
        or assignment.person_id != person.id
        or not assignment_effective(assignment)
    ):
        raise forbidden("当前视角已失效，请刷新可用视角。", "VIEW_UNAVAILABLE")
    role = db.get(Role, assignment.role_id)
    if not active_role(role):
        raise forbidden("当前视角的角色已停用。", "VIEW_UNAVAILABLE")
    dynamic_creator = (
        template_key == "creator"
        and assignment.scope_kind == "SELF"
        and person_has_tools(db, person)
    )
    if not template_allowed(role, template_key) and not dynamic_creator:  # type: ignore[arg-type]
        raise forbidden("当前任职不包含该工作台。", "VIEW_UNAVAILABLE")
    if template_key == "personal" and assignment.scope_kind != "SELF":
        raise forbidden("个人工作台只能使用本人任职。", "VIEW_UNAVAILABLE")
    if template_key == "creator" and assignment.scope_kind != "SELF":
        raise forbidden("创作者工作台只能使用本人任职。", "VIEW_UNAVAILABLE")
    if template_key not in {"personal", "creator"} and assignment.scope_kind == "SELF":
        raise forbidden("该工作台需要管理范围任职。", "VIEW_UNAVAILABLE")
    if template_key == "organization" and assignment.scope_kind != "ROOT":
        raise forbidden("组织驾驶舱仅对根部门部长开放。", "VIEW_UNAVAILABLE")
    if template_key == "department" and assignment.scope_kind == "ROOT":
        raise forbidden("部门驾驶舱需使用具体部门任职。", "VIEW_UNAVAILABLE")
    if assignment.scope_kind == "DEPARTMENT":
        department = db.get(Department, assignment.scope_id)
        if department is None or department.status != "ACTIVE":
            raise forbidden("视角范围已停用。", "VIEW_UNAVAILABLE")
    return assignment, role  # type: ignore[return-value]


# --- audience ------------------------------------------------------------


def audience_departments(
    db: OrmSession,
    mode: str,
    owner_dept_id: str,
    selected_ids: list[str] | None = None,
    departments: list[Department] | None = None,
) -> set[str]:
    owner = db.get(Department, owner_dept_id)
    if owner is None:
        return set()
    if departments is None:
        departments = orgtree.all_departments(db, owner.org_id)
    if mode == "OWNER_ONLY":
        return {owner_dept_id}
    if mode == "OWNER_TREE":
        return orgtree.subtree_ids(departments, owner_dept_id)
    if mode == "SELECTED":
        valid = {row.id for row in departments if row.status == "ACTIVE"}
        return {owner_dept_id} | {item for item in (selected_ids or []) if item in valid}
    root = orgtree.root_department(departments)
    return orgtree.subtree_ids(departments, root.id) if root else {owner_dept_id}


def department_visible_under(
    db: OrmSession,
    mode: str,
    owner_dept_id: str,
    selected_ids: list[str] | None,
    viewer_dept_id: str | None,
    departments: list[Department] | None = None,
) -> bool:
    """Department-tree visibility: ancestors see everything their descendants see.

    A viewer department can access a resource when its subtree intersects the
    resource's audience departments. This makes visibility top-down (the root
    department sees the whole tree; a parent department sees its children) while
    keeping audience rules (OWNER_ONLY / OWNER_TREE / SELECTED / ORG) intact.
    """
    if not viewer_dept_id:
        return False
    owner = next(
        (row for row in departments or [] if row.id == owner_dept_id), None
    )
    if owner is None:
        owner = db.get(Department, owner_dept_id)
    if owner is None:
        return False
    if departments is None:
        departments = orgtree.all_departments(db, owner.org_id)
    if mode == "ORG":
        return True
    targets = audience_departments(
        db, mode, owner_dept_id, selected_ids, departments=departments
    )
    viewer_subtree = orgtree.subtree_ids(departments, viewer_dept_id)
    return bool(targets & viewer_subtree)


def is_tool_owner(tool: Tool, person: Person) -> bool:
    return person.id in {tool.creator_id, tool.maintainer_id}


def is_tool_maintainer(tool: Tool, person: Person) -> bool:
    return person.id == tool.maintainer_id


def tool_visible(
    db: OrmSession,
    tool: Tool,
    person: Person,
    department: Department | None = None,
    departments: list[Department] | None = None,
) -> bool:
    if tool.status != "LISTED":
        if person.id == tool.maintainer_id:
            return True
        # A creator sees their own never-listed draft; after transfer the old
        # creator keeps only the public attribution, not private access.
        return tool.first_listed_at is None and person.id == tool.creator_id
    if department is None:
        department = primary_department(db, person)
    if department is None:
        return False
    return department_visible_under(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        department.id,
        departments,
    )


def version_visible(
    db: OrmSession,
    tool: Tool,
    version,
    person: Person,
    department: Department | None = None,
    departments: list[Department] | None = None,
) -> bool:
    if person.id == tool.maintainer_id:
        return True
    if version.state != "APPROVED":
        return False
    if not tool_visible(db, tool, person, department, departments):
        return False
    if department is None:
        department = primary_department(db, person)
    if department is None:
        return False
    return department_visible_under(
        db,
        version.audience_mode,
        tool.owner_dept_id,
        list(version.audience_department_ids or []),
        department.id,
        departments,
    )


# --- approvals -----------------------------------------------------------


def approval_scope_for_audience(
    db: OrmSession, org_id: str, owner_dept_id: str, mode: str, selected_ids: list[str] | None
) -> tuple[str, str, str]:
    departments = orgtree.all_departments(db, org_id)
    targets = audience_departments(db, mode, owner_dept_id, selected_ids)
    node_id = orgtree.lca(departments, targets) or owner_dept_id
    node = db.get(Department, node_id)
    if node is None:
        node_id = owner_dept_id
        node = db.get(Department, owner_dept_id)
    root = orgtree.root_department(departments)
    if node is not None and root is not None and node.id == root.id:
        return "ROOT", node.id, "全组织"
    return "DEPARTMENT", node_id, node.name if node else "未命名范围"


def _audience_dept_items(departments: list[Department], ids: set[str]) -> list[dict]:
    rows = orgtree.index(departments)
    items = []
    for dept_id in ids:
        row = rows.get(dept_id)
        if row is None or row.status != "ACTIVE":
            continue
        items.append(
            {
                "id": row.id,
                "name": row.name,
                "path_label": " / ".join(orgtree.path_labels(departments, row.id)),
            }
        )
    items.sort(key=lambda item: item["path_label"])
    return items


def audience_summary(
    db: OrmSession,
    mode: str,
    owner_dept_id: str,
    selected_ids: list[str] | None,
    *,
    revision: int = 1,
    departments: list[Department] | None = None,
) -> dict:
    """Single source of truth for shared-reader cards, previews and details.

    D1 pilot policy: readers are direct audience departments plus their
    ancestors (upper-level inheritance). Approval scope is computed from the
    direct audience only; inherited readers are shown explicitly so nobody
    mistakes an ancestor's read access for an approval right or a share target.
    """
    owner = db.get(Department, owner_dept_id)
    org_id = owner.org_id if owner is not None else ""
    rows = departments if departments is not None else orgtree.all_departments(db, org_id)
    direct_ids = audience_departments(db, mode, owner_dept_id, selected_ids, rows)
    inherited_ids: set[str] = set()
    for dept_id in direct_ids:
        for ancestor in orgtree.ancestor_ids(rows, dept_id, include_self=False):
            if ancestor not in direct_ids:
                inherited_ids.add(ancestor)
    index = orgtree.index(rows)
    active_inherited = {
        dept_id
        for dept_id in inherited_ids
        if dept_id in index and index[dept_id].status == "ACTIVE"
    }
    direct_items = _audience_dept_items(rows, direct_ids)
    inherited_items = _audience_dept_items(rows, active_inherited)
    scope_kind, scope_id, scope_label = approval_scope_for_audience(
        db, org_id, owner_dept_id, mode, selected_ids
    )
    mode_labels = {
        "OWNER_ONLY": "本部门直接共享",
        "OWNER_TREE": "本部门及下级",
        "SELECTED": "本部门及指定部门（仅所选节点）",
        "ORG": "全组织",
    }
    direct_label = mode_labels.get(mode, mode)
    if mode == "SELECTED" and direct_items:
        direct_label = "、".join(item["name"] for item in direct_items)
    inherited_label = (
        "上级成员也可见：" + "、".join(item["name"] for item in inherited_items)
        if inherited_items
        else ""
    )
    selected = list(dict.fromkeys(selected_ids or []))
    return {
        "policy_version": "D1-inherit-v1",
        "mode": mode,
        "owner_department": (
            {"id": owner.id, "name": owner.name, "path_label": " / ".join(orgtree.path_labels(rows, owner.id))}
            if owner is not None
            else None
        ),
        "direct_label": direct_label,
        "inherited_label": inherited_label,
        "has_inherited_readers": bool(inherited_items),
        "selection_revision": revision,
        "selected_ids": selected,
        "direct_departments": direct_items,
        "inherited_departments": inherited_items,
        "approval_scope": {"kind": scope_kind, "id": scope_id, "label": scope_label},
    }


def _excluded_reviewers(db: OrmSession, approval: Approval) -> set[str]:
    tool = db.get(Tool, approval.tool_id)
    excluded = {approval.submitted_by_id}
    if tool is not None:
        excluded.update({tool.creator_id, tool.maintainer_id})
    if approval.subject_type == "TRANSFER" and approval.transfer_id:
        transfer = db.get(Transfer, approval.transfer_id)
        if transfer is not None:
            excluded.update(
                {
                    transfer.from_maintainer_id,
                    transfer.to_maintainer_id,
                    transfer.created_by_id,
                }
            )
    return excluded


def reviewer_candidates(db: OrmSession, approval: Approval) -> list[tuple[Assignment, Person]]:
    excluded = _excluded_reviewers(db, approval)
    departments = orgtree.all_departments(db, approval.org_id)
    rows = db.execute(
        select(Assignment, Role, Person)
        .join(Role, Role.id == Assignment.role_id)
        .join(Person, Person.id == Assignment.person_id)
        .where(
            Assignment.org_id == approval.org_id,
            Assignment.revoked_at.is_(None),
            Role.status == "ACTIVE",
            Person.status == "ACTIVE",
        )
    ).all()
    moment = now_utc()
    candidates: list[tuple[Assignment, Person]] = []
    for assignment, role, person in rows:
        if not assignment_effective(assignment, moment):
            continue
        if "release.review" not in role.permission_keys:
            continue
        if person.id in excluded:
            continue
        if not assignment_covers_department(db, assignment, approval.scope_id, departments):
            continue
        if active_membership(db, person.id, None, approval.org_id) is None:
            continue
        candidates.append((assignment, person))
    candidates.sort(key=lambda pair: (0 if pair[0].scope_kind == "DEPARTMENT" else 1, pair[0].id))
    return candidates


def find_reviewer(db: OrmSession, approval: Approval) -> Person | None:
    candidates = reviewer_candidates(db, approval)
    return candidates[0][1] if candidates else None


def can_review(db: OrmSession, person: Person, approval: Approval) -> Assignment:
    for assignment, candidate in reviewer_candidates(db, approval):
        if candidate.id == person.id:
            return assignment
    raise forbidden("该审批任务不在你的审核范围内，或你属于需回避的人员。", "REVIEW_FORBIDDEN")


def review_scope_covers(db: OrmSession, assignment: Assignment, approval: Approval) -> bool:
    return assignment_covers_department(db, assignment, approval.scope_id)
