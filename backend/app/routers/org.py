"""Organization tree, memberships, transfers and assignments."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, forbidden, invalid, not_found
from ..models import (
    Application,
    Approval,
    Assignment,
    Department,
    Membership,
    Person,
    Role,
    Tool,
)
from ..schemas import (
    AssignmentCreate,
    DepartmentCreate,
    DepartmentPatch,
    MembershipCreate,
    MembershipTransfer,
    MembershipTransferPreview,
    MovePreview,
    MoveRequest,
    ReasonRequest,
)
from ..serializers import brief_department, brief_person
from ..services import access, audit, orgtree, pagination, preview, score
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, require_if_match
from ..services.validation import (
    normalize_key,
    parse_time,
    validate_department_code,
    validate_department_name,
)
from ..timeutil import iso, now_utc, overlaps

router = APIRouter(tags=["organization"])


# --- helpers -------------------------------------------------------------


def _departments(db: OrmSession, org_id: str, *, include_inactive: bool = False) -> list[Department]:
    stmt = select(Department).where(Department.org_id == org_id)
    if not include_inactive:
        stmt = stmt.where(Department.status == "ACTIVE")
    return list(db.scalars(stmt.order_by(Department.path_ids, Department.id)).all())


def _require_department(
    db: OrmSession, department_id: str, person: Person, *, lock: bool = False
) -> Department:
    row = lock_row(db, Department, department_id) if lock else db.get(Department, department_id)
    if row is None or row.org_id != person.org_id:
        raise not_found("部门不存在或不可见。")
    return row


def _dept_payload(db: OrmSession, row: Department, tz: str, departments: list[Department] | None = None) -> dict:
    rows = departments if departments is not None else _departments(db, row.org_id)
    has_children = any(child.parent_id == row.id for child in rows)
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "parent_id": row.parent_id,
        "path_ids": list(row.path_ids or []),
        "status": row.status,
        "has_children": has_children,
        "revision": row.revision,
        "etag": etag(row.revision),
        "updated_at": iso(row.updated_at, tz),
    }


def _department_catalog_revision(db: OrmSession, org_id: str) -> int:
    return int(
        db.scalar(
            select(func.coalesce(func.sum(Department.revision), 0)).where(
                Department.org_id == org_id
            )
        )
        or 0
    )


def _require_sibling_name_free(
    db: OrmSession, org_id: str, parent_id: str | None, name: str, exclude_id: str | None = None
) -> None:
    key = normalize_key(name)
    for row in _departments(db, org_id, include_inactive=True):
        if row.status != "ACTIVE" or row.parent_id != parent_id:
            continue
        if exclude_id and row.id == exclude_id:
            continue
        if row.normalized_name == key:
            raise conflict(
                "DEPARTMENT_NAME_TAKEN",
                "同一上级下已存在同名部门。",
                [{"path": "name", "message": "请使用不同的名称"}],
            )


def _subtree(db: OrmSession, department: Department) -> set[str]:
    rows = _departments(db, department.org_id)
    return orgtree.subtree_ids(rows, department.id)


def _active_memberships(db: OrmSession, org_id: str, department_ids: set[str], at: datetime) -> list[Membership]:
    if not department_ids:
        return []
    rows = db.scalars(
        select(Membership).where(
            Membership.org_id == org_id,
            Membership.is_primary.is_(True),
            Membership.department_id.in_(department_ids),
            Membership.valid_from <= at,
        )
    ).all()
    return [
        row
        for row in rows
        if row.valid_to is None or row.valid_to > at
    ]


def _role_summaries(db: OrmSession, person_id: str) -> list[dict]:
    assignments = access.active_assignments(db, person_id, db.get(Person, person_id).org_id)  # type: ignore[union-attr]
    roles = access.roles_by_id(db, assignments)
    result = []
    for assignment in assignments:
        role = roles.get(assignment.role_id)
        if role is None:
            continue
        result.append(
            {
                "assignment_id": assignment.id,
                "role_id": role.id,
                "display_name": role.display_name,
                "scope_label": access.scope_label(db, assignment),
                "scope_kind": assignment.scope_kind,
            }
        )
    # Management / extra roles first; the baseline SELF staff row stays last.
    result.sort(key=lambda item: (1 if item["scope_kind"] == "SELF" else 0, item["assignment_id"]))
    return result


def _count_dependencies(db: OrmSession, department: Department) -> dict[str, int]:
    subtree = _subtree(db, department)
    now = now_utc()
    members = len(_active_memberships(db, department.org_id, subtree, now))
    children = sum(
        1
        for row in _departments(db, department.org_id)
        if row.parent_id == department.id and row.id != department.id
    )
    assignments = 0
    for row in db.scalars(
        select(Assignment).where(Assignment.org_id == department.org_id)
    ).all():
        if row.scope_kind != "DEPARTMENT":
            continue
        if row.scope_id in subtree and access.assignment_effective(row, now):
            assignments += 1
    tools = int(
        db.scalar(
            select(func.count(Tool.id)).where(
                Tool.org_id == department.org_id, Tool.owner_dept_id.in_(subtree)
            )
        )
        or 0
    )
    applications = int(
        db.scalar(
            select(func.count(Application.id)).where(
                Application.org_id == department.org_id,
                Application.department_id.in_(subtree),
                Application.status == "ACTIVE",
            )
        )
        or 0
    )
    approvals = int(
        db.scalar(
            select(func.count(Approval.id)).where(
                Approval.org_id == department.org_id,
                Approval.scope_id.in_(subtree),
                Approval.state.in_(("OPEN", "UNASSIGNED")),
            )
        )
        or 0
    )
    return {
        "active_children": children,
        "active_members": members,
        "active_assignments": assignments,
        "owned_tools": tools,
        "active_applications": applications,
        "pending_approvals": approvals,
    }


def _may_manage(
    db: OrmSession, person: Person, department_id: str, permission: str, request: Request
) -> Assignment:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "管理请求必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    return access.require_permission(
        db,
        person,
        permission,
        assignment_id=assignment_id,
        department_id=department_id,
    )


def _readable_departments(
    db: OrmSession, person: Person, request: Request
) -> tuple[Assignment, list[Department]]:
    assignment = access.require_any_permission(
        db,
        person,
        ("departments.read", "directory.read"),
        assignment_id=request.headers.get("X-Assignment-Id"),
    )
    rows = _departments(db, person.org_id)
    allowed = access.assignment_scope_departments(db, assignment, rows)
    return assignment, [row for row in rows if row.id in allowed]


# --- departments ---------------------------------------------------------


@router.get("/departments")
def list_departments(
    request: Request,
    response: Response,
    parent_id: str | None = None,
    q: str | None = None,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    _assignment, accessible = _readable_departments(db, person, request)
    rows = accessible
    if parent_id is not None:
        rows = [row for row in rows if row.parent_id == parent_id]
    if q:
        key = normalize_key(q)
        rows = [
            row
            for row in rows
            if key in row.normalized_name or key in row.code.casefold()
        ]
    revision = _department_catalog_revision(db, person.org_id)
    response.headers["ETag"] = etag(revision)
    return {
        "items": [_dept_payload(db, row, settings.time_zone, accessible) for row in rows],
        "next_cursor": None,
        "total": len(rows),
    }


@router.get("/departments/options")
def list_department_options(
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    access.require_permission(
        db,
        person,
        "tools.create",
        assignment_id=request.headers.get("X-Assignment-Id"),
    )
    rows = _departments(db, person.org_id)
    return {
        "items": [
            {
                "id": row.id,
                "name": row.name,
                "parent_id": row.parent_id,
                "path_ids": list(row.path_ids or []),
            }
            for row in rows
        ],
        "next_cursor": None,
        "total": len(rows),
    }


@router.get("/departments/{department_id}/members")
def list_members(
    department_id: str,
    request: Request,
    include_descendants: bool = False,
    q: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    department = _require_department(db, department_id, person)
    access.require_permission(
        db,
        person,
        "directory.read",
        assignment_id=request.headers.get("X-Assignment-Id"),
        department_id=department.id,
    )
    subtree = _subtree(db, department) if include_descendants else {department.id}
    memberships = _active_memberships(db, person.org_id, subtree, now_utc())
    if q:
        key = normalize_key(q)
        memberships = [
            row
            for row in memberships
            if key in normalize_key(db.get(Person, row.person_id).display_name)  # type: ignore[union-attr]
        ]
    memberships.sort(key=lambda row: (db.get(Person, row.person_id).display_name, row.id))  # type: ignore[union-attr]
    fp = pagination.fingerprint(
        kind="department.members",
        department=department.id,
        include_descendants=include_descendants,
        q=q,
        person=person.id,
    )
    window, next_cursor = pagination.paginate(memberships, cursor, fp, limit)
    items = []
    for membership in window:
        member = db.get(Person, membership.person_id)
        member_department = db.get(Department, membership.department_id)
        items.append(
            {
                "person": brief_person(member),
                "job_title": member.job_title,
                "membership_id": membership.id,
                "department": brief_department(member_department),
                "roles": _role_summaries(db, membership.person_id),
                "valid_from": iso(membership.valid_from, settings.time_zone),
                "valid_to": iso(membership.valid_to, settings.time_zone),
                "etag": etag(membership.revision),
            }
        )
    return pagination.page_response(items, next_cursor, total=len(memberships))


@router.post("/departments", status_code=201)
def create_department(
    payload: DepartmentCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    parent = _require_department(db, payload.parent_id, person)
    if parent.status != "ACTIVE":
        raise invalid("上级部门已停用。", [{"path": "parent_id", "message": "请选择活动部门"}])
    assignment = _may_manage(db, person, parent.id, "departments.manage", request)
    name = validate_department_name(payload.name)
    code = validate_department_code(payload.code)
    _require_sibling_name_free(db, person.org_id, parent.id, name)
    if db.scalars(
        select(Department).where(
            Department.org_id == person.org_id, Department.code == code
        )
    ).first():
        raise conflict("DEPARTMENT_CODE_TAKEN", "部门编码已被使用。")
    from ..ids import new_id

    department_id = new_id("dep")
    row = Department(
        id=department_id,
        org_id=person.org_id,
        code=code,
        name=name,
        normalized_name=normalize_key(name),
        parent_id=parent.id,
        path_ids=list(parent.path_ids or []) + [department_id],
        revision=1,
    )
    db.add(row)
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="department.created",
        object_type="department",
        object_id=row.id,
        after={"name": name, "code": code, "parent_id": parent.id},
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(_department_catalog_revision(db, person.org_id))
    response.headers["Location"] = f"/api/v1/departments/{row.id}"
    return _dept_payload(db, row, settings.time_zone)


@router.patch("/departments/{department_id}")
def update_department(
    department_id: str,
    payload: DepartmentPatch,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    department = _require_department(db, department_id, person, lock=True)
    assignment = _may_manage(db, person, department.id, "departments.manage", request)
    if payload.name is None:
        raise invalid("只允许修改部门名称。")
    require_if_match(request, department.revision)
    name = validate_department_name(payload.name)
    _require_sibling_name_free(
        db, person.org_id, department.parent_id, name, exclude_id=department.id
    )
    before = department.name
    department.name = name
    department.normalized_name = normalize_key(name)
    department.revision += 1
    department.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="department.renamed",
        object_type="department",
        object_id=department.id,
        before={"name": before},
        after={"name": name},
        request_id=request.state.request_id,
    )
    db.commit()
    return _dept_payload(db, department, settings.time_zone)


@router.post("/departments/{department_id}/move-preview")
def move_preview(
    department_id: str,
    payload: MovePreview,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    department = _require_department(db, department_id, person)
    assignment = _may_manage(db, person, department.id, "departments.manage", request)
    target = _require_department(db, payload.new_parent_id, person)
    if target.status != "ACTIVE":
        raise invalid("目标上级已停用。")
    if target.id == department.parent_id:
        raise conflict("ALREADY_THERE", "目标上级与当前上级相同。")
    subtree = _subtree(db, department)
    if target.id in subtree:
        raise conflict("DEPARTMENT_CYCLE", "不能把部门移动到它自己或它的下级。")
    impact = {
        "members": int(
            db.scalar(
                select(func.count(Membership.id)).where(
                    Membership.org_id == person.org_id,
                    Membership.is_primary.is_(True),
                    Membership.department_id.in_(subtree),
                )
            )
            or 0
        ),
        "inherited_assignments": int(
            db.scalar(
                select(func.count(Assignment.id)).where(
                    Assignment.org_id == person.org_id,
                    Assignment.scope_kind == "DEPARTMENT",
                    Assignment.scope_id.in_(subtree),
                )
            )
            or 0
        ),
        "affected_tools": int(
            db.scalar(
                select(func.count(Tool.id)).where(
                    Tool.org_id == person.org_id, Tool.owner_dept_id.in_(subtree)
                )
            )
            or 0
        ),
        "pending_approvals": int(
            db.scalar(
                select(func.count(Approval.id)).where(
                    Approval.org_id == person.org_id,
                    Approval.scope_id.in_(subtree),
                    Approval.state.in_(["OPEN", "UNASSIGNED"]),
                )
            )
            or 0
        ),
    }
    preview_row = preview.create(
        db,
        settings,
        kind="move",
        actor=person,
        object_type="department",
        object_id=department.id,
        revision=department.revision,
        payload={"new_parent_id": target.id},
    )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="department.move_previewed",
        object_type="department",
        object_id=department.id,
        before={"parent_id": department.parent_id},
        after={"new_parent_id": target.id, "impact": impact},
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "preview_id": preview_row.id,
        "department_id": department.id,
        "new_parent_id": target.id,
        "revision": department.revision,
        "expires_at": iso(preview_row.expires_at, settings.time_zone),
        "impact": impact,
        "blockers": [],
        "can_execute": True,
    }


@router.post("/departments/{department_id}/move")
def move_department(
    department_id: str,
    payload: MoveRequest,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    department = _require_department(db, department_id, person, lock=True)
    assignment = _may_manage(db, person, department.id, "departments.manage", request)
    require_if_match(request, department.revision)
    preview_row = preview.consume(
        db,
        preview_id=payload.preview_id,
        kind="move",
        actor=person,
        object_id=department.id,
        revision=department.revision,
    )
    if preview_row.payload.get("new_parent_id") != payload.new_parent_id:
        raise ApiError(409, "PREVIEW_INVALID", "移动目标与预览不一致，请重新预览。")
    target = _require_department(db, payload.new_parent_id, person)
    if target.status != "ACTIVE":
        raise invalid("目标上级已停用。")
    subtree = _subtree(db, department)
    if target.id in subtree:
        raise conflict("DEPARTMENT_CYCLE", "不能把部门移动到它自己或它的下级。")
    old_parent = department.parent_id
    old_prefix = list(department.path_ids or [])
    new_prefix = list(target.path_ids or []) + [department.id]
    now = now_utc()
    for row in _departments(db, person.org_id, include_inactive=True):
        path = list(row.path_ids or [])
        if row.id == department.id or path[: len(old_prefix)] == old_prefix:
            row.path_ids = new_prefix + path[len(old_prefix):]
            row.updated_at = now
    department.parent_id = target.id
    department.revision += 1
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="department.moved",
        object_type="department",
        object_id=department.id,
        before={"parent_id": old_parent, "path_ids": old_prefix},
        after={"parent_id": target.id, "path_ids": new_prefix},
        reason=payload.reason or None,
        request_id=request.state.request_id,
    )
    db.commit()
    return _dept_payload(db, department, settings.time_zone)


@router.post("/departments/{department_id}/deactivate")
def deactivate_department(
    department_id: str,
    payload: ReasonRequest,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    department = _require_department(db, department_id, person, lock=True)
    assignment = _may_manage(db, person, department.id, "departments.manage", request)
    require_if_match(request, department.revision)
    blockers = {key: value for key, value in _count_dependencies(db, department).items() if value}
    if blockers:
        raise conflict(
            "DEPENDENCIES_REMAIN",
            "该部门仍有成员、下级、任职、资产或任务，不能停用。",
            details={"blockers": blockers},
        )
    before = department.status
    department.status = "INACTIVE"
    department.revision += 1
    department.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="department.deactivated",
        object_type="department",
        object_id=department.id,
        before={"status": before},
        after={"status": "INACTIVE"},
        reason=payload.reason,
        request_id=request.state.request_id,
    )
    db.commit()
    return {"id": department.id, "status": department.status, "revision": department.revision}


# --- memberships ---------------------------------------------------------


@router.post("/memberships", status_code=201)
def create_membership(
    payload: MembershipCreate,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    target = lock_row(db, Person, payload.person_id)
    if target is None or target.org_id != person.org_id:
        raise not_found("员工不存在。")
    department = _require_department(db, payload.department_id, person)
    if department.status != "ACTIVE":
        raise invalid("目标部门已停用。")
    assignment = _may_manage(db, person, department.id, "memberships.manage", request)
    start = parse_time(payload.valid_from, settings.time_zone, "valid_from", "开始时间") or now_utc()
    existing = db.scalars(
        select(Membership).where(
            Membership.org_id == person.org_id,
            Membership.person_id == target.id,
            Membership.is_primary.is_(True),
        )
    ).all()
    for row in existing:
        if overlaps(start, None, row.valid_from, row.valid_to):
            raise conflict(
                "MEMBERSHIP_OVERLAP",
                "该员工在同一时间已有有效主属，请使用调岗流程。",
                details={"membership_id": row.id, "department_id": row.department_id},
            )
    from ..ids import new_id

    membership = Membership(
        id=new_id("m"),
        org_id=person.org_id,
        person_id=target.id,
        department_id=department.id,
        is_primary=True,
        valid_from=start,
    )
    db.add(membership)
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="membership.created",
        object_type="membership",
        object_id=membership.id,
        object_snapshot={"person_id": target.id, "department_id": department.id},
        after={
            "person_id": target.id,
            "department_id": department.id,
            "valid_from": start.isoformat(),
        },
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "id": membership.id,
        "person": brief_person(target),
        "department": brief_department(department),
        "valid_from": iso(membership.valid_from, settings.time_zone),
        "valid_to": iso(membership.valid_to, settings.time_zone),
        "etag": etag(membership.revision),
    }


@router.post("/memberships/{membership_id}/transfer-preview")
def membership_transfer_preview(
    membership_id: str,
    payload: MembershipTransferPreview,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    membership = db.get(Membership, membership_id)
    if membership is None or membership.org_id != person.org_id or not membership.is_primary:
        raise not_found("主属关系不存在。")
    assignment = access.require_permission(
        db,
        person,
        "memberships.manage",
        assignment_id=request.headers.get("X-Assignment-Id"),
        department_id=membership.department_id,
    )
    target = _require_department(db, payload.new_department_id, person)
    if target.status != "ACTIVE":
        raise invalid("目标部门已停用。")
    if not access.assignment_covers_department(db, assignment, target.id):
        raise forbidden("目标部门超出当前任职范围。", "OUT_OF_SCOPE")
    effective_at = parse_time(
        payload.effective_at, settings.time_zone, "effective_at", "生效时间"
    )
    if effective_at is None or effective_at <= membership.valid_from:
        raise invalid("生效时间必须晚于当前主属开始时间。")
    if membership.valid_to is not None and effective_at > membership.valid_to:
        raise invalid("生效时间超出该主属的有效期。")
    member = db.get(Person, membership.person_id)
    assignments = [
        row
        for row in access.active_assignments(db, membership.person_id, person.org_id)
        if row.scope_kind != "SELF"
    ]
    roles = access.roles_by_id(db, assignments)
    items = []
    for row in assignments:
        role = roles.get(row.role_id)
        items.append(
            {
                "kind": "ASSIGNMENT",
                "id": row.id,
                "label": f"{role.display_name if role else row.role_id} · {access.scope_label(db, row)}",
            }
        )
    applications = list(
        db.scalars(
            select(Application).where(
                Application.org_id == person.org_id,
                Application.owner_id == membership.person_id,
                Application.status == "ACTIVE",
            )
        ).all()
    )
    for app in applications:
        items.append({"kind": "APPLICATION", "id": app.id, "label": app.name})
    tools = list(
        db.scalars(
            select(Tool).where(
                Tool.org_id == person.org_id,
                Tool.maintainer_id == membership.person_id,
                Tool.status != "ARCHIVED",
            )
        ).all()
    )
    for tool in tools:
        items.append({"kind": "MAINTENANCE", "id": tool.id, "label": tool.name})
    pending = int(
        db.scalar(
            select(func.count(Approval.id)).where(
                Approval.org_id == person.org_id,
                Approval.submitted_by_id == membership.person_id,
                Approval.state.in_(("OPEN", "UNASSIGNED")),
            )
        )
        or 0
    )
    preview_row = preview.create(
        db,
        settings,
        kind="membership.transfer",
        actor=person,
        object_type="membership",
        object_id=membership.id,
        revision=membership.revision,
        payload={
            "new_department_id": target.id,
            "effective_at": effective_at.isoformat(),
            "items": items,
        },
    )
    db.commit()
    return {
        "preview_id": preview_row.id,
        "membership_id": membership.id,
        "person": brief_person(member),
        "from_department": brief_department(db.get(Department, membership.department_id)),
        "to_department": brief_department(target),
        "effective_at": iso(effective_at, settings.time_zone),
        "revision": membership.revision,
        "expires_at": iso(preview_row.expires_at, settings.time_zone),
        "items": items,
        "pending_approvals": pending,
        "blockers": [],
        "can_execute": True,
    }


@router.post("/memberships/{membership_id}/transfer")
def membership_transfer(
    membership_id: str,
    payload: MembershipTransfer,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    membership = lock_row(db, Membership, membership_id)
    if membership is None or membership.org_id != person.org_id or not membership.is_primary:
        raise not_found("主属关系不存在。")
    assignment = access.require_permission(
        db,
        person,
        "memberships.manage",
        assignment_id=request.headers.get("X-Assignment-Id"),
        department_id=membership.department_id,
    )
    require_if_match(request, membership.revision)
    preview_row = preview.consume(
        db,
        preview_id=payload.preview_id,
        kind="membership.transfer",
        actor=person,
        object_id=membership.id,
        revision=membership.revision,
    )
    if preview_row.payload.get("new_department_id") != payload.new_department_id:
        raise ApiError(409, "PREVIEW_INVALID", "调岗目标与预览不一致，请重新预览。")
    target = _require_department(db, payload.new_department_id, person)
    if not access.assignment_covers_department(db, assignment, target.id):
        raise forbidden("目标部门超出当前任职范围。", "OUT_OF_SCOPE")
    effective_at = parse_time(
        payload.effective_at, settings.time_zone, "effective_at", "生效时间"
    )
    if effective_at is None or effective_at.isoformat() != preview_row.payload.get("effective_at"):
        raise ApiError(409, "PREVIEW_INVALID", "生效时间与预览不一致，请重新预览。")
    expected = {(item["kind"], item["id"]) for item in preview_row.payload.get("items", [])}
    provided = {(item.kind, item.id) for item in payload.decisions}
    missing = expected - provided
    if missing:
        raise invalid(
            "请逐项确认额外任职、应用和维护项的处理方式。",
            [{"path": "decisions", "message": f"缺少 {len(missing)} 项处理结果"}],
        )
    decisions = {(item.kind, item.id): item for item in payload.decisions}
    for item in payload.decisions:
        if item.action == "HANDOVER" and not item.recipient_id:
            raise invalid("移交时必须指定接收人。", [{"path": "decisions", "message": "缺少 recipient_id"}])

    # Close the old primary relation and open the new one at the same point.
    membership.valid_to = effective_at
    membership.revision += 1
    from ..ids import new_id

    new_membership = Membership(
        id=new_id("m"),
        org_id=person.org_id,
        person_id=membership.person_id,
        department_id=target.id,
        is_primary=True,
        valid_from=effective_at,
    )
    db.add(new_membership)

    for key, decision in decisions.items():
        kind, item_id = key
        if kind == "ASSIGNMENT":
            row = db.get(Assignment, item_id)
            if row is None:
                continue
            if decision.action in {"REVOKE", "HANDOVER"}:
                if row.valid_to is None or row.valid_to > effective_at:
                    row.valid_to = effective_at
                row.revoked_at = effective_at
                row.revision += 1
            if decision.action == "HANDOVER" and decision.recipient_id:
                recipient = db.get(Person, decision.recipient_id)
                if recipient is None or recipient.org_id != person.org_id:
                    raise invalid("接收人不存在。")
                db.add(
                    Assignment(
                        id=new_id("a"),
                        org_id=person.org_id,
                        person_id=recipient.id,
                        role_id=row.role_id,
                        scope_kind=row.scope_kind,
                        scope_id=row.scope_id,
                        scope_label=row.scope_label,
                        include_descendants=row.include_descendants,
                        valid_from=effective_at,
                    )
                )
        elif kind == "MAINTENANCE":
            tool = db.get(Tool, item_id)
            if tool is None:
                continue
            if decision.action == "RETAIN":
                continue
            if decision.action != "HANDOVER" or not decision.recipient_id:
                raise invalid("维护项只支持保留或移交给指定接收人。")
            recipient = db.get(Person, decision.recipient_id)
            if recipient is None or recipient.org_id != person.org_id:
                raise invalid("接收人不存在。")
            score.record_ownership(
                db,
                tool,
                owner_dept_id=tool.owner_dept_id,
                maintainer_id=recipient.id,
                effective_at=effective_at,
            )
            tool.maintainer_id = recipient.id
            tool.updated_at = now_utc()
        elif kind == "APPLICATION":
            application = db.get(Application, item_id)
            if application is None:
                continue
            if decision.action == "HANDOVER":
                recipient = db.get(Person, decision.recipient_id or "")
                if recipient is None:
                    raise invalid("接收人不存在。")
                application.owner_id = recipient.id

    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="membership.transferred",
        object_type="membership",
        object_id=membership.id,
        object_snapshot={"person_id": membership.person_id},
        before={"department_id": membership.department_id},
        after={
            "department_id": target.id,
            "effective_at": effective_at.isoformat(),
            "decisions": [item.model_dump() for item in payload.decisions],
        },
        reason=payload.reason or None,
        request_id=request.state.request_id,
    )
    notify(
        db,
        person_id=membership.person_id,
        org_id=person.org_id,
        type="membership.transferred",
        text=f"你的主属部门已调整至{target.name}，生效时间 {iso(effective_at, settings.time_zone)}",
        target_type="department",
        target_id=target.id,
    )
    db.commit()
    return {
        "membership": {
            "id": new_membership.id,
            "person_id": new_membership.person_id,
            "department": brief_department(target),
            "valid_from": iso(new_membership.valid_from, settings.time_zone),
            "valid_to": iso(new_membership.valid_to, settings.time_zone),
        },
        "effective_at": iso(effective_at, settings.time_zone),
        "decisions_applied": len(payload.decisions),
    }


# --- assignments ---------------------------------------------------------


@router.get("/assignments")
def list_assignments(
    request: Request,
    department_id: str | None = None,
    person_id: str | None = None,
    role_id: str | None = None,
    status: str | None = None,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    management_perms = {"assignment.manage", "directory.read", "role.rename", "audit.read"}
    viewer_assignments = access.active_assignments(db, person.id, person.org_id)
    viewer_roles = access.roles_by_id(db, viewer_assignments)
    selected_assignment_id = request.headers.get("X-Assignment-Id")
    if selected_assignment_id:
        selected = next((row for row in viewer_assignments if row.id == selected_assignment_id), None)
        selected_role = viewer_roles.get(selected.role_id) if selected is not None else None
        if (
            selected is None
            or selected_role is None
            or not any(perm in (selected_role.permission_keys or []) for perm in management_perms)
        ):
            raise forbidden("当前任职无权查看任职目录。", "OUT_OF_SCOPE")
        management = [selected]
    else:
        management = []
        for row in viewer_assignments:
            role = viewer_roles.get(row.role_id)
            if role is not None and any(
                perm in (role.permission_keys or []) for perm in management_perms
            ):
                management.append(row)
    if not management:
        raise forbidden("无权查看任职目录。")
    departments = orgtree.all_departments(db, person.org_id)
    rows = db.scalars(
        select(Assignment)
        .where(Assignment.org_id == person.org_id)
        .order_by(Assignment.created_at, Assignment.id)
    ).all()
    if department_id:
        rows = [row for row in rows if row.scope_id == department_id]
    if person_id:
        rows = [row for row in rows if row.person_id == person_id]
    if role_id:
        rows = [row for row in rows if row.role_id == role_id]
    if status:
        wanted = status.upper()
        if wanted == "ACTIVE":
            rows = [row for row in rows if access.assignment_effective(row)]
        elif wanted == "REVOKED":
            rows = [row for row in rows if not access.assignment_effective(row)]
    role_rows = access.roles_by_id(db, list(rows))
    people = {row.id: row for row in db.scalars(select(Person).where(Person.org_id == person.org_id)).all()}
    items = []
    for row in rows:
        if row.person_id != person.id:
            if row.scope_kind == "SELF":
                continue
            if not any(
                access.assignment_covers_department(db, assignment, row.scope_id, departments)
                for assignment in management
            ):
                continue
        role = role_rows.get(row.role_id)
        items.append(
            {
                "id": row.id,
                "person": brief_person(people.get(row.person_id)),
                "role_id": row.role_id,
                "display_name": role.display_name if role else None,
                "scope_kind": row.scope_kind,
                "scope_id": row.scope_id,
                "scope_label": access.scope_label(db, row),
                "include_descendants": row.include_descendants,
                "valid_from": iso(row.valid_from, settings.time_zone),
                "valid_to": iso(row.valid_to, settings.time_zone),
                "revoked_at": iso(row.revoked_at, settings.time_zone),
                "status": "ACTIVE" if access.assignment_effective(row) else "REVOKED",
                "etag": etag(row.revision),
            }
        )
    return {"items": items, "next_cursor": None, "total": len(items)}


@router.post("/assignments", status_code=201)
def create_assignment(
    payload: AssignmentCreate,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    actor_assignment = access.require_permission(
        db, person, "assignment.manage", assignment_id=request.headers.get("X-Assignment-Id")
    )
    target = db.get(Person, payload.person_id)
    if target is None or target.org_id != person.org_id:
        raise not_found("员工不存在。")
    if target.status != "ACTIVE":
        raise conflict("PERSON_DISABLED", "该员工账号已停用。")
    role = db.get(Role, payload.role_id)
    if role is None or role.org_id != person.org_id or role.status != "ACTIVE":
        raise invalid("角色不存在或已停用。")
    departments = orgtree.all_departments(db, person.org_id)
    if payload.scope_kind == "SELF" and payload.scope_id != target.id:
        raise invalid("个人范围的 scope_id 必须等于该员工 ID。")
    if payload.scope_kind == "DEPARTMENT":
        department = db.get(Department, payload.scope_id)
        if department is None or department.status != "ACTIVE":
            raise invalid("任职范围部门不存在或已停用。")
        if not access.assignment_covers_department(db, actor_assignment, department.id, departments):
            raise forbidden("不能授予超出自身任职范围的管理权限。", "DELEGATION_EXCEEDED")
    if payload.scope_kind == "ROOT":
        root = orgtree.root_department(departments)
        if root is None or payload.scope_id != root.id:
            raise invalid("组织级任职必须指向组织根。")
        actor_role = db.get(Role, actor_assignment.role_id)
        if actor_assignment.scope_kind != "ROOT" or actor_role is None or "assignment.manage" not in actor_role.permission_keys:
            raise forbidden("只有组织级任职可以授予组织级范围。", "DELEGATION_EXCEEDED")
    actor_role = db.get(Role, actor_assignment.role_id)
    actor_permissions = set(actor_role.permission_keys if actor_role else [])
    if not set(role.permission_keys).issubset(actor_permissions):
        raise forbidden("不能授予超出自身可委派集合的权限。", "DELEGATION_EXCEEDED")
    valid_from = parse_time(
        payload.valid_from, settings.time_zone, "valid_from", "开始时间"
    ) or now_utc()
    valid_to = parse_time(payload.valid_to, settings.time_zone, "valid_to", "结束时间")
    if valid_to is not None and valid_to <= valid_from:
        raise invalid("valid_to 必须晚于 valid_from。")
    from ..ids import new_id

    assignment = Assignment(
        id=new_id("a"),
        org_id=person.org_id,
        person_id=target.id,
        role_id=role.id,
        scope_kind=payload.scope_kind,
        scope_id=payload.scope_id,
        include_descendants=payload.include_descendants,
        valid_from=valid_from,
        valid_to=valid_to,
    )
    db.add(assignment)
    audit.record(
        db,
        actor=person,
        assignment=actor_assignment,
        action="assignment.created",
        object_type="assignment",
        object_id=assignment.id,
        object_snapshot={"person_id": target.id, "role_id": role.id},
        after={
            "person_id": target.id,
            "role_id": role.id,
            "scope_kind": payload.scope_kind,
            "scope_id": payload.scope_id,
        },
        request_id=request.state.request_id,
    )
    notify(
        db,
        person_id=target.id,
        org_id=person.org_id,
        type="assignment.granted",
        text=f"你已获得「{role.display_name}」任职",
        target_type="assignment",
        target_id=assignment.id,
    )
    db.commit()
    return {
        "id": assignment.id,
        "person": brief_person(target),
        "role_id": role.id,
        "display_name": role.display_name,
        "scope_kind": assignment.scope_kind,
        "scope_id": assignment.scope_id,
        "scope_label": access.scope_label(db, assignment),
        "include_descendants": assignment.include_descendants,
        "valid_from": iso(assignment.valid_from, settings.time_zone),
        "valid_to": iso(assignment.valid_to, settings.time_zone),
        "etag": etag(assignment.revision),
    }


@router.post("/assignments/{assignment_id}/revoke")
def revoke_assignment(
    assignment_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = lock_row(db, Assignment, assignment_id)
    if assignment is None or assignment.org_id != person.org_id:
        raise not_found("任职不存在。")
    actor_assignment = access.require_permission(
        db,
        person,
        "assignment.manage",
        assignment_id=request.headers.get("X-Assignment-Id"),
    )
    require_if_match(request, assignment.revision)
    if assignment.scope_kind == "ROOT":
        role = db.get(Role, assignment.role_id)
        if role is not None and "assignment.manage" in role.permission_keys:
            remaining = 0
            for row in db.scalars(
                select(Assignment).where(
                    Assignment.org_id == person.org_id,
                    Assignment.scope_kind == "ROOT",
                    Assignment.id != assignment.id,
                )
            ).all():
                other_role = db.get(Role, row.role_id)
                if (
                    other_role is not None
                    and other_role.status == "ACTIVE"
                    and "assignment.manage" in other_role.permission_keys
                    and access.assignment_effective(row)
                ):
                    remaining += 1
            if remaining == 0:
                raise conflict(
                    "LAST_ADMIN_PATH",
                    "不能收回最后一条有效的组织管理授权路径。",
                )
    now = now_utc()
    assignment.revoked_at = now
    if assignment.valid_to is None or assignment.valid_to > now:
        assignment.valid_to = now
    assignment.revision += 1
    audit.record(
        db,
        actor=person,
        assignment=actor_assignment,
        action="assignment.revoked",
        object_type="assignment",
        object_id=assignment.id,
        before={"valid_to": None, "revoked_at": None},
        after={"revoked_at": now.isoformat()},
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "id": assignment.id,
        "status": "REVOKED",
        "revoked_at": iso(now, settings.time_zone),
        "etag": etag(assignment.revision),
    }
