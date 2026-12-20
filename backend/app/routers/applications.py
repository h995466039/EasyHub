"""Open-platform applications, grants and app-scoped catalog access."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import APP_SCOPES
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, forbidden, invalid, not_found
from ..models import (
    AppRequestLog,
    Application,
    ApplicationGrant,
    Artifact,
    Assignment,
    Department,
    Domain,
    Download,
    Person,
    Role,
    Tool,
    ToolVersion,
)
from ..schemas import ApplicationCreate, ApplicationDownload, ApplicationGrantCreate
from ..security import application_from_key, hash_token, new_application_key
from ..serializers import brief_department, brief_domain, tool_detail, version_payload
from ..services import access, audit, pagination, toolstats
from ..services.artifacts import artifact_ready
from ..services.locking import lock_row
from ..services.preconditions import etag, require_if_match
from ..services.validation import parse_time
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/applications", tags=["applications"])
grants_router = APIRouter(prefix="/grants", tags=["applications"])


# --- helpers -------------------------------------------------------------


def _active_grants(db: OrmSession, app: Application) -> list[ApplicationGrant]:
    moment = now_utc()
    rows = db.scalars(
        select(ApplicationGrant).where(
            ApplicationGrant.org_id == app.org_id,
            ApplicationGrant.app_id == app.id,
            ApplicationGrant.status == "ACTIVE",
        )
    ).all()
    return [
        row
        for row in rows
        if row.valid_to is None or row.valid_to > moment
    ]


def _grant_departments(db: OrmSession, app: Application, grant: ApplicationGrant) -> set[str]:
    return access.audience_departments(
        db,
        grant.audience_mode,
        app.department_id,
        list(grant.audience_department_ids or []),
    )


def _scope_allowed(app: Application, grants: list[ApplicationGrant], scope: str) -> bool:
    if scope not in (app.scopes or []):
        return False
    return any(scope in (grant.scopes or []) for grant in grants)


def _app_payload(app: Application) -> dict:
    return {
        "id": app.id,
        "name": app.name,
        "purpose": app.purpose,
        "owner_id": app.owner_id,
        "department_id": app.department_id,
        "status": app.status,
        "scopes": list(app.scopes or []),
        "valid_to": app.valid_to.isoformat() if app.valid_to else None,
        "revision": app.revision,
        "etag": etag(app.revision),
        "created_at": app.created_at.isoformat() if app.created_at else None,
    }


def _grant_payload(grant: ApplicationGrant) -> dict:
    return {
        "id": grant.id,
        "app_id": grant.app_id,
        "scopes": list(grant.scopes or []),
        "audience_mode": grant.audience_mode,
        "audience_department_ids": list(grant.audience_department_ids or []),
        "valid_to": grant.valid_to.isoformat() if grant.valid_to else None,
        "status": grant.status,
        "revision": grant.revision,
        "etag": etag(grant.revision),
        "created_at": grant.created_at.isoformat() if grant.created_at else None,
    }


def _app_or_404(db: OrmSession, app_id: str, person: Person, *, lock: bool = False) -> Application:
    app = lock_row(db, Application, app_id) if lock else db.get(Application, app_id)
    if app is None or app.org_id != person.org_id:
        raise not_found("应用不存在或不可见。")
    return app


def _audit_assignment(db: OrmSession, person: Person, request: Request, *, admin_only: bool = False):
    """Resolve the acting assignment for audit attribution.

    When the browser sends X-Assignment-Id it must be one of the caller's
    effective assignments; otherwise the narrowest effective assignment is
    recorded so the audit trail never borrows another context's scope.
    """
    assignment_id = request.headers.get("X-Assignment-Id")
    if assignment_id:
        assignment = db.get(Assignment, assignment_id)
        if (
            assignment is None
            or assignment.person_id != person.id
            or assignment.org_id != person.org_id
            or not access.assignment_effective(assignment)
        ):
            raise forbidden("当前任职已失效或不属于你。", "ASSIGNMENT_INVALID")
        return assignment
    candidates = access.active_assignments(db, person.id, person.org_id)
    if not candidates:
        return None
    return sorted(
        candidates,
        key=lambda row: (0 if row.scope_kind != "SELF" else 1, row.scope_kind, row.id),
    )[0]


def _is_app_admin(db: OrmSession, person: Person, request: Request | None = None) -> bool:
    if request is not None and request.headers.get("X-Assignment-Id"):
        assignment_id = request.headers.get("X-Assignment-Id")
        assignment = db.get(Assignment, assignment_id) if assignment_id else None
        if (
            assignment is None
            or assignment.person_id != person.id
            or assignment.org_id != person.org_id
            or not access.assignment_effective(assignment)
        ):
            return False
        role = db.get(Role, assignment.role_id)
        return bool(
            assignment.scope_kind == "ROOT"
            and role is not None
            and role.status == "ACTIVE"
            and "app.manage" in (role.permission_keys or [])
        )
    return any(
        assignment.scope_kind == "ROOT"
        for assignment in access.permission_assignments(db, person, "app.manage")
    )


def _owner_or_admin(db: OrmSession, person: Person, app: Application, request: Request | None = None) -> None:
    if app.owner_id == person.id:
        return
    if _is_app_admin(db, person, request):
        return
    raise not_found("应用不存在或不可见。")


def _app_key(request: Request, db: OrmSession, settings: Settings) -> Application:
    app = application_from_key(db, request.headers.get("X-App-Key"))
    if app is None:
        raise ApiError(401, "APP_UNAUTHENTICATED", "应用密钥无效或应用已停用。")
    if app.status != "ACTIVE":
        raise forbidden("应用已暂停或撤销。", "APP_DISABLED")
    if app.valid_to is not None and app.valid_to <= now_utc():
        raise forbidden("应用授权已过期。", "APP_EXPIRED")
    return app


def _app_tool_visible(
    db: OrmSession,
    app: Application,
    tool: Tool,
    grants: list[ApplicationGrant],
    *,
    scope: str = "tools.read",
) -> bool:
    if tool.org_id != app.org_id or tool.status != "LISTED":
        return False
    if not _scope_allowed(app, grants, scope):
        return False
    department = db.get(Department, app.department_id)
    if department is None:
        return False
    for grant in grants:
        if scope not in (grant.scopes or []):
            continue
        departments = _grant_departments(db, app, grant)
        if app.department_id not in departments:
            continue
        if access.department_visible_under(
            db,
            tool.audience_mode,
            tool.owner_dept_id,
            list(tool.audience_department_ids or []),
            app.department_id,
        ):
            return True
    return False


def _app_tool_brief(db: OrmSession, tool: Tool, tz: str, stats: dict) -> dict:
    version = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    department = db.get(Department, tool.owner_dept_id)
    return {
        "id": tool.id,
        "name": tool.name,
        "kind": tool.kind,
        "icon_key": tool.icon_key,
        "summary": tool.summary,
        "tags": list(tool.tags or []),
        "domain": brief_domain(
            db.get(Domain, tool.domain_id) if tool.domain_id else None
        ),
        "owner_department": brief_department(department),
        "current_version": (
            {"id": version.id, "semver": version.semver, "source_type": version.source_type}
            if version
            else None
        ),
        "stats": stats,
    }


# --- application management ---------------------------------------------


@router.post("", status_code=201)
def create_application(
    payload: ApplicationCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    access.require_active_employment(db, person)
    name = payload.name.strip()
    if not name or len(name) > 80:
        raise invalid("应用名称需为 1 至 80 个字符。")
    if db.scalars(
        select(Application).where(
            Application.org_id == person.org_id,
            Application.name == name,
        )
    ).first():
        raise conflict("APPLICATION_NAME_TAKEN", "应用名称已被使用。")
    department = access.primary_department(db, person)
    if payload.department_id:
        department = db.get(Department, payload.department_id)
        if (
            department is None
            or department.org_id != person.org_id
            or department.status != "ACTIVE"
        ):
            raise invalid("应用所属部门不存在或已停用。")
        if department.id != access.primary_department(db, person).id and not _is_app_admin(
            db, person, request
        ):
            raise forbidden("只能以本人主属部门登记应用。", "OUT_OF_SCOPE")
    if department is None:
        raise forbidden("主属部门未分配，不能登记应用。", "PRIMARY_MEMBERSHIP_REQUIRED")
    key = new_application_key()
    app = Application(
        org_id=person.org_id,
        owner_id=person.id,
        department_id=department.id,
        name=name,
        purpose=payload.purpose[:2000],
        status="ACTIVE",
        api_key_hash=hash_token(key),
        scopes=["tools.read", "tools.download", "usage.write"],
    )
    db.add(app)
    db.flush()
    grant = ApplicationGrant(
        org_id=person.org_id,
        app_id=app.id,
        scopes=["tools.read", "tools.download", "usage.write"],
        audience_mode="OWNER_ONLY",
        audience_department_ids=[department.id],
        status="ACTIVE",
        revision=1,
    )
    db.add(grant)
    db.flush()
    assignment = _audit_assignment(db, person, request)
    audit.record(
        db,
        actor=person,
        action="application.create",
        object_type="application",
        object_id=app.id,
        assignment=assignment,
        after=_app_payload(app),
        request_id=getattr(request.state, "request_id", None),
    )
    audit.record(
        db,
        actor=person,
        action="application.grant.create",
        object_type="application_grant",
        object_id=grant.id,
        assignment=assignment,
        after=_grant_payload(grant),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.headers["ETag"] = etag(app.revision)
    return {**_app_payload(app), "api_key": key}


@router.get("")
def list_applications(
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    is_admin = _is_app_admin(db, person, request)
    stmt = select(Application).where(Application.org_id == person.org_id)
    if not is_admin:
        stmt = stmt.where(Application.owner_id == person.id)
    rows = db.scalars(stmt.order_by(Application.created_at.desc())).all()
    return {
        "items": [_app_payload(row) for row in rows],
        "next_cursor": None,
        "total": len(rows),
    }


@router.get("/{app_id}")
def get_application(
    app_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person)
    _owner_or_admin(db, person, app, request)
    return _app_payload(app)


@router.post("/{app_id}/rotate-key")
def rotate_key(
    app_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person, lock=True)
    _owner_or_admin(db, person, app, request)
    require_if_match(request, app.revision)
    before = {"revision": app.revision}
    key = new_application_key()
    app.api_key_hash = hash_token(key)
    app.revision += 1
    audit.record(
        db,
        actor=person,
        action="application.rotate_key",
        object_type="application",
        object_id=app.id,
        assignment=_audit_assignment(db, person, request),
        before=before,
        after={"revision": app.revision, "key_rotated": True},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.headers["ETag"] = etag(app.revision)
    return {"id": app.id, "api_key": key, "revision": app.revision, "etag": etag(app.revision)}


@router.post("/{app_id}/pause")
def pause_application(
    app_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person, lock=True)
    _owner_or_admin(db, person, app, request)
    require_if_match(request, app.revision)
    before = {"status": app.status, "revision": app.revision}
    app.status = "PAUSED"
    app.revision += 1
    audit.record(
        db,
        actor=person,
        action="application.pause",
        object_type="application",
        object_id=app.id,
        assignment=_audit_assignment(db, person, request),
        before=before,
        after={"status": app.status, "revision": app.revision},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.headers["ETag"] = etag(app.revision)
    return _app_payload(app)


@router.post("/{app_id}/resume")
def resume_application(
    app_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person, lock=True)
    _owner_or_admin(db, person, app, request)
    require_if_match(request, app.revision)
    before = {"status": app.status, "revision": app.revision}
    app.status = "ACTIVE"
    app.revision += 1
    audit.record(
        db,
        actor=person,
        action="application.resume",
        object_type="application",
        object_id=app.id,
        assignment=_audit_assignment(db, person, request),
        before=before,
        after={"status": app.status, "revision": app.revision},
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.headers["ETag"] = etag(app.revision)
    return _app_payload(app)


@router.post("/{app_id}/grants", status_code=201)
def create_grant(
    app_id: str,
    payload: ApplicationGrantCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    app = _app_or_404(db, app_id, person)
    _owner_or_admin(db, person, app, request)
    is_admin = _is_app_admin(db, person, request)
    scopes = list(dict.fromkeys(payload.scopes or ["tools.read"]))
    unknown = [scope for scope in scopes if scope not in APP_SCOPES]
    if unknown:
        raise invalid(
            "包含未知的应用权限。",
            [{"path": "scopes", "message": f"未知权限：{', '.join(unknown)}"}],
        )
    if not is_admin:
        if any(scope not in (app.scopes or []) for scope in scopes):
            raise forbidden(
                "应用负责人不能自行扩大应用可声明的权限范围，请联系平台管理员。",
                "GRANT_ESCALATION_FORBIDDEN",
            )
    mode = payload.audience.mode if payload.audience else "OWNER_ONLY"
    departments = (
        list(payload.audience.department_ids) if payload.audience else [app.department_id]
    )
    if not is_admin:
        if mode != "OWNER_ONLY":
            raise forbidden(
                "应用负责人不能自行扩大应用受众范围，请联系平台管理员审批。",
                "GRANT_ESCALATION_FORBIDDEN",
            )
        departments = [app.department_id]
    if mode == "SELECTED":
        valid = {
            row.id
            for row in db.scalars(
                select(Department).where(
                    Department.org_id == person.org_id,
                    Department.status == "ACTIVE",
                )
            ).all()
        }
        departments = [item for item in departments if item in valid]
        if not departments:
            raise invalid("指定部门授权至少需要一个有效部门。")
    valid_to = parse_time(payload.valid_to, settings.time_zone, "valid_to", "到期时间")
    grant = ApplicationGrant(
        org_id=person.org_id,
        app_id=app.id,
        scopes=scopes,
        audience_mode=mode,
        audience_department_ids=departments,
        valid_to=valid_to,
        status="ACTIVE",
        revision=1,
    )
    db.add(grant)
    db.flush()
    audit.record(
        db,
        actor=person,
        action="application.grant.create",
        object_type="application_grant",
        object_id=grant.id,
        assignment=_audit_assignment(db, person, request),
        after=_grant_payload(grant),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.headers["ETag"] = etag(grant.revision)
    return _grant_payload(grant)


@router.get("/{app_id}/grants")
def list_grants(
    app_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person)
    _owner_or_admin(db, person, app, request)
    rows = db.scalars(
        select(ApplicationGrant)
        .where(ApplicationGrant.app_id == app.id)
        .order_by(ApplicationGrant.created_at.desc())
    ).all()
    return {"items": [_grant_payload(row) for row in rows], "total": len(rows)}


@router.get("/{app_id}/requests")
def list_app_requests(
    app_id: str,
    request: Request,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    app = _app_or_404(db, app_id, person)
    _owner_or_admin(db, person, app, request)
    rows = db.scalars(
        select(AppRequestLog)
        .where(AppRequestLog.app_id == app.id)
        .order_by(AppRequestLog.created_at.desc())
    ).all()
    fp = pagination.fingerprint(kind="app.requests", app=app.id)
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    return pagination.page_response(
        [
            {
                "id": row.id,
                "method": row.method,
                "path": row.path,
                "channel": row.channel,
                "status_code": row.status_code,
                "success": row.success,
                "duration_ms": row.duration_ms,
                "created_at": iso(row.created_at, settings.time_zone),
            }
            for row in window
        ],
        next_cursor,
        total=len(rows),
    )


# --- app-scoped catalog / download --------------------------------------


@router.get("/{app_id}/tools")
def app_list_tools(
    app_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    app = _app_key(request, db, settings)
    if app.id != app_id:
        raise not_found("应用密钥与路径不匹配。")
    grants = _active_grants(db, app)
    tools = [
        tool
        for tool in db.scalars(
            select(Tool).where(Tool.org_id == app.org_id, Tool.status == "LISTED")
        ).all()
        if _app_tool_visible(db, app, tool, grants)
    ]
    stats = toolstats.stats_for(db, [tool.id for tool in tools])
    return {
        "items": [
            _app_tool_brief(db, tool, settings.time_zone, stats.get(tool.id, {}))
            for tool in tools
        ],
        "next_cursor": None,
        "total": len(tools),
    }


@router.get("/{app_id}/tools/{tool_id}")
def app_tool_detail(
    app_id: str,
    tool_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    app = _app_key(request, db, settings)
    if app.id != app_id:
        raise not_found("应用密钥与路径不匹配。")
    grants = _active_grants(db, app)
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(db, app, tool, grants):
        raise not_found()
    owner = db.get(Person, app.owner_id)
    department = db.get(Department, app.department_id)
    payload = tool_detail(db, tool, owner, settings.time_zone, department)
    payload["actions"] = (
        ["tools.download"]
        if payload.get("source_type") == "FILE"
        and _scope_allowed(app, grants, "tools.download")
        else []
    )
    payload.pop("my_favorite", None)
    payload.pop("my_review", None)
    return payload


@router.get("/{app_id}/tools/{tool_id}/versions")
def app_tool_versions(
    app_id: str,
    tool_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    app = _app_key(request, db, settings)
    if app.id != app_id:
        raise not_found("应用密钥与路径不匹配。")
    grants = _active_grants(db, app)
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(db, app, tool, grants):
        raise not_found()
    owner = db.get(Person, app.owner_id)
    department = db.get(Department, app.department_id)
    versions = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.state == "APPROVED",
        )
    ).all()
    visible = [
        version
        for version in versions
        if access.version_visible(db, tool, version, owner, department)
    ]
    return {
        "items": [
            version_payload(
                db, tool, version, owner, settings.time_zone, include_actions=False
            )
            for version in visible
        ],
        "next_cursor": None,
        "total": len(visible),
    }


@router.post("/{app_id}/tools/{tool_id}/downloads", status_code=201)
def app_create_download(
    app_id: str,
    tool_id: str,
    payload: ApplicationDownload,
    request: Request,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    app = _app_key(request, db, settings)
    if app.id != app_id:
        raise not_found("应用密钥与路径不匹配。")
    grants = _active_grants(db, app)
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(
        db, app, tool, grants, scope="tools.download"
    ):
        raise not_found()
    version = db.get(ToolVersion, payload.version_id)
    if version is None or version.tool_id != tool.id or version.state != "APPROVED":
        raise not_found("版本不存在或尚未批准。")
    department = db.get(Department, app.department_id)
    if not access.version_visible(db, tool, version, db.get(Person, app.owner_id), department):
        raise not_found("该版本不在应用授权范围内。")
    if version.source_type != "FILE":
        raise conflict("NOT_A_FILE", "该版本不是文件资源。")
    artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
    if not artifact_ready(artifact, settings):
        raise conflict("ARTIFACT_NOT_READY", "附件尚未通过当前策略要求的检查。")

    person_id = payload.person_id or request.headers.get("X-Delegated-Person")
    if person_id:
        delegated = db.get(Person, person_id)
        if delegated is None or delegated.org_id != app.org_id:
            raise invalid("委托用户不存在。")
        membership = access.active_membership(db, delegated.id, None, app.org_id)
        if membership is None:
            raise invalid("委托用户没有有效主属。")
        allowed_departments: set[str] = set()
        for grant in grants:
            if "tools.download" in (grant.scopes or []):
                allowed_departments |= _grant_departments(db, app, grant)
        if membership.department_id not in allowed_departments:
            raise forbidden("委托用户不在应用授权范围内。", "OUT_OF_AUDIENCE")
    else:
        person_id = app.owner_id

    now = now_utc()
    download = Download(
        org_id=app.org_id,
        tool_id=tool.id,
        version_id=version.id,
        artifact_id=artifact.id,
        person_id=person_id,
        app_id=app.id,
        assignment_id=None,
        expires_at=now + timedelta(seconds=settings.download_ttl_seconds),
    )
    db.add(download)
    db.commit()
    return {
        "download_id": download.id,
        "version_id": version.id,
        "content_path": f"/api/v1/downloads/{download.id}/content",
        "expires_at": iso(download.expires_at, settings.time_zone),
        "size_bytes": artifact.size_bytes,
        "sha256": artifact.sha256,
        "person_id": person_id,
    }


@grants_router.post("/{grant_id}/revoke")
def revoke_grant(
    grant_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    grant = lock_row(db, ApplicationGrant, grant_id)
    if grant is None or grant.org_id != person.org_id:
        raise not_found("授权不存在。")
    app = db.get(Application, grant.app_id)
    if app is None:
        raise not_found("应用不存在。")
    _owner_or_admin(db, person, app, request)
    require_if_match(request, grant.revision)
    before = {
        "status": grant.status,
        "revision": grant.revision,
    }
    grant.status = "REVOKED"
    grant.revoked_at = now_utc()
    grant.revision += 1
    audit.record(
        db,
        actor=person,
        action="application.grant.revoke",
        object_type="application_grant",
        object_id=grant.id,
        assignment=_audit_assignment(db, person, request),
        before=before,
        after=_grant_payload(grant),
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    response.headers["ETag"] = etag(grant.revision)
    return _grant_payload(grant)
