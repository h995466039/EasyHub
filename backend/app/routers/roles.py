"""Role directory, rename, policy and disable operations."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import KNOWN_PERMISSIONS, TEMPLATE_CAPABILITY
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, invalid, not_found
from ..models import Assignment, Person, Role
from ..schemas import RoleClone, RoleCreate, RolePolicy, RoleRename
from ..services import access, audit
from ..services.locking import lock_row
from ..services.preconditions import etag, require_if_match
from ..services.validation import normalize_key, validate_role_name
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/roles", tags=["roles"])

ROLE_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,39}$")


def _require_header(request: Request) -> str:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "管理请求必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    return assignment_id


def _require_role(
    db: OrmSession, role_id: str, person: Person, *, lock: bool = False
) -> Role:
    role = lock_row(db, Role, role_id) if lock else db.get(Role, role_id)
    if role is None or role.org_id != person.org_id:
        raise not_found("角色不存在。")
    return role


def _impact(db: OrmSession, role: Role) -> tuple[int, int]:
    rows = [
        row
        for row in db.scalars(
            select(Assignment).where(
                Assignment.org_id == role.org_id, Assignment.role_id == role.id
            )
        ).all()
        if access.assignment_effective(row)
    ]
    departments = {row.scope_id for row in rows if row.scope_kind != "SELF"}
    if any(row.scope_kind == "ROOT" for row in rows):
        departments.add("__org__")
    return len(rows), len(departments)


def _role_payload(db: OrmSession, role: Role, tz: str) -> dict:
    assignments, departments = _impact(db, role)
    return {
        "id": role.id,
        "code": role.code,
        "display_name": role.display_name,
        "management_name": role.management_name,
        "status": role.status,
        "revision": role.revision,
        "permission_keys": list(role.permission_keys or []),
        "template_keys": list(role.template_keys or []),
        "affected_assignments": assignments,
        "affected_departments": departments,
        "updated_at": iso(role.updated_at, tz),
        "etag": etag(role.revision),
    }


def _normalized_taken(db: OrmSession, role: Role, name: str) -> bool:
    key = normalize_key(name)
    for row in db.scalars(select(Role).where(Role.org_id == role.org_id)).all():
        if row.id != role.id and row.normalized_name == key:
            return True
    return False


def _management_taken(db: OrmSession, org_id: str, name: str, exclude_id: str | None = None) -> bool:
    key = normalize_key(name)
    for row in db.scalars(select(Role).where(Role.org_id == org_id)).all():
        if exclude_id and row.id == exclude_id:
            continue
        if normalize_key(row.management_name or "") == key:
            return True
    return False


def _last_admin_path_after(db: OrmSession, target: Role, *, removing: bool) -> bool:
    """True when no other effective ROOT assignment keeps assignment.manage."""
    root_admins = 0
    for row in db.scalars(
        select(Assignment).where(Assignment.org_id == target.org_id)
    ).all():
        if not access.assignment_effective(row):
            continue
        role = db.get(Role, row.role_id)
        if role is None or role.status != "ACTIVE":
            continue
        if role.id == target.id and removing:
            continue
        if row.scope_kind != "ROOT":
            continue
        if "assignment.manage" in (role.permission_keys or []):
            root_admins += 1
    return root_admins == 0


def _validate_policy(permission_keys: list[str], template_keys: list[str]) -> None:
    unknown = [key for key in permission_keys if key not in KNOWN_PERMISSIONS]
    if unknown:
        raise invalid(
            "包含未知的权限键。",
            [{"path": "permission_keys", "message": f"未知权限：{', '.join(unknown)}"}],
        )
    unknown_templates = [key for key in template_keys if key not in TEMPLATE_CAPABILITY]
    if unknown_templates:
        raise invalid(
            "包含未知的工作台模板。",
            [{"path": "template_keys", "message": f"未知模板：{', '.join(unknown_templates)}"}],
        )


@router.get("")
def list_roles(
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    access.require_permission(
        db, person, "directory.read", assignment_id=_require_header(request)
    )
    rows = db.scalars(
        select(Role).where(Role.org_id == person.org_id).order_by(Role.code)
    ).all()
    return {
        "items": [_role_payload(db, row, settings.time_zone) for row in rows],
        "next_cursor": None,
        "total": len(rows),
    }


@router.get("/{role_id}/rename-impact")
def rename_impact(
    role_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    role = _require_role(db, role_id, person)
    access.require_permission(
        db, person, "role.rename", assignment_id=_require_header(request)
    )
    assignments, departments = _impact(db, role)
    return {
        "id": role.id,
        "display_name": role.display_name,
        "revision": role.revision,
        "affected_assignments": assignments,
        "affected_departments": departments,
        "etag": etag(role.revision),
        "expires_hint_seconds": 60,
    }


@router.patch("/{role_id}/display-name")
def rename_role(
    role_id: str,
    payload: RoleRename,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    role = _require_role(db, role_id, person, lock=True)
    assignment = access.require_permission(
        db, person, "role.rename", assignment_id=_require_header(request)
    )
    require_if_match(request, role.revision)
    name = validate_role_name(payload.display_name)
    if name == role.display_name:
        raise invalid(
            "请输入不同于当前名称的新名称。",
            [{"path": "display_name", "message": "名称未变化"}],
        )
    if _normalized_taken(db, role, name):
        raise conflict(
            "ROLE_NAME_TAKEN",
            "该角色名称已被使用（停用角色也参与比较）。",
            [{"path": "display_name", "message": "请使用不同的名称"}],
        )
    new_management = role.management_name
    if payload.management_name is not None:
        new_management = validate_role_name(payload.management_name)
        if _management_taken(db, role.org_id, new_management, exclude_id=role.id):
            raise conflict(
                "ROLE_NAME_TAKEN",
                "该角色管理名称已被使用（停用角色也参与比较）。",
                [{"path": "management_name", "message": "请使用不同的管理名称"}],
            )
    before = {"display_name": role.display_name, "management_name": role.management_name}
    role.display_name = name
    role.management_name = new_management
    role.normalized_name = normalize_key(name)
    role.revision += 1
    role.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="role.renamed",
        object_type="role",
        object_id=role.id,
        object_snapshot={"code": role.code},
        before=before,
        after={"display_name": name, "management_name": new_management},
        request_id=request.state.request_id,
    )
    db.commit()
    assignments, departments = _impact(db, role)
    response.headers["ETag"] = etag(role.revision)
    return {
        "id": role.id,
        "display_name": role.display_name,
        "management_name": role.management_name,
        "revision": role.revision,
        "affected_assignments": assignments,
        "affected_departments": departments,
    }


@router.post("", status_code=201)
def create_role(
    payload: RoleCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "role.create", assignment_id=_require_header(request)
    )
    code = payload.code.strip().upper()
    if not ROLE_CODE_RE.match(code):
        raise invalid(
            "角色编码须以字母开头，可含大写字母、数字和下划线，长度 2 至 40。",
            [{"path": "code", "message": "编码格式不正确"}],
        )
    name = validate_role_name(payload.display_name)
    _validate_policy(payload.permission_keys, payload.template_keys)
    if db.scalars(
        select(Role).where(Role.org_id == person.org_id, Role.code == code)
    ).first():
        raise conflict("ROLE_CODE_TAKEN", "角色编码已被使用。")
    probe = Role(org_id=person.org_id, normalized_name="", management_name="")
    if _normalized_taken(db, probe, name):
        raise conflict("ROLE_NAME_TAKEN", "该角色名称已被使用。")
    management_name = validate_role_name(payload.management_name or name)
    if _management_taken(db, person.org_id, management_name):
        raise conflict(
            "ROLE_NAME_TAKEN",
            "该角色管理名称已被使用。",
            [{"path": "management_name", "message": "请使用不同的管理名称"}],
        )
    role = Role(
        org_id=person.org_id,
        code=code,
        display_name=name,
        management_name=management_name,
        normalized_name=normalize_key(name),
        permission_keys=list(dict.fromkeys(payload.permission_keys)),
        template_keys=list(dict.fromkeys(payload.template_keys)),
    )
    db.add(role)
    db.flush()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="role.created",
        object_type="role",
        object_id=role.id,
        after={"code": code, "display_name": name},
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(role.revision)
    response.headers["Location"] = f"/api/v1/roles/{role.id}"
    return _role_payload(db, role, settings.time_zone)


@router.post("/{role_id}/clone", status_code=201)
def clone_role(
    role_id: str,
    payload: RoleClone,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    source = _require_role(db, role_id, person)
    assignment = access.require_permission(
        db, person, "role.create", assignment_id=_require_header(request)
    )
    code = payload.code.strip().upper()
    if not ROLE_CODE_RE.match(code):
        raise invalid("角色编码格式不正确。", [{"path": "code", "message": "编码格式不正确"}])
    name = validate_role_name(payload.display_name)
    if db.scalars(
        select(Role).where(Role.org_id == person.org_id, Role.code == code)
    ).first():
        raise conflict("ROLE_CODE_TAKEN", "角色编码已被使用。")
    probe = Role(org_id=person.org_id, normalized_name="", management_name="")
    if _normalized_taken(db, probe, name):
        raise conflict("ROLE_NAME_TAKEN", "该角色名称已被使用。")
    management_name = validate_role_name(payload.management_name or name)
    if _management_taken(db, person.org_id, management_name):
        raise conflict(
            "ROLE_NAME_TAKEN",
            "该角色管理名称已被使用。",
            [{"path": "management_name", "message": "请使用不同的管理名称"}],
        )
    role = Role(
        org_id=person.org_id,
        code=code,
        display_name=name,
        management_name=management_name,
        normalized_name=normalize_key(name),
        permission_keys=list(source.permission_keys or []),
        template_keys=list(source.template_keys or []),
    )
    db.add(role)
    db.flush()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="role.cloned",
        object_type="role",
        object_id=role.id,
        before={"source_role_id": source.id},
        after={"code": code, "display_name": name},
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(role.revision)
    response.headers["Location"] = f"/api/v1/roles/{role.id}"
    return _role_payload(db, role, settings.time_zone)


@router.put("/{role_id}/policy")
def update_policy(
    role_id: str,
    payload: RolePolicy,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    role = _require_role(db, role_id, person, lock=True)
    assignment = access.require_permission(
        db, person, "role.policy.manage", assignment_id=_require_header(request)
    )
    require_if_match(request, role.revision)
    _validate_policy(payload.permission_keys, payload.template_keys)
    removing_admin = "assignment.manage" in (role.permission_keys or []) and "assignment.manage" not in payload.permission_keys
    if removing_admin and _last_admin_path_after(db, role, removing=True):
        raise conflict(
            "LAST_ADMIN_PATH",
            "不能关闭最后一条有效的组织管理授权路径。",
        )
    before = {
        "permission_keys": list(role.permission_keys or []),
        "template_keys": list(role.template_keys or []),
    }
    role.permission_keys = list(dict.fromkeys(payload.permission_keys))
    role.template_keys = list(dict.fromkeys(payload.template_keys))
    role.revision += 1
    role.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="role.policy_updated",
        object_type="role",
        object_id=role.id,
        before=before,
        after={
            "permission_keys": role.permission_keys,
            "template_keys": role.template_keys,
        },
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(role.revision)
    return _role_payload(db, role, settings.time_zone)


@router.post("/{role_id}/disable")
def disable_role(
    role_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    role = _require_role(db, role_id, person, lock=True)
    assignment = access.require_permission(
        db, person, "role.disable", assignment_id=_require_header(request)
    )
    require_if_match(request, role.revision)
    if role.status == "DISABLED":
        return {"id": role.id, "status": role.status, "revision": role.revision}
    active = _impact(db, role)[0]
    if active:
        raise conflict(
            "DEPENDENCIES_REMAIN",
            "该角色仍有有效任职，请先交接后再停用。",
            details={"active_assignments": active},
        )
    if _last_admin_path_after(db, role, removing=True):
        raise conflict("LAST_ADMIN_PATH", "不能停用最后一条有效的组织管理授权路径。")
    role.status = "DISABLED"
    role.revision += 1
    role.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="role.disabled",
        object_type="role",
        object_id=role.id,
        before={"status": "ACTIVE"},
        after={"status": "DISABLED"},
        request_id=request.state.request_id,
    )
    db.commit()
    return {"id": role.id, "status": role.status, "revision": role.revision, "etag": etag(role.revision)}
