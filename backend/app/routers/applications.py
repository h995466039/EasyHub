"""Open-platform applications, grants and app-scoped catalog access."""

from __future__ import annotations

from dataclasses import dataclass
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
    ApplicationGrantRequest,
    Artifact,
    Assignment,
    Department,
    Domain,
    Download,
    Person,
    Role,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..ids import new_id
from ..schemas import (
    ApplicationCreate,
    ApplicationDelegationTokenCreate,
    ApplicationDownload,
    ApplicationGrantCreate,
    ApplicationGrantRequestCreate,
    ApplicationGrantDecision,
    ApplicationGrantReturn,
    VersionRef,
)
from ..security import (
    application_from_key,
    application_key_from_headers,
    hash_token,
    new_application_key,
)
from ..serializers import brief_department, brief_domain, tool_detail, version_payload
from ..services import (
    access,
    audit,
    delegation,
    metrics_scope,
    pagination,
    score,
    toolstats,
)
from ..services.artifacts import artifact_ready
from ..services.locking import lock_row
from ..services.preconditions import etag, require_if_match
from ..services.validation import parse_time, semver_key
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/applications", tags=["applications"])
grants_router = APIRouter(prefix="/grants", tags=["applications"])
grant_requests_router = APIRouter(prefix="/grant-requests", tags=["applications"])

APP_GRANT_RULE_VERSION = "D8-pending-v1"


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
        "delegation_mode": getattr(grant, "delegation_mode", "NONE") or "NONE",
        "valid_to": grant.valid_to.isoformat() if grant.valid_to else None,
        "status": grant.status,
        "revision": grant.revision,
        "etag": etag(grant.revision),
        "created_at": grant.created_at.isoformat() if grant.created_at else None,
        "rule_version": APP_GRANT_RULE_VERSION,
    }


def _grant_request_recipient(
    db: OrmSession,
    app: Application,
    requester_id: str,
) -> dict:
    candidates = db.execute(
        select(Assignment, Person, Role)
        .join(Person, Person.id == Assignment.person_id)
        .join(Role, Role.id == Assignment.role_id)
        .where(
            Assignment.org_id == app.org_id,
            Assignment.scope_kind == "ROOT",
            Person.status == "ACTIVE",
            Role.status == "ACTIVE",
        )
    ).all()
    eligible = {
        assignment.id
        for assignment, person, role in candidates
        if person.id not in {app.owner_id, requester_id}
        and access.assignment_effective(assignment)
        and "app.manage" in (role.permission_keys or [])
    }
    count = len(eligible)
    return {
        "kind": "independent_app_admin" if count else "unassigned",
        "label": (
            f"平台独立审批人（{count} 位可用）"
            if count
            else "未配置独立审批人，等待平台分派"
        ),
        "available": count > 0,
        "candidate_count": count,
    }


def _grant_request_payload(
    row: ApplicationGrantRequest,
    recipient: dict | None = None,
) -> dict:
    payload = {
        "id": row.id,
        "app_id": row.app_id,
        "requester_id": row.requester_id,
        "scopes": list(row.scopes or []),
        "audience_mode": row.audience_mode,
        "audience_department_ids": list(row.audience_department_ids or []),
        "delegation_mode": row.delegation_mode,
        "valid_to": row.valid_to.isoformat() if row.valid_to else None,
        "purpose": row.purpose,
        "state": row.state,
        "revision": row.revision,
        "etag": etag(row.revision),
        "supersedes_id": row.supersedes_id,
        "grant_id": row.grant_id,
        "decided_by": row.decided_by,
        "decided_assignment_id": row.decided_assignment_id,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decision_reason": row.decision_reason,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "rule_version": APP_GRANT_RULE_VERSION,
    }
    if recipient is not None:
        payload["recipient"] = recipient
    return payload


def _require_independent_app_approver(
    db: OrmSession,
    person: Person,
    request: Request,
    app: Application,
    requester_id: str,
) -> Assignment:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "审批应用授权必须明确当前管理任职。",
        )
    assignment = _audit_assignment(db, person, request)
    if assignment is None or not _is_app_admin(db, person, request):
        raise forbidden("当前任职无权审批应用授权。", "APP_GRANT_APPROVAL_FORBIDDEN")
    if person.id == requester_id or person.id == app.owner_id:
        raise forbidden("申请人或应用负责人不能审批自己的应用授权。", "APP_GRANT_APPROVAL_CONFLICT")
    return assignment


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
    app = application_from_key(db, application_key_from_headers(request.headers))
    if app is None:
        raise ApiError(401, "APP_UNAUTHENTICATED", "应用密钥无效或应用已停用。")
    if app.status == "REVOKED":
        raise forbidden("应用已撤销。", "APP_DISABLED")
    if app.status == "PAUSED":
        raise forbidden("应用已暂停。", "APP_DISABLED")
    if app.status != "ACTIVE":
        raise forbidden("应用尚未获得独立批准。", "APPLICATION_NOT_APPROVED")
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
    consumer_department_id: str | None = None,
) -> bool:
    if tool.org_id != app.org_id or tool.status != "LISTED":
        return False
    if not _scope_allowed(app, grants, scope):
        return False
    effective_dept_id = consumer_department_id or app.department_id
    department = db.get(Department, effective_dept_id)
    if department is None:
        return False
    for grant in grants:
        if scope not in (grant.scopes or []):
            continue
        departments = _grant_departments(db, app, grant)
        if department.id not in departments:
            continue
        if access.department_visible_under(
            db,
            tool.audience_mode,
            tool.owner_dept_id,
            list(tool.audience_department_ids or []),
            department.id,
        ):
            return True
    return False


@dataclass(frozen=True)
class AppConsumer:
    person: Person
    department: Department
    grants: list[ApplicationGrant]
    delegation_id: str | None = None
    delegated: bool = False


def _app_consumer(
    db: OrmSession,
    request: Request,
    app: Application,
    grants: list[ApplicationGrant],
    settings: Settings,
    *,
    scope: str,
) -> AppConsumer:
    """Resolve the verified consumer context for an application request.

    Without delegation the application acts in its registered department.
    A delegated request uses a verifiable bearer credential bound to one
    active grant and real employee. Only development/test mode accepts the
    legacy ``X-Delegated-Person`` header.
    """
    resolved = delegation.resolve(
        db,
        headers=request.headers,
        app=app,
        grants=grants,
        settings=settings,
        required_scope=scope,
    )
    if resolved is not None:
        return AppConsumer(
            person=resolved.person,
            department=resolved.department,
            grants=resolved.grants,
            delegation_id=resolved.delegation_id,
            delegated=True,
        )
    owner = db.get(Person, app.owner_id)
    department = db.get(Department, app.department_id)
    if owner is None or department is None:
        raise not_found("应用负责人或所属部门不存在。")
    effective = [
        grant
        for grant in grants
        if department.id in _grant_departments(db, app, grant)
    ]
    return AppConsumer(
        person=owner,
        department=department,
        grants=effective,
        delegation_id=None,
        delegated=False,
    )


def _app_consumer_allows(
    db: OrmSession,
    app: Application,
    grants: list[ApplicationGrant],
    person: Person,
    department: Department,
    scope: str,
    *,
    delegated: bool | None = None,
) -> bool:
    if delegated is None:
        delegated = person.id != app.owner_id
    return any(
        scope in (grant.scopes or [])
        and department.id in _grant_departments(db, app, grant)
        and (
            not delegated
            or (getattr(grant, "delegation_mode", "NONE") or "NONE") == "USER"
        )
        for grant in grants
    )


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
    primary = access.primary_department(db, person)
    department = primary
    if payload.department_id:
        department = db.get(Department, payload.department_id)
        if (
            department is None
            or department.org_id != person.org_id
            or department.status != "ACTIVE"
        ):
            raise invalid("应用所属部门不存在或已停用。")
        if (primary is None or department.id != primary.id) and not _is_app_admin(
            db, person, request
        ):
            if primary is None:
                raise forbidden("主属部门未分配，不能登记应用。", "PRIMARY_MEMBERSHIP_REQUIRED")
            raise forbidden("只能以本人主属部门登记应用。", "OUT_OF_SCOPE")
    if department is None:
        raise forbidden("主属部门未分配，不能登记应用。", "PRIMARY_MEMBERSHIP_REQUIRED")
    app = Application(
        org_id=person.org_id,
        owner_id=person.id,
        department_id=department.id,
        name=name,
        purpose=payload.purpose[:2000],
        status="PENDING",
        api_key_hash=hash_token(new_application_key()),
        scopes=[],
    )
    db.add(app)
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
    db.commit()
    response.headers["ETag"] = etag(app.revision)
    # Registration never yields a usable credential; the owner fetches one
    # with /rotate-key only after an independent grant approval activates it.
    return _app_payload(app)


@router.post("/{app_id}/grant-requests", status_code=201)
def create_grant_request(
    app_id: str,
    payload: ApplicationGrantRequestCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    app = _app_or_404(db, app_id, person)
    _owner_or_admin(db, person, app, request)
    scopes = list(dict.fromkeys(payload.scopes or ["tools.read"]))
    unknown_scopes = [scope for scope in scopes if scope not in APP_SCOPES]
    if unknown_scopes:
        raise invalid(
            "包含未知的应用权限。",
            [
                {
                    "path": "scopes",
                    "message": f"不支持的权限：{', '.join(unknown_scopes)}",
                }
            ],
        )
    mode = payload.audience.mode if payload.audience else "OWNER_ONLY"
    departments = list(payload.audience.department_ids) if payload.audience else [app.department_id]
    if mode == "OWNER_ONLY":
        departments = [app.department_id]
    if mode == "SELECTED":
        valid = {row.id for row in db.scalars(select(Department).where(Department.org_id == person.org_id, Department.status == "ACTIVE")).all()}
        departments = [item for item in departments if item in valid]
        if not departments:
            raise invalid("指定部门授权至少需要一个有效部门。")
    valid_to = parse_time(payload.valid_to, settings.time_zone, "valid_to", "到期时间")
    if valid_to is not None and valid_to <= now_utc():
        raise invalid(
            "授权到期时间必须晚于当前时间。",
            [{"path": "valid_to", "message": "请选择未来的到期时间"}],
        )
    if payload.renew_grant_id:
        grant = db.get(ApplicationGrant, payload.renew_grant_id)
        if grant is None or grant.app_id != app.id:
            raise not_found("待续期授权不存在。")
    if payload.supersedes_id:
        previous = db.get(ApplicationGrantRequest, payload.supersedes_id)
        if previous is None or previous.app_id != app.id:
            raise not_found("被修订的授权申请不存在。")
        if previous.state == "APPROVED":
            raise conflict("GRANT_REQUEST_FINAL", "已批准的申请不能再作为待审修订。")
    custom_id = (payload.request_id or "").strip()
    if custom_id:
        if len(custom_id) > 40:
            raise invalid("request_id 不能超过 40 个字符。")
        if db.get(ApplicationGrantRequest, custom_id) is not None:
            raise conflict("GRANT_REQUEST_ID_TAKEN", "该申请号已存在。")
    row = ApplicationGrantRequest(
        id=custom_id or None,
        org_id=person.org_id, app_id=app.id, requester_id=person.id,
        scopes=scopes, audience_mode=mode, audience_department_ids=departments,
        delegation_mode=payload.delegation_mode, valid_to=valid_to,
        purpose=payload.purpose[:2000], supersedes_id=payload.supersedes_id or payload.renew_grant_id,
        state="PENDING", revision=1,
    )
    db.add(row)
    db.flush()
    payload_out = _grant_request_payload(
        row, _grant_request_recipient(db, app, row.requester_id)
    )
    audit.record(db, actor=person, action="application.grant_request.create", object_type="application_grant_request", object_id=row.id, assignment=_audit_assignment(db, person, request), after=payload_out, request_id=getattr(request.state, "request_id", None))
    db.commit()
    response.headers["ETag"] = etag(row.revision)
    return payload_out


@router.get("/{app_id}/grant-requests")
def list_grant_requests(
    app_id: str,
    request: Request,
    state: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person)
    is_admin = _is_app_admin(db, person, request)
    if not is_admin and app.owner_id != person.id:
        raise not_found("应用不存在或不可见。")
    stmt = select(ApplicationGrantRequest).where(ApplicationGrantRequest.app_id == app.id)
    if state:
        stmt = stmt.where(ApplicationGrantRequest.state == state.upper())
    rows = list(
        db.scalars(
            stmt.order_by(
                ApplicationGrantRequest.created_at.desc(),
                ApplicationGrantRequest.id.desc(),
            )
        ).all()
    )
    fp = pagination.fingerprint(
        kind="application.grant_requests",
        app_id=app.id,
        viewer_id=person.id,
        reviewer=is_admin,
        assignment_id=(
            _audit_assignment(db, person, request).id if is_admin else None
        ),
        state=(state or "").upper(),
        total=len(rows),
    )
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    recipients = {
        requester_id: _grant_request_recipient(db, app, requester_id)
        for requester_id in {row.requester_id for row in window}
    }
    return pagination.page_response(
        [
            _grant_request_payload(row, recipients[row.requester_id])
            for row in window
        ],
        next_cursor,
        total=len(rows),
    )


@grant_requests_router.post("/{request_id}/return")
def return_grant_request(
    request_id: str,
    payload: ApplicationGrantReturn,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    row = lock_row(db, ApplicationGrantRequest, request_id)
    if row is None or row.org_id != person.org_id:
        raise not_found("授权申请不存在。")
    app = _app_or_404(db, row.app_id, person, lock=True)
    assignment = _require_independent_app_approver(db, person, request, app, row.requester_id)
    require_if_match(request, row.revision)
    if row.state != "PENDING":
        raise conflict("GRANT_REQUEST_FINAL", "授权申请已处理，不能重复退回。")
    recipient = _grant_request_recipient(db, app, row.requester_id)
    before = _grant_request_payload(row, recipient)
    row.state = "RETURNED"
    row.decided_by = person.id
    row.decided_assignment_id = assignment.id
    row.decided_at = now_utc()
    row.decision_reason = payload.reason.strip()
    row.revision += 1
    after = _grant_request_payload(row, recipient)
    audit.record(db, actor=person, action="application.grant_request.return", object_type="application_grant_request", object_id=row.id, assignment=assignment, before=before, reason=row.decision_reason, after=after, request_id=getattr(request.state, "request_id", None))
    db.commit()
    response.headers["ETag"] = etag(row.revision)
    return after


@router.get("")
def list_applications(
    request: Request,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    is_admin = _is_app_admin(db, person, request)
    stmt = select(Application).where(Application.org_id == person.org_id)
    if not is_admin:
        stmt = stmt.where(Application.owner_id == person.id)
    rows = list(
        db.scalars(
            stmt.order_by(Application.created_at.desc(), Application.id.desc())
        ).all()
    )
    fp = pagination.fingerprint(
        kind="applications",
        org_id=person.org_id,
        viewer_id=person.id,
        admin=is_admin,
        assignment_id=(
            _audit_assignment(db, person, request).id if is_admin else None
        ),
        total=len(rows),
    )
    window, next_cursor = pagination.paginate(
        [_app_payload(row) for row in rows], cursor, fp, limit
    )
    return pagination.page_response(window, next_cursor, total=len(rows))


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


@router.post("/{app_id}/delegation-tokens", status_code=201)
def issue_delegation_token(
    app_id: str,
    payload: ApplicationDelegationTokenCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    app = _app_or_404(db, app_id, person)
    access.require_active_employment(db, person)
    grant = db.get(ApplicationGrant, payload.grant_id)
    if (
        grant is None
        or grant.app_id != app.id
        or grant.org_id != app.org_id
    ):
        raise not_found("授权不存在。")
    token, row = delegation.issue_token(
        db,
        app=app,
        person=person,
        grant=grant,
        settings=settings,
    )
    audit.record(
        db,
        actor=person,
        action="application.delegation.issue",
        object_type="application_delegation",
        object_id=row.id,
        assignment=_audit_assignment(db, person, request),
        after={
            "app_id": app.id,
            "grant_id": grant.id,
            "person_id": person.id,
            "expires_at": row.expires_at.isoformat(),
            "credential_delivery": "returned_once_hash_only",
        },
        request_id=getattr(request.state, "request_id", None),
    )
    db.commit()
    request.state.idempotency_redact_fields = ("token",)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {
        "delegation_id": row.id,
        "token": token,
        "token_type": "delegated_user",
        "app_id": app.id,
        "grant_id": grant.id,
        "person_id": person.id,
        "expires_at": iso(row.expires_at, settings.time_zone),
        "header": "X-Delegation-Token",
        "credential_delivery": "returned_once_hash_only",
    }


@router.post("/{app_id}/rotate-key")
def rotate_key(
    app_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person, lock=True)
    if app.owner_id != person.id:
        if not _is_app_admin(db, person, request):
            raise not_found("应用不存在或不可见。")
        raise forbidden("只有应用负责人可以领取或轮换接入凭据。", "APP_OWNER_ONLY")
    require_if_match(request, app.revision)
    if app.status == "PENDING":
        raise conflict("APPLICATION_NOT_APPROVED", "应用尚未获批，不能领取接入凭据。")
    if app.status == "REVOKED":
        raise forbidden("应用已撤销，不能轮换凭据。", "APP_DISABLED")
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
    request.state.idempotency_redact_fields = ("api_key",)
    response.headers["ETag"] = etag(app.revision)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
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
    if app.status == "PENDING":
        raise conflict("APPLICATION_NOT_APPROVED", "应用尚未获批，不能暂停。")
    if app.status == "REVOKED":
        raise forbidden("应用已撤销，不能暂停。", "APP_DISABLED")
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
    if app.status == "PENDING":
        raise conflict("APPLICATION_NOT_APPROVED", "应用尚未获批，不能恢复。")
    if app.status == "REVOKED":
        raise forbidden("应用已撤销，不能恢复。", "APP_DISABLED")
    if app.status != "PAUSED":
        raise conflict("APPLICATION_NOT_PAUSED", "只有已暂停应用可以恢复。")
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


@router.post("/{app_id}/revoke")
def revoke_application(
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
    app.status = "REVOKED"
    app.revision += 1
    for grant in db.scalars(select(ApplicationGrant).where(ApplicationGrant.app_id == app.id, ApplicationGrant.status == "ACTIVE")).all():
        grant.status = "REVOKED"
        grant.revoked_at = now_utc()
        grant.revision += 1
    audit.record(db, actor=person, action="application.revoke", object_type="application", object_id=app.id, assignment=_audit_assignment(db, person, request), before=before, after=_app_payload(app), request_id=getattr(request.state, "request_id", None))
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
    app = _app_or_404(db, app_id, person, lock=True)
    if not payload.request_id:
        raise conflict("GRANT_REQUEST_REQUIRED", "授权必须引用待审批申请。")
    grant_request = lock_row(db, ApplicationGrantRequest, payload.request_id)
    if grant_request is None or grant_request.app_id != app.id:
        raise not_found("授权申请不存在。")
    if grant_request.state != "PENDING":
        raise conflict("GRANT_REQUEST_FINAL", "授权申请已处理，不能重复决定。")
    assignment = _require_independent_app_approver(db, person, request, app, grant_request.requester_id)
    require_if_match(request, grant_request.revision)
    if app.status == "REVOKED":
        raise forbidden("应用已撤销，不能批准新的授权。", "APP_DISABLED")
    if app.status == "PAUSED":
        raise conflict(
            "APPLICATION_PAUSED",
            "应用已暂停，请先恢复应用后再批准新的授权。",
        )
    if grant_request.valid_to is not None and grant_request.valid_to <= now_utc():
        raise conflict(
            "GRANT_REQUEST_EXPIRED",
            "授权申请的期限已过，请重新提交申请。",
        )
    scopes = list(grant_request.scopes or [])
    mode = grant_request.audience_mode
    departments = list(grant_request.audience_department_ids or [])
    grant = ApplicationGrant(
        org_id=person.org_id,
        app_id=app.id,
        scopes=scopes,
        audience_mode=mode,
        audience_department_ids=departments,
        delegation_mode=grant_request.delegation_mode or "NONE",
        valid_to=grant_request.valid_to,
        status="ACTIVE",
        revision=1,
    )
    db.add(grant)
    db.flush()
    grant_request.state = "APPROVED"
    grant_request.grant_id = grant.id
    grant_request.decided_by = person.id
    grant_request.decided_assignment_id = assignment.id
    grant_request.decided_at = now_utc()
    grant_request.revision += 1
    previous_scopes = list(app.scopes or [])
    app.scopes = list(dict.fromkeys([*previous_scopes, *scopes]))
    scope_changed = app.scopes != previous_scopes
    if app.status == "PENDING":
        app.status = "ACTIVE"
        scope_changed = True
    if scope_changed:
        app.revision += 1
    audit.record(
        db,
        actor=person,
        action="application.grant.approve",
        object_type="application_grant",
        object_id=grant.id,
        assignment=assignment,
        after=_grant_payload(grant),
        request_id=getattr(request.state, "request_id", None),
    )
    audit.record(db, actor=person, action="application.grant_request.approve", object_type="application_grant_request", object_id=grant_request.id, assignment=assignment, after=_grant_request_payload(grant_request, _grant_request_recipient(db, app, grant_request.requester_id)), request_id=getattr(request.state, "request_id", None))
    db.commit()
    response.headers["ETag"] = etag(grant.revision)
    result = _grant_payload(grant)
    result["application_status"] = app.status
    result["application_revision"] = app.revision
    result["application_etag"] = etag(app.revision)
    result["application_scopes"] = list(app.scopes or [])
    result["credential_delivery"] = "owner_rotate_key_only"
    return result


@router.get("/{app_id}/grants")
def list_grants(
    app_id: str,
    request: Request,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    app = _app_or_404(db, app_id, person)
    _owner_or_admin(db, person, app, request)
    rows = list(
        db.scalars(
            select(ApplicationGrant)
            .where(ApplicationGrant.app_id == app.id)
            .order_by(
                ApplicationGrant.created_at.desc(),
                ApplicationGrant.id.desc(),
            )
        ).all()
    )
    fp = pagination.fingerprint(
        kind="application.grants",
        app_id=app.id,
        viewer_id=person.id,
        app_revision=app.revision,
        total=len(rows),
    )
    window, next_cursor = pagination.paginate(
        [_grant_payload(row) for row in rows], cursor, fp, limit
    )
    return pagination.page_response(window, next_cursor, total=len(rows))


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
    q: str | None = None,
    kind: str | None = None,
    owner_dept_id: str | None = None,
    domain_id: str | None = None,
    author_id: str | None = None,
    tag: str | None = None,
    min_rating: float | None = None,
    limited_only: bool = False,
    sort: str = "score",
    cursor: str | None = None,
    limit: int | None = None,
    include_facets: bool = False,
):
    app = _app_key(request, db, settings)
    if app.id != app_id:
        raise not_found("应用密钥与路径不匹配。")
    grants = _active_grants(db, app)
    consumer = _app_consumer(
        db, request, app, grants, settings, scope="tools.read"
    )
    tools = [
        tool
        for tool in db.scalars(
            select(Tool).where(Tool.org_id == app.org_id, Tool.status == "LISTED")
        ).all()
        if _app_tool_visible(
            db,
            app,
            tool,
            consumer.grants,
            scope="tools.read",
            consumer_department_id=consumer.department.id,
        )
    ]
    grant_state = [
        (
            grant.id,
            grant.revision,
            tuple(sorted(grant.scopes or [])),
            grant.audience_mode,
            tuple(sorted(grant.audience_department_ids or [])),
            getattr(grant, "delegation_mode", "NONE") or "NONE",
            grant.valid_to.isoformat() if grant.valid_to else None,
        )
        for grant in sorted(consumer.grants, key=lambda row: row.id)
    ]
    visible_state = [
        (
            tool.id,
            tool.revision,
            tool.status,
            tool.owner_dept_id,
            tool.audience_mode,
            tuple(sorted(tool.audience_department_ids or [])),
            tool.current_version_id or "",
        )
        for tool in sorted(tools, key=lambda row: row.id)
    ]
    cursor_scope = pagination.fingerprint(
        app_id=app.id,
        app_revision=app.revision,
        app_scopes=tuple(sorted(app.scopes or [])),
        consumer_id=consumer.person.id,
        department_id=consumer.department.id,
        delegation_id=consumer.delegation_id,
        grants=grant_state,
        visible=visible_state,
    )
    from ..services.catalog_query import query_tools
    (window, next_cursor), total = query_tools(
        db,
        tools,
        person=consumer.person,
        q=q,
        kind=kind,
        owner_dept_id=owner_dept_id,
        domain_id=domain_id,
        author_id=author_id,
        tag=tag,
        min_rating=min_rating,
        limited_only=limited_only,
        sort=sort,
        cursor=cursor,
        limit=limit,
        fingerprint_kind=f"app:{cursor_scope}",
    )
    tools = window
    stats = toolstats.stats_for(db, [tool.id for tool in tools])
    payload = {
        "items": [
            _app_tool_brief(db, tool, settings.time_zone, stats.get(tool.id, {}))
            for tool in tools
        ],
        "next_cursor": next_cursor,
        "total": total,
    }
    if include_facets:
        from ..services.catalog_query import facets_for

        payload["facets"] = facets_for(
            db,
            [
                tool
                for tool in db.scalars(
                    select(Tool).where(
                        Tool.org_id == app.org_id,
                        Tool.status == "LISTED",
                    )
                ).all()
                if _app_tool_visible(
                    db,
                    app,
                    tool,
                    consumer.grants,
                    scope="tools.read",
                    consumer_department_id=consumer.department.id,
                )
            ],
            q=q,
            kind=kind,
            domain_id=domain_id,
            owner_dept_id=owner_dept_id,
            author_id=author_id,
            tag=tag,
            min_rating=min_rating,
            limited_only=limited_only,
        )
    return payload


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
    consumer = _app_consumer(
        db, request, app, grants, settings, scope="tools.read"
    )
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(
        db,
        app,
        tool,
        consumer.grants,
        scope="tools.read",
        consumer_department_id=consumer.department.id,
    ):
        raise not_found()
    payload = tool_detail(
        db,
        tool,
        consumer.person,
        settings.time_zone,
        consumer.department,
        settings=settings,
    )
    allowed_actions = {
        scope
        for scope in ("tools.download", "tools.open_link")
        if _app_consumer_allows(
            db,
            app,
            consumer.grants,
            consumer.person,
            consumer.department,
            scope,
            delegated=consumer.delegated,
        )
    }
    payload["actions"] = [
        action for action in payload.get("actions", []) if action in allowed_actions
    ]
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
    consumer = _app_consumer(
        db, request, app, grants, settings, scope="tools.read"
    )
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(
        db,
        app,
        tool,
        consumer.grants,
        scope="tools.read",
        consumer_department_id=consumer.department.id,
    ):
        raise not_found()
    versions = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.state == "APPROVED",
        )
    ).all()
    visible = [
        version
        for version in versions
        if access.version_visible(
            db, tool, version, consumer.person, consumer.department
        )
    ]
    visible.sort(
        key=lambda version: semver_key(version.semver or "0.0.0"),
        reverse=True,
    )
    can_download = _app_consumer_allows(
        db,
        app,
        consumer.grants,
        consumer.person,
        consumer.department,
        "tools.download",
        delegated=consumer.delegated,
    )
    can_open_link = _app_consumer_allows(
        db,
        app,
        consumer.grants,
        consumer.person,
        consumer.department,
        "tools.open_link",
        delegated=consumer.delegated,
    )
    items = []
    for version in visible:
        payload = version_payload(
            db,
            tool,
            version,
            consumer.person,
            settings.time_zone,
            include_actions=False,
            settings=settings,
        )
        actions: list[str] = []
        if payload.get("distributable") and can_download:
            actions.append("tools.download")
        if (
            payload.get("source_type") == "URL"
            and payload.get("available")
            and payload.get("source_url")
            and can_open_link
        ):
            actions.append("tools.open_link")
        payload["actions"] = actions
        items.append(payload)
    return {
        "items": items,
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
    consumer = _app_consumer(
        db, request, app, grants, settings, scope="tools.download"
    )
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(
        db,
        app,
        tool,
        consumer.grants,
        scope="tools.download",
        consumer_department_id=consumer.department.id,
    ):
        raise not_found()
    version = db.get(ToolVersion, payload.version_id)
    if version is None or version.tool_id != tool.id or version.state != "APPROVED":
        raise not_found("版本不存在或尚未批准。")
    if not access.version_visible(
        db, tool, version, consumer.person, consumer.department
    ):
        raise not_found("该版本不在应用授权范围内。")
    if version.source_type != "FILE":
        raise conflict("NOT_A_FILE", "该版本不是文件资源。")
    artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
    if not artifact_ready(artifact, settings):
        raise conflict("ARTIFACT_NOT_READY", "附件尚未通过当前策略要求的检查。")

    if payload.person_id and payload.person_id != consumer.person.id:
        raise invalid(
            "下载请求中的使用者与已核验的委托上下文不一致。",
            [{"path": "person_id", "message": "请使用委托上下文中的使用者"}],
        )
    person_id = consumer.person.id

    now = now_utc()
    download = Download(
        org_id=app.org_id,
        tool_id=tool.id,
        version_id=version.id,
        artifact_id=artifact.id,
        person_id=person_id,
        app_id=app.id,
        delegation_id=consumer.delegation_id,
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


def _open_link_for_app(
    app: Application,
    tool_id: str,
    payload: VersionRef,
    request: Request,
    db: OrmSession,
    settings: Settings,
) -> dict:
    grants = _active_grants(db, app)
    consumer = _app_consumer(
        db, request, app, grants, settings, scope="tools.open_link"
    )
    if not _app_consumer_allows(
        db,
        app,
        consumer.grants,
        consumer.person,
        consumer.department,
        "tools.open_link",
        delegated=consumer.delegated,
    ):
        raise forbidden("应用没有有效的外链访问授权。", "APP_LINK_FORBIDDEN")
    tool = db.get(Tool, tool_id)
    if tool is None or not _app_tool_visible(
        db,
        app,
        tool,
        consumer.grants,
        scope="tools.open_link",
        consumer_department_id=consumer.department.id,
    ):
        raise not_found()
    version = db.get(ToolVersion, payload.version_id)
    if version is None or version.tool_id != tool.id:
        raise not_found("版本不存在或不可见。")
    if not access.version_visible(
        db, tool, version, consumer.person, consumer.department
    ):
        raise not_found("该版本不在应用授权范围内。")
    if version.source_type != "URL" or not version.https_url:
        raise conflict("NOT_A_LINK", "该版本是文件资源，不提供外链访问。")
    now = now_utc()
    provider_dept_id = score.owner_at(db, tool, now)
    consumer_dept_id = consumer.department.id
    fact = UsageFact(
        org_id=tool.org_id,
        type="LINK_OPEN",
        tool_id=tool.id,
        version_id=version.id,
        person_id=consumer.person.id,
        app_id=app.id,
        channel="APP",
        occurred_at=now,
        provider_dept_id=provider_dept_id,
        consumer_dept_id=consumer_dept_id,
        provider_path_ids=metrics_scope.department_path(db, provider_dept_id),
        consumer_path_ids=metrics_scope.department_path(db, consumer_dept_id),
        source_ref=new_id("lo"),
    )
    db.add(fact)
    db.commit()
    return {
        "https_url": version.https_url,
        "opened_at": iso(now, settings.time_zone),
        "link_open_id": fact.id,
    }


@router.post("/{app_id}/tools/{tool_id}/link-opens")
def app_open_link(
    app_id: str,
    tool_id: str,
    payload: VersionRef,
    request: Request,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    app = _app_key(request, db, settings)
    if app.id != app_id:
        raise not_found("应用密钥与路径不匹配。")
    return _open_link_for_app(app, tool_id, payload, request, db, settings)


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
