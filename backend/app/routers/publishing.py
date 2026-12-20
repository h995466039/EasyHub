"""Publishing pipeline: drafts, artifacts, previews, submission, lifecycle."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import KIND_MANIFEST_FIELDS, UPLOAD_POLICY_REVISION
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, forbidden, invalid, not_found, too_large, unsupported_media
from ..ids import new_id
from ..models import (
    Approval,
    Artifact,
    Assignment,
    Department,
    Person,
    Tool,
    ToolVersion,
    Transfer,
)
from ..schemas import (
    Audience,
    ReasonRequest,
    Source,
    SubmitRequest,
    ToolCreate,
    TransferConfirm,
    TransferCreate,
    VersionCreate,
    VersionPatch,
)
from ..serializers import audience_payload, brief_department, brief_person
from ..services import access, audit, orgtree, pagination, preview, score, transfers as transfer_rules
from ..services.artifacts import artifact_payload, artifact_ready, check_summary
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, require_if_match
from ..services.version_diff import version_changes
from ..services.validation import (
    normalize_tags,
    optional_text,
    require_text,
    semver_key,
    validate_https_url,
    validate_semver,
)
from ..timeutil import iso, now_utc

router = APIRouter(tags=["publishing"])

NAME_MAX = 60
SUMMARY_MAX = 200
INSTRUCTIONS_MAX = 5000


def _require_header(request: Request) -> str:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "管理请求必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    return assignment_id


def _acting_assignment(
    db: OrmSession,
    person: Person,
    request: Request,
    *,
    permission: str | None = None,
    department_id: str | None = None,
) -> Assignment | None:
    assignment_id = request.headers.get("X-Assignment-Id")
    if permission is not None:
        return access.require_permission(
            db,
            person,
            permission,
            assignment_id=assignment_id,
            department_id=department_id,
        )
    assignments = access.active_assignments(db, person.id, person.org_id)
    roles = access.roles_by_id(db, assignments)
    effective = [
        row for row in assignments if access.active_role(roles.get(row.role_id))
    ]
    if assignment_id:
        selected = next((row for row in effective if row.id == assignment_id), None)
        if selected is None:
            raise forbidden("当前任职已失效或不属于你。", "ASSIGNMENT_INVALID")
        return selected
    if not effective:
        return None
    return sorted(
        effective,
        key=lambda row: (
            0 if row.scope_kind != "SELF" else 1,
            row.scope_kind,
            row.id,
        ),
    )[0]


def _owned_tool(db: OrmSession, tool_id: str, person: Person, *, lock: bool = False) -> Tool:
    tool = lock_row(db, Tool, tool_id) if lock else db.get(Tool, tool_id)
    if tool is None or tool.org_id != person.org_id or tool.maintainer_id != person.id:
        raise not_found()
    return tool


def _owned_version(
    db: OrmSession, version_id: str, person: Person, *, lock: bool = False
) -> tuple[ToolVersion, Tool]:
    version = (
        lock_row(db, ToolVersion, version_id)
        if lock
        else db.get(ToolVersion, version_id)
    )
    if version is None:
        raise not_found()
    tool = lock_row(db, Tool, version.tool_id) if lock else db.get(Tool, version.tool_id)
    if tool is None or tool.org_id != person.org_id or tool.maintainer_id != person.id:
        raise not_found()
    return version, tool


def _validate_domain(db: OrmSession, org_id: str, domain_id: str | None) -> None:
    if not domain_id:
        return
    from ..models import Domain

    domain = db.get(Domain, domain_id)
    if domain is None or domain.org_id != org_id or domain.status != "ACTIVE":
        raise invalid(
            "领域不存在或已停用。",
            [{"path": "domain_id", "message": "请选择有效领域"}],
        )


def _apply_basic(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion,
    payload: ToolCreate | VersionCreate | VersionPatch,
    settings: Settings,
) -> None:
    """Apply only the fields explicitly carried by the request to the version.

    Omitted fields stay untouched; explicit empty strings/null clear a draft
    field so the echoed draft matches what was saved. Tool-level listed fields
    are projection of an approved version and never written here.
    """
    present = set(getattr(payload, "model_fields_set", set()) or set())
    if "kind" in present and getattr(payload, "kind", None) is not None:
        version.kind = payload.kind  # type: ignore[assignment]
    if "name" in present:
        version.name = optional_text(
            getattr(payload, "name", None), "name", label="名称", max_len=NAME_MAX
        )
    if "summary" in present:
        version.summary = optional_text(
            getattr(payload, "summary", None), "summary", label="用途", max_len=SUMMARY_MAX
        )
    if "instructions" in present:
        version.instructions = optional_text(
            getattr(payload, "instructions", None),
            "instructions",
            label="使用说明",
            max_len=INSTRUCTIONS_MAX,
        )
    if "domain_id" in present:
        domain_id = getattr(payload, "domain_id", None)
        if domain_id:
            _validate_domain(db, tool.org_id, domain_id)
            version.domain_id = domain_id
        else:
            version.domain_id = None
    if "tags" in present:
        raw_tags = getattr(payload, "tags", None)
        version.tags = normalize_tags(raw_tags) if raw_tags is not None else []
    if "icon_key" in present:
        icon = (getattr(payload, "icon_key", None) or "").strip()
        if icon and not icon.replace("-", "").replace("_", "").isalnum():
            raise invalid("icon_key 只能包含字母、数字、下划线和短横线。")
        if icon:
            version.icon_key = icon
        elif "icon_key" in present:
            version.icon_key = None
    version.updated_at = now_utc()


def _apply_audience(
    db: OrmSession, tool: Tool, version: ToolVersion, audience: Audience | None, *, present: bool = False
) -> None:
    if audience is None:
        if present:
            version.audience_mode = "OWNER_ONLY"
            version.audience_department_ids = []
            version.audience_revision = (version.audience_revision or 1) + 1
        return
    mode = audience.mode
    selected: list[str] = []
    if mode == "SELECTED":
        departments = orgtree.all_departments(db, tool.org_id)
        valid = {row.id for row in departments if row.status == "ACTIVE"}
        for department_id in audience.department_ids:
            if department_id in valid:
                selected.append(department_id)
        selected = list(dict.fromkeys(selected))
        # Drafts may be saved before selecting target departments; submit
        # completeness and preview block an incomplete SELECTED audience.
        version.audience_department_ids = selected
    else:
        version.audience_department_ids = []
    version.audience_mode = mode
    version.audience_revision = (version.audience_revision or 1) + 1


def _apply_source(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion,
    source: Source | None,
    person: Person,
    *,
    present: bool = False,
) -> None:
    if source is None:
        if present:
            version.source_type = None
            version.artifact_id = None
            version.https_url = None
        return
    if source.type == "FILE":
        if source.https_url:
            raise invalid("文件来源不能同时携带外链地址。")
        if not source.artifact_id:
            raise invalid("文件来源必须提供 artifact_id。")
        artifact = db.get(Artifact, source.artifact_id)
        if (
            artifact is None
            or artifact.org_id != tool.org_id
            or artifact.uploaded_by_id != person.id
        ):
            raise invalid(
                "附件不存在或不属于你。",
                [{"path": "source.artifact_id", "message": "请重新上传附件"}],
            )
        version.source_type = "FILE"
        version.artifact_id = artifact.id
        version.https_url = None
    elif source.type == "URL":
        if source.artifact_id:
            raise invalid("外链来源不能同时携带 artifact_id。")
        url = validate_https_url(source.https_url or "")
        version.source_type = "URL"
        version.artifact_id = None
        version.https_url = url


def _apply_manifest(version: ToolVersion, manifest) -> None:
    if manifest is None:
        return
    data = {key: value for key, value in manifest.model_dump().items() if value is not None}
    version.manifest = data


def _snapshot_defaults(tool: Tool) -> dict:
    return {
        "kind": tool.kind,
        "name": tool.name,
        "summary": tool.summary,
        "instructions": tool.instructions,
        "domain_id": tool.domain_id,
        "tags": list(tool.tags or []),
        "icon_key": tool.icon_key,
    }


def _version_snapshot(version: ToolVersion, tool: Tool) -> dict:
    """Snapshot of declaration fields for a version, falling back for legacy rows."""
    def pick(attr: str, default=None):
        value = getattr(version, attr, None)
        return getattr(tool, attr) if value is None else value

    return {
        "kind": pick("kind") or tool.kind,
        "name": pick("name", "") or "",
        "summary": pick("summary", "") or "",
        "instructions": pick("instructions", "") or "",
        "domain_id": version.domain_id if version.domain_id is not None else tool.domain_id,
        "tags": list(version.tags) if version.tags is not None else list(tool.tags or []),
        "icon_key": pick("icon_key", "") or "",
    }


def _project_version_to_tool(tool: Tool, version: ToolVersion) -> None:
    snapshot = _version_snapshot(version, tool)
    tool.kind = snapshot["kind"]
    tool.name = snapshot["name"]
    tool.summary = snapshot["summary"]
    tool.instructions = snapshot["instructions"]
    tool.domain_id = snapshot["domain_id"]
    tool.tags = snapshot["tags"]
    tool.icon_key = snapshot["icon_key"] or tool.kind.lower()
    tool.audience_mode = version.audience_mode
    tool.audience_department_ids = list(version.audience_department_ids or [])


def _progress_step(version: ToolVersion) -> str:
    if not (version.name or "").strip() or not (version.summary or "").strip():
        return "basic"
    if not version.source_type:
        return "source"
    return "audience"


def _version_payload(db: OrmSession, tool: Tool, version: ToolVersion, tz: str, *, full: bool = True) -> dict:
    artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
    snapshot = _version_snapshot(version, tool)
    current = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    editable = version.state in {"DRAFT", "RETURNED"}
    inherited_source = bool(
        editable
        and current is not None
        and current.id != version.id
        and current.source_type == version.source_type
        and current.artifact_id == version.artifact_id
        and current.https_url == version.https_url
    )
    confirmed = bool(
        getattr(version, "source_confirmed", False)
        or current is None
        or current.id == version.id
    )
    payload = {
        "id": version.id,
        "tool_id": tool.id,
        "state": version.state,
        "step": version.draft_step if version.state in {"DRAFT", "RETURNED"} else None,
        "revision": version.revision,
        "etag": etag(version.revision),
        "semver": version.semver,
        "change_note": version.change_note,
        "source": {
            "type": version.source_type,
            "artifact_id": version.artifact_id,
            "https_url": version.https_url,
        },
        "manifest": dict(version.manifest or {}),
        "audience": audience_payload(
            db, version.audience_mode, tool.owner_dept_id, list(version.audience_department_ids or [])
        ),
        "audience_revision": version.audience_revision or 1,
        "updated_at": iso(version.updated_at, tz),
        "returned_reason": version.returned_reason,
        "source_confirmed": confirmed,
        "inherited_source": inherited_source,
        "requires_source_confirmation": inherited_source and not confirmed,
        "requires_change_note": bool(current is not None and current.id != version.id),
        "submitted_at": iso(version.submitted_at, tz),
        "published_at": iso(version.published_at, tz),
    }
    if artifact is not None:
        payload["artifact"] = artifact_payload(artifact)
    if full:
        payload.update(
            {
                "tool": {"id": tool.id, "name": snapshot["name"], "kind": snapshot["kind"]},
                "kind": snapshot["kind"],
                "name": snapshot["name"],
                "summary": snapshot["summary"],
                "instructions": snapshot["instructions"],
                "domain_id": snapshot["domain_id"],
                "tags": snapshot["tags"],
                "icon_key": snapshot["icon_key"],
            }
        )
    return payload


def _completeness(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion,
    settings: Settings | None = None,
    *,
    owner_dept_id: str | None = None,
) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    snapshot = _version_snapshot(version, tool)
    current = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    is_subsequent = current is not None and current.id != version.id

    def missing(path: str, message: str, code: str = "FIELD_MISSING") -> None:
        fields.append({"path": path, "message": message, "code": code})

    if not str(snapshot["name"]).strip():
        missing("name", "请填写名称")
    if not str(snapshot["summary"]).strip():
        missing("summary", "请填写用途")
    if not str(snapshot["instructions"]).strip():
        missing("instructions", "请填写使用说明")
    if not version.semver:
        missing("semver", "请填写版本号")
    if is_subsequent and not (version.change_note or "").strip():
        missing("change_note", "请填写本次更新说明", "CHANGE_NOTE_REQUIRED")
    if (
        is_subsequent
        and current is not None
        and current.source_type == version.source_type
        and current.artifact_id == version.artifact_id
        and current.https_url == version.https_url
        and not getattr(version, "source_confirmed", False)
    ):
        missing(
            "source_confirmation",
            "请明确确认是否沿用旧版本的文件或外链来源",
            "SOURCE_CONFIRMATION_REQUIRED",
        )
    if not version.source_type:
        missing("source", "请提供文件或外链来源")
    elif version.source_type == "FILE":
        artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
        if artifact is None:
            missing("source.artifact_id", "请上传附件")
        elif not artifact_ready(artifact, settings):
            if settings is not None and settings.file_check_level == "CONTENT" and (artifact.check_level or "BASIC") == "BASIC":
                missing("source.artifact_id", "当前附件仅通过基础格式检查，尚未完成内容检查")
            else:
                missing("source.artifact_id", "附件尚未通过检查")
    manifest = version.manifest or {}
    if not str(manifest.get("environment") or "").strip():
        missing("manifest.environment", "请填写适用环境")
    if not str(manifest.get("data_access") or "").strip():
        missing("manifest.data_access", "请填写数据访问声明")
    for key in KIND_MANIFEST_FIELDS.get(snapshot["kind"] or tool.kind, ()):
        if not str(manifest.get(key) or "").strip():
            missing(f"manifest.{key}", "请补充该类型必填说明")
    if version.audience_mode == "SELECTED" and not [
        item
        for item in (version.audience_department_ids or [])
        if item != (owner_dept_id or tool.owner_dept_id)
    ]:
        missing("audience.department_ids", "指定团队模式至少选择一个其他团队")
    return fields


def _validate_semver_for_tool(db: OrmSession, tool: Tool, version: ToolVersion) -> None:
    semver = validate_semver(version.semver or "")
    version.semver = semver
    duplicate = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.semver == semver,
            ToolVersion.id != version.id,
        )
    ).first()
    if duplicate is not None:
        raise conflict("SEMVER_TAKEN", "该版本号已被同一工具使用。")
    if tool.current_version_id and tool.current_version_id != version.id:
        current = db.get(ToolVersion, tool.current_version_id)
        if current is not None and current.semver and semver_key(semver) <= semver_key(current.semver):
            raise invalid(
                "新版本必须高于当前已上架版本。",
                [{"path": "semver", "message": f"需高于 {current.semver}"}],
            )


def _semver_blockers(
    db: OrmSession, tool: Tool, version: ToolVersion
) -> list[dict[str, str]]:
    if not version.semver:
        return []
    try:
        semver = validate_semver(version.semver)
    except ApiError as exc:
        return [
            {
                "code": "INVALID_SEMVER",
                "path": "semver",
                "message": exc.message,
            }
        ]
    duplicate = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.semver == semver,
            ToolVersion.id != version.id,
        )
    ).first()
    if duplicate is not None:
        return [
            {
                "code": "SEMVER_TAKEN",
                "path": "semver",
                "message": "该版本号已被同一工具使用。",
            }
        ]
    if tool.current_version_id and tool.current_version_id != version.id:
        current = db.get(ToolVersion, tool.current_version_id)
        if (
            current is not None
            and current.semver
            and semver_key(semver) <= semver_key(current.semver)
        ):
            return [
                {
                    "code": "SEMVER_NOT_HIGHER",
                    "path": "semver",
                    "message": f"新版本必须高于当前已上架版本 {current.semver}。",
                }
            ]
    return []


def _current_owner(db: OrmSession, tool: Tool, person: Person) -> tuple[str, str, bool]:
    """Return (owner_department_id, maintainer_id, ownership_changed)."""
    if tool.first_listed_at is not None or tool.status != "DRAFT":
        return tool.owner_dept_id, tool.maintainer_id, False
    department = access.primary_department(db, person)
    if department is None:
        raise forbidden("你的主属部门尚未分配，暂不能提交。", "PRIMARY_MEMBERSHIP_REQUIRED")
    changed = department.id != tool.owner_dept_id
    return department.id, person.id, changed


def _build_transient_approval(
    tool: Tool, version: ToolVersion, person: Person, owner_dept_id: str
) -> Approval:
    return Approval(
        id="ap_probe",
        org_id=tool.org_id,
        subject_type="VERSION",
        tool_id=tool.id,
        version_id=version.id,
        submitted_by_id=person.id,
        scope_kind="DEPARTMENT",
        scope_id=owner_dept_id,
        scope_label="",
        state="OPEN",
    )


def _reviewer_for(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion,
    person: Person,
    owner_dept_id: str,
) -> tuple[Approval, Person | None, str, str]:
    scope_kind, scope_id, scope_label = access.approval_scope_for_audience(
        db,
        tool.org_id,
        owner_dept_id,
        version.audience_mode,
        list(version.audience_department_ids or []),
    )
    probe = _build_transient_approval(tool, version, person, owner_dept_id)
    probe.scope_kind = scope_kind
    probe.scope_id = scope_id
    probe.scope_label = scope_label
    reviewer = access.find_reviewer(db, probe)
    return probe, reviewer, scope_kind, scope_label


@router.post("/tools", status_code=201)
def create_tool_draft(
    payload: ToolCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    department = access.require_active_employment(db, person)
    assignment = _acting_assignment(db, person, request, permission="tools.create")
    tool = Tool(
        org_id=person.org_id,
        kind=payload.kind,
        creator_id=person.id,
        origin_dept_id=department.id,
        owner_dept_id=department.id,
        maintainer_id=person.id,
        status="DRAFT",
        icon_key=(payload.icon_key or payload.kind.lower()),
        audience_mode="OWNER_ONLY",
        revision=1,
    )
    db.add(tool)
    db.flush()
    version = ToolVersion(
        id=new_id("v"),
        tool_id=tool.id,
        semver=payload.semver,
        change_note=payload.change_note or "",
        manifest={},
        state="DRAFT",
        draft_step="basic",
        audience_mode="OWNER_ONLY",
        audience_revision=1,
        kind=payload.kind,
        name="",
        summary="",
        instructions="",
        domain_id=None,
        tags=[],
        icon_key=(payload.icon_key or payload.kind.lower()),
        revision=1,
    )
    db.add(version)
    db.flush()
    present = set(getattr(payload, "model_fields_set", set()) or set())
    _apply_basic(db, tool, version, payload, settings)
    _apply_audience(db, tool, version, payload.audience, present="audience" in present)
    _apply_source(db, tool, version, payload.source, person, present="source" in present)
    _apply_manifest(version, payload.manifest)
    version.draft_step = _progress_step(version)
    _project_version_to_tool(tool, version)
    if not tool.icon_key:
        tool.icon_key = payload.kind.lower()
    score.record_ownership(
        db,
        tool,
        owner_dept_id=department.id,
        maintainer_id=person.id,
        effective_at=tool.created_at,
    )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="tool.draft_created",
        object_type="tool",
        object_id=tool.id,
        object_snapshot={"name": tool.name, "kind": tool.kind},
        after={"version_id": version.id},
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(version.revision)
    response.headers["Location"] = f"/api/v1/tools/{tool.id}"
    return {
        "tool_id": tool.id,
        "version_id": version.id,
        "state": version.state,
        "revision": version.revision,
    }


@router.post("/tools/{tool_id}/versions", status_code=201)
def create_version(
    tool_id: str,
    payload: VersionCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = _owned_tool(db, tool_id, person, lock=True)
    access.require_active_employment(db, person)
    assignment = _acting_assignment(db, person, request)
    existing = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.state.in_(("DRAFT", "RETURNED")),
        )
    ).first()
    if existing is not None:
        raise conflict(
            "DRAFT_EXISTS",
            "该工具已有未提交的草稿，请先提交或删除。",
            details={"version_id": existing.id},
        )
    semver = validate_semver(payload.semver)
    duplicate = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id, ToolVersion.semver == semver
        )
    ).first()
    if duplicate is not None:
        raise conflict("SEMVER_TAKEN", "该版本号已被同一工具使用。")
    if tool.current_version_id:
        current = db.get(ToolVersion, tool.current_version_id)
        if current is not None and current.semver and semver_key(semver) <= semver_key(current.semver):
            raise invalid(
                "新版本必须高于当前已上架版本。",
                [{"path": "semver", "message": f"需高于 {current.semver}"}],
            )
    base_version = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    base = _version_snapshot(base_version, tool) if base_version is not None else _snapshot_defaults(tool)
    version = ToolVersion(
        id=new_id("v"),
        tool_id=tool.id,
        semver=semver,
        change_note=payload.change_note or "",
        manifest=dict(((base_version.manifest if base_version else {}) or {})),
        source_type=base_version.source_type if base_version is not None else None,
        artifact_id=base_version.artifact_id if base_version is not None else None,
        https_url=base_version.https_url if base_version is not None else None,
        state="DRAFT",
        draft_step="source" if base_version is not None else "basic",
        audience_mode=base_version.audience_mode if base_version is not None else tool.audience_mode,
        audience_department_ids=list(
            (base_version.audience_department_ids if base_version is not None else tool.audience_department_ids) or []
        ),
        audience_revision=base_version.audience_revision if base_version is not None else 1,
        kind=base["kind"],
        name=base["name"],
        summary=base["summary"],
        instructions=base["instructions"],
        domain_id=base["domain_id"],
        tags=base["tags"],
        icon_key=base["icon_key"],
        revision=1,
    )
    db.add(version)
    db.flush()
    present = set(getattr(payload, "model_fields_set", set()) or set())
    _apply_basic(db, tool, version, payload, settings)
    _apply_audience(db, tool, version, payload.audience, present="audience" in present)
    _apply_source(db, tool, version, payload.source, person, present="source" in present)
    _apply_manifest(version, payload.manifest)
    if base_version is not None and hasattr(ToolVersion, "source_confirmed"):
        version.source_confirmed = bool(
            "source" in present
            and payload.source is not None
            or getattr(payload, "confirm_inherited_source", False)
        )
    version.draft_step = _progress_step(version)
    if base_version is not None and not getattr(version, "source_confirmed", False):
        version.draft_step = "source"
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="version.draft_created",
        object_type="version",
        object_id=version.id,
        object_snapshot={"tool_id": tool.id, "semver": version.semver},
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(version.revision)
    response.headers["Location"] = f"/api/v1/versions/{version.id}"
    return {
        "tool_id": tool.id,
        "version_id": version.id,
        "state": version.state,
        "revision": version.revision,
        "draft_step": version.draft_step,
        "source_inherited": base_version is not None,
        "requires_source_confirmation": bool(
            base_version is not None and not getattr(version, "source_confirmed", False)
        ),
        "inherited_fields": (
            ["source", "manifest", "name", "summary", "instructions", "domain_id", "tags", "audience"]
            if base_version is not None
            else []
        ),
    }


@router.get("/versions/{version_id}")
def get_version(
    version_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    version, tool = _owned_version(db, version_id, person)
    return _version_payload(db, tool, version, settings.time_zone)


@router.patch("/versions/{version_id}")
def patch_version(
    version_id: str,
    payload: VersionPatch,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    version, tool = _owned_version(db, version_id, person, lock=True)
    assignment = _acting_assignment(db, person, request)
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_EDITABLE", "已提交或已批准的版本不能原地修改。")
    require_if_match(request, version.revision)
    present = set(getattr(payload, "model_fields_set", set()) or set())
    _apply_basic(db, tool, version, payload, settings)
    if "semver" in present:
        raw_semver = (payload.semver or "").strip()
        version.semver = validate_semver(raw_semver) if raw_semver else None
        if version.semver:
            duplicate = db.scalars(
                select(ToolVersion).where(
                    ToolVersion.tool_id == tool.id,
                    ToolVersion.semver == version.semver,
                    ToolVersion.id != version.id,
                )
            ).first()
            if duplicate is not None:
                raise conflict(
                    "SEMVER_TAKEN", "该版本号已被同一工具使用。"
                )
    if payload.change_note is not None:
        version.change_note = payload.change_note
    _apply_audience(db, tool, version, payload.audience, present="audience" in present)
    _apply_source(db, tool, version, payload.source, person, present="source" in present)
    _apply_manifest(version, payload.manifest)
    if hasattr(ToolVersion, "source_confirmed"):
        if "source" in present:
            version.source_confirmed = payload.source is not None
        elif getattr(payload, "confirm_inherited_source", False):
            version.source_confirmed = True
    if payload.step is not None:
        version.draft_step = payload.step
    elif not version.draft_step:
        version.draft_step = _progress_step(version)
    if version.state == "RETURNED":
        version.state = "DRAFT"
        # Keep the previous return opinion visible while revising.
    version.revision += 1
    version.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="version.draft_updated",
        object_type="version",
        object_id=version.id,
        after={"step": version.draft_step, "semver": version.semver},
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(version.revision)
    return _version_payload(db, tool, version, settings.time_zone)


@router.delete("/versions/{version_id}", status_code=204)
def delete_version(
    version_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    version, tool = _owned_version(db, version_id, person, lock=True)
    assignment = _acting_assignment(db, person, request)
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_DELETABLE", "只能删除未提交的草稿。")
    require_if_match(request, version.revision)
    if tool.current_version_id == version.id:
        raise conflict("VERSION_IN_USE", "当前发布版本不能删除，请使用归档。")
    other = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id, ToolVersion.id != version.id
        )
    ).first()
    db.delete(version)
    if other is None:
        db.delete(tool)
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="version.deleted",
        object_type="version",
        object_id=version.id,
        object_snapshot={"tool_id": tool.id, "semver": version.semver},
        request_id=request.state.request_id,
    )
    db.commit()
    return Response(status_code=204)


@router.post("/artifacts", status_code=201)
async def upload_artifact(
    request: Request,
    file: UploadFile = File(...),
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    access.require_active_employment(db, person)
    assignment = _acting_assignment(db, person, request, permission="tools.create")
    filename = Path(file.filename or "upload.bin").name
    suffix = Path(filename).suffix.lower()
    if suffix not in settings.allowed_extensions:
        raise unsupported_media(
            f"允许的文件类型：{'、'.join(settings.allowed_extensions)}"
        )
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise too_large(f"文件不能超过 {settings.max_upload_bytes} 字节。")
    if not content:
        raise invalid("上传文件为空。", [{"path": "file", "message": "请选择非空文件"}])
    artifact_id = new_id("art")
    relative = f"artifacts/{artifact_id}.bin"
    target = settings.storage_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    checked = now_utc()
    if settings.file_check_level == "CONTENT":
        state = "NOT_CONNECTED"
        reason = "尚未接入内容检查服务，附件暂不能用于正式分发"
    else:
        state = "PASSED"
        reason = "基础格式检查通过（扩展名、大小、非空与 SHA-256），未做内容扫描"
    artifact = Artifact(
        id=artifact_id,
        org_id=person.org_id,
        filename=filename,
        size_bytes=len(content),
        sha256=digest,
        object_ref=relative,
        check_state=state,
        check_level=settings.file_check_level,
        policy_revision=settings.file_check_policy_revision,
        checked_at=checked,
        check_reason=reason,
        uploaded_by_id=person.id,
    )
    db.add(artifact)
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="artifact.uploaded",
        object_type="artifact",
        object_id=artifact.id,
        object_snapshot={"filename": filename, "size_bytes": len(content)},
        request_id=request.state.request_id,
    )
    db.commit()
    return artifact_payload(artifact, settings)


@router.get("/artifacts/{artifact_id}")
def get_artifact(
    artifact_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    artifact = db.get(Artifact, artifact_id)
    if artifact is None or artifact.org_id != person.org_id:
        raise not_found()
    if artifact.uploaded_by_id != person.id:
        raise not_found()
    return artifact_payload(artifact, settings)


def _version_changes(
    db: OrmSession, tool: Tool, version: ToolVersion
) -> list[dict]:
    current = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    if current is None:
        return []
    before = _version_snapshot(current, tool)
    after = _version_snapshot(version, tool)
    changes = []
    for field, label in (
        ("name", "名称"),
        ("summary", "用途"),
        ("instructions", "使用说明"),
        ("domain_id", "领域"),
        ("tags", "标签"),
        ("kind", "类型"),
    ):
        if before.get(field) != after.get(field):
            changes.append(
                {"field": field, "label": label, "before": before.get(field), "after": after.get(field)}
            )
    if current.source_type != version.source_type or current.artifact_id != version.artifact_id or current.https_url != version.https_url:
        changes.append(
            {
                "field": "source",
                "label": "来源",
                "before": {
                    "type": current.source_type,
                    "artifact_id": current.artifact_id,
                    "https_url": current.https_url,
                },
                "after": {
                    "type": version.source_type,
                    "artifact_id": version.artifact_id,
                    "https_url": version.https_url,
                },
            }
        )
    if current.audience_mode != version.audience_mode or list(current.audience_department_ids or []) != list(version.audience_department_ids or []):
        changes.append(
            {
                "field": "audience",
                "label": "共享范围",
                "before": {
                    "mode": current.audience_mode,
                    "department_ids": list(current.audience_department_ids or []),
                },
                "after": {
                    "mode": version.audience_mode,
                    "department_ids": list(version.audience_department_ids or []),
                },
            }
        )
    return changes


@router.post("/versions/{version_id}/submit-preview")
def submit_preview(
    version_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    version, tool = _owned_version(db, version_id, person)
    access.require_active_employment(db, person)
    assignment = _acting_assignment(db, person, request)
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_EDITABLE", "该版本已提交，不能重新预览。")
    owner_dept_id, maintainer_id, ownership_changed = _current_owner(db, tool, person)
    fields = _completeness(
        db, tool, version, settings, owner_dept_id=owner_dept_id
    )
    reviewer_scope, reviewer, scope_kind, scope_label = _reviewer_for(
        db, tool, version, person, owner_dept_id
    )
    from ..models import Department

    owner_department = db.get(Department, owner_dept_id)
    previous_department = (
        db.get(Department, tool.owner_dept_id) if ownership_changed else None
    )
    artifact = (
        db.get(Artifact, version.artifact_id)
        if version.source_type == "FILE" and version.artifact_id
        else None
    )
    blockers = [
        {
            "code": field.get("code", "FIELD_MISSING"),
            "message": field["message"],
            "path": field["path"],
        }
        for field in fields
    ]
    blockers.extend(_semver_blockers(db, tool, version))
    audience_info = audience_payload(
        db,
        version.audience_mode,
        owner_dept_id,
        list(version.audience_department_ids or []),
        revision=version.audience_revision or 1,
    )
    summary = audience_info["summary"]
    changes = version_changes(db, tool, version, settings)
    if ownership_changed and previous_department is not None:
        changes.insert(
            0,
            {
                "field": "owner_department",
                "label": "资产归属",
                "before": {"id": previous_department.id, "name": previous_department.name},
                "after": {"id": owner_dept_id, "name": owner_department.name if owner_department else ""},
            },
        )
    payload = {
        "owner_dept_id": owner_dept_id,
        "maintainer_id": maintainer_id,
        "ownership_changed": ownership_changed,
        "audience_mode": version.audience_mode,
        "audience_department_ids": list(version.audience_department_ids or []),
        "audience_revision": version.audience_revision or 1,
        "scope_kind": scope_kind,
        "scope_id": reviewer_scope.scope_id,
        "scope_label": scope_label,
        "audience_policy_version": summary["policy_version"],
        "org_tree_fingerprint": transfer_rules.org_tree_fingerprint(
            db, tool.org_id
        ),
        "reviewer_available": reviewer is not None,
        "policy_revision": UPLOAD_POLICY_REVISION,
        "file_policy_revision": settings.file_check_policy_revision,
    }
    preview_row = preview.create(
        db,
        settings,
        kind="submit",
        actor=person,
        object_type="version",
        object_id=version.id,
        revision=version.revision,
        payload=payload,
    )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="version.previewed",
        object_type="version",
        object_id=version.id,
        after={"preview_id": preview_row.id, "scope_id": reviewer_scope.scope_id},
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "preview_id": preview_row.id,
        "version_id": version.id,
        "revision": version.revision,
        "expires_at": iso(preview_row.expires_at, settings.time_zone),
        "owner_department": brief_department(owner_department),
        "previous_owner_department": brief_department(previous_department),
        "maintainer": brief_person(db.get(Person, maintainer_id)),
        "ownership_changed": ownership_changed,
        "audience": {
            "mode": version.audience_mode,
            "departments": audience_info["departments"],
        },
        "audience_summary": summary,
        "approval_scope": {
            "kind": scope_kind,
            "id": reviewer_scope.scope_id,
            "label": scope_label,
        },
        "reviewer_status": "AVAILABLE" if reviewer is not None else "UNAVAILABLE",
        "reviewer_candidates": [
            brief_person(candidate)
            for _assignment, candidate in (
                access.reviewer_candidates(db, reviewer_scope)
                if reviewer is not None
                else []
            )
        ][:5],
        "changes": changes,
        "policy_revision": UPLOAD_POLICY_REVISION,
        "file_policy_revision": settings.file_check_policy_revision,
        "check_summary": check_summary(artifact, settings),
        "can_submit": not blockers,
        "confirm_required": ownership_changed
        or any(
            item.get("code") == "SOURCE_CONFIRMATION_REQUIRED" for item in fields
        ),
        "blockers": blockers,
    }


@router.post("/versions/{version_id}/submit")
def submit_version(
    version_id: str,
    payload: SubmitRequest,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    version, tool = _owned_version(db, version_id, person, lock=True)
    access.require_active_employment(db, person)
    assignment = _acting_assignment(db, person, request)
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_EDITABLE", "该版本已提交，不能重复提交。")
    require_if_match(request, version.revision)
    if not payload.preview_id:
        raise invalid(
            "请先调用提交预览并携带 preview_id。",
            [{"path": "preview_id", "message": "缺少预览凭据"}],
        )
    owner_dept_id, maintainer_id, ownership_changed = _current_owner(db, tool, person)
    fields = _completeness(
        db, tool, version, settings, owner_dept_id=owner_dept_id
    )
    if fields:
        raise ApiError(
            422,
            "INCOMPLETE_VERSION",
            "版本信息尚未填写完整。",
            fields=fields,
        )
    preview_row = preview.consume(
        db,
        preview_id=payload.preview_id,
        kind="submit",
        actor=person,
        object_id=version.id,
        revision=version.revision,
    )
    _validate_semver_for_tool(db, tool, version)
    if preview_row.payload.get("owner_dept_id") != owner_dept_id:
        raise conflict("OWNERSHIP_CHANGED", "主属已变化，请重新预览并确认归属。")
    if preview_row.payload.get("audience_mode") != version.audience_mode or list(
        preview_row.payload.get("audience_department_ids") or []
    ) != list(version.audience_department_ids or []):
        raise conflict("PREVIEW_STALE", "共享范围已变化，请重新预览后再提交。")
    current_summary = access.audience_summary(
        db,
        version.audience_mode,
        owner_dept_id,
        list(version.audience_department_ids or []),
        revision=version.audience_revision or 1,
    )
    current_scope_kind, current_scope_id, _current_scope_label = (
        access.approval_scope_for_audience(
            db,
            tool.org_id,
            owner_dept_id,
            version.audience_mode,
            list(version.audience_department_ids or []),
        )
    )
    if (
        preview_row.payload.get("audience_policy_version")
        != current_summary["policy_version"]
        or preview_row.payload.get("scope_kind") != current_scope_kind
        or preview_row.payload.get("scope_id") != current_scope_id
        or preview_row.payload.get("policy_revision") != UPLOAD_POLICY_REVISION
        or preview_row.payload.get("file_policy_revision")
        != settings.file_check_policy_revision
        or preview_row.payload.get("org_tree_fingerprint")
        != transfer_rules.org_tree_fingerprint(db, tool.org_id)
    ):
        raise conflict(
            "PREVIEW_STALE",
            "组织树、共享政策或检查政策已变化，请重新预览后再提交。",
        )
    if ownership_changed and not payload.confirm_ownership:
        raise conflict(
            "OWNERSHIP_CONFIRMATION_REQUIRED",
            "你的主属部门已变化，请确认新的归属后再提交。",
        )
    if ownership_changed:
        tool.owner_dept_id = owner_dept_id
        tool.maintainer_id = maintainer_id
        score.record_ownership(
            db,
            tool,
            owner_dept_id=owner_dept_id,
            maintainer_id=maintainer_id,
            effective_at=now_utc(),
        )
        tool.revision += 1
    scope_kind, scope_id, scope_label = access.approval_scope_for_audience(
        db,
        tool.org_id,
        tool.owner_dept_id,
        version.audience_mode,
        list(version.audience_department_ids or []),
    )
    approval = Approval(
        org_id=tool.org_id,
        subject_type="VERSION",
        tool_id=tool.id,
        version_id=version.id,
        submitted_by_id=person.id,
        scope_kind=scope_kind,
        scope_id=scope_id,
        scope_label=scope_label,
        state="UNASSIGNED",
        revision=1,
    )
    db.add(approval)
    db.flush()
    candidates = access.reviewer_candidates(db, approval)
    approval.state = "OPEN" if candidates else "UNASSIGNED"
    now = now_utc()
    version.state = "PENDING"
    version.submitted_by_id = person.id
    version.submitted_at = now
    version.returned_reason = None
    version.revision += 1
    version.updated_at = now
    tool.updated_at = now
    for _assignment, reviewer in candidates:
        notify(
            db,
            person_id=reviewer.id,
            org_id=person.org_id,
            type="approval.pending",
            text=f"「{version.name if version.name is not None else tool.name}」{version.semver} 等待审核",
            target_type="approval",
            target_id=approval.id,
        )
    notify(
        db,
        person_id=person.id,
        org_id=person.org_id,
        type="version.submitted",
        text=(
            f"「{version.name if version.name is not None else tool.name}」{version.semver} 已提交审核"
            if candidates
            else f"「{version.name if version.name is not None else tool.name}」{version.semver} 已提交，暂待分派审核人"
        ),
        target_type="approval",
        target_id=approval.id,
    )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="version.submitted",
        object_type="version",
        object_id=version.id,
        object_snapshot={"tool_id": tool.id, "semver": version.semver},
        after={"approval_id": approval.id, "scope_id": scope_id, "state": approval.state},
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "tool_id": tool.id,
        "version_id": version.id,
        "state": version.state,
        "revision": version.revision,
        "semver": version.semver,
        "submitted_at": iso(version.submitted_at, settings.time_zone),
        "approval_scope": {
            "kind": scope_kind,
            "id": scope_id,
            "label": scope_label,
        },
        "approval": {"id": approval.id, "state": approval.state},
    }


@router.post("/tools/{tool_id}/archive")
def archive_tool(
    tool_id: str,
    payload: ReasonRequest,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = lock_row(db, Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    assignment = access.require_permission(
        db,
        person,
        "tools.archive",
        assignment_id=_require_header(request),
        department_id=tool.owner_dept_id,
    )
    require_if_match(request, tool.revision)
    if tool.status != "LISTED":
        raise conflict("TOOL_NOT_LISTED", "只有已上架工具可以归档。")
    now = now_utc()
    tool.status = "ARCHIVED"
    tool.archived_at = now
    tool.status_reason = payload.reason
    tool.revision += 1
    tool.updated_at = now
    _expire_downloads(db, tool.id)
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="tool.archived",
        object_type="tool",
        object_id=tool.id,
        before={"status": "LISTED"},
        after={"status": "ARCHIVED"},
        reason=payload.reason,
        request_id=request.state.request_id,
    )
    for target_id in {tool.creator_id, tool.maintainer_id}:
        notify(
            db,
            person_id=target_id,
            org_id=tool.org_id,
            type="tool.archived",
            text=f"「{tool.name}」已归档：{payload.reason}",
            target_type="tool",
            target_id=tool.id,
        )
    db.commit()
    return {
        "id": tool.id,
        "status": tool.status,
        "revision": tool.revision,
        "etag": etag(tool.revision),
        "reason": payload.reason,
    }


@router.post("/tools/{tool_id}/suspend")
def suspend_tool(
    tool_id: str,
    payload: ReasonRequest,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = lock_row(db, Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    assignment = access.require_permission(
        db,
        person,
        "tools.suspend",
        assignment_id=_require_header(request),
        department_id=tool.owner_dept_id,
    )
    require_if_match(request, tool.revision)
    if tool.status not in {"LISTED", "SUSPENDED"}:
        raise conflict("TOOL_NOT_LISTED", "只有已上架工具可以紧急下架。")
    now = now_utc()
    tool.status = "SUSPENDED"
    tool.suspended_at = now
    tool.status_reason = payload.reason
    tool.revision += 1
    tool.updated_at = now
    _expire_downloads(db, tool.id)
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="tool.suspended",
        object_type="tool",
        object_id=tool.id,
        before={"status": "LISTED"},
        after={"status": "SUSPENDED"},
        reason=payload.reason,
        request_id=request.state.request_id,
    )
    for target_id in {tool.creator_id, tool.maintainer_id}:
        notify(
            db,
            person_id=target_id,
            org_id=tool.org_id,
            type="tool.suspended",
            text=f"「{tool.name}」已被紧急停止分发：{payload.reason}",
            target_type="tool",
            target_id=tool.id,
        )
    db.commit()
    return {
        "id": tool.id,
        "status": tool.status,
        "revision": tool.revision,
        "etag": etag(tool.revision),
        "reason": payload.reason,
    }


@router.post("/tools/{tool_id}/relist", status_code=202)
def request_relist(
    tool_id: str,
    payload: ReasonRequest,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    """Request an independent review before an archived/suspended tool returns."""
    tool = lock_row(db, Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    access.require_active_employment(db, person)
    is_maintainer = tool.maintainer_id == person.id
    if is_maintainer:
        assignment = _acting_assignment(db, person, request)
    else:
        assignment_id = _require_header(request)
        assignment = None
        for permission_key in ("tools.archive", "tools.suspend"):
            try:
                assignment = access.require_permission(
                    db,
                    person,
                    permission_key,
                    assignment_id=assignment_id,
                    department_id=tool.owner_dept_id,
                )
                break
            except ApiError as exc:
                if exc.status != 403:
                    raise
        if assignment is None:
            raise forbidden(
                "只有当前维护人或获准管理人员可以申请恢复上架。",
                "RELIST_FORBIDDEN",
            )
    require_if_match(request, tool.revision)
    if tool.status not in {"ARCHIVED", "SUSPENDED"}:
        raise conflict("TOOL_NOT_RESTRICTED", "只有已归档或紧急停止的工具需要复核恢复。")
    pending = db.scalars(
        select(Approval).where(
            Approval.tool_id == tool.id,
            Approval.subject_type == "RELIST",
            Approval.state.in_(("OPEN", "UNASSIGNED")),
        )
    ).first()
    if pending is not None:
        raise conflict(
            "RELIST_PENDING",
            "该工具已有待处理的恢复申请。",
            details={"approval_id": pending.id},
        )
    version = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    if version is None or version.state != "APPROVED":
        raise conflict("NO_APPROVED_VERSION", "该工具没有可复核恢复的已批准版本。")
    scope_kind, scope_id, scope_label = access.approval_scope_for_audience(
        db,
        tool.org_id,
        tool.owner_dept_id,
        tool.audience_mode,
        list(tool.audience_department_ids or []),
    )
    approval = Approval(
        org_id=tool.org_id,
        subject_type="RELIST",
        tool_id=tool.id,
        version_id=version.id,
        submitted_by_id=person.id,
        scope_kind=scope_kind,
        scope_id=scope_id,
        scope_label=scope_label,
        state="UNASSIGNED",
        revision=1,
    )
    db.add(approval)
    db.flush()
    candidates = access.reviewer_candidates(db, approval)
    approval.state = "OPEN" if candidates else "UNASSIGNED"
    for _candidate_assignment, reviewer in candidates:
        notify(
            db,
            person_id=reviewer.id,
            org_id=tool.org_id,
            type="approval.pending",
            text=f"「{tool.name}」申请复核恢复上架，请处理",
            target_type="approval",
            target_id=approval.id,
        )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="tool.relist_requested",
        object_type="approval",
        object_id=approval.id,
        object_snapshot={"tool_id": tool.id, "version_id": version.id},
        before={"status": tool.status},
        after={"approval_state": approval.state, "scope_id": scope_id},
        reason=payload.reason,
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(approval.revision)
    return {
        "approval_id": approval.id,
        "state": approval.state,
        "tool_id": tool.id,
        "tool_status": tool.status,
        "approval_scope": {"kind": scope_kind, "id": scope_id, "label": scope_label},
        "reason": payload.reason,
        "etag": etag(approval.revision),
    }


def _expire_downloads(db: OrmSession, tool_id: str) -> None:
    from ..models import Download

    for row in db.scalars(
        select(Download).where(
            Download.tool_id == tool_id, Download.status == "PENDING"
        )
    ).all():
        row.status = "REVOKED"


def _transfer_audience(
    db: OrmSession,
    org_id: str,
    target_dept_id: str,
    audience: Audience | None,
) -> tuple[str | None, list[str], list[dict]]:
    """Validate the proposed audience relative to the receiving department."""
    if audience is None:
        return None, [], [
            {
                "code": "AUDIENCE_REQUIRED",
                "message": "请明确选择移交后的共享范围。",
            }
        ]
    blockers: list[dict] = []
    mode = audience.mode
    selected = list(dict.fromkeys(audience.department_ids or []))
    if mode != "SELECTED":
        return mode, [], blockers
    active = {
        row.id
        for row in orgtree.all_departments(db, org_id)
        if row.status == "ACTIVE"
    }
    invalid = [item for item in selected if item not in active]
    if invalid:
        blockers.append(
            {
                "code": "INVALID_AUDIENCE_DEPARTMENT",
                "message": "共享范围包含不存在或已停用的部门。",
                "department_ids": invalid,
            }
        )
    clean = [item for item in selected if item in active and item != target_dept_id]
    if not clean:
        blockers.append(
            {
                "code": "AUDIENCE_OTHER_DEPARTMENT_REQUIRED",
                "message": "指定部门模式至少保留接收部门之外的一个有效部门。",
            }
        )
    return mode, clean, blockers


def _transfer_blockers(
    db: OrmSession,
    tool: Tool,
    target_dept_id: str,
    recipient_id: str,
    mode: str | None,
    selected: list[str],
    audience_blockers: list[dict],
) -> list[dict]:
    blockers = list(audience_blockers)
    if tool.status != "LISTED":
        blockers.append(
            {
                "code": "TOOL_NOT_LISTED",
                "message": "只有已上架工具可以办理归属移交。",
            }
        )
    pending_approval = db.scalars(
        select(Approval).where(
            Approval.tool_id == tool.id,
            Approval.subject_type.in_(("VERSION", "RELIST")),
            Approval.state.in_(("OPEN", "UNASSIGNED")),
        )
    ).first()
    if pending_approval is not None:
        blockers.append(
            {
                "code": "UNRESOLVED_SUBMISSION",
                "message": "该工具还有待审核申报，请先完成申报处理。",
                "approval_id": pending_approval.id,
            }
        )
    unresolved = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.state.in_(("DRAFT", "PENDING", "RETURNED")),
        ).order_by(ToolVersion.created_at, ToolVersion.id)
    ).all()
    if unresolved:
        blockers.append(
            {
                "code": "UNRESOLVED_VERSION",
                "message": "草稿、退回稿或待审版本须先明确处理后再移交。",
                "version_ids": [row.id for row in unresolved],
            }
        )
    pending_transfer = db.scalars(
        select(Transfer).where(
            Transfer.tool_id == tool.id,
            Transfer.state.in_(("PENDING_CONFIRM", "PENDING_APPROVAL")),
        )
    ).first()
    if pending_transfer is not None:
        blockers.append(
            {
                "code": "TRANSFER_PENDING",
                "message": "该工具已有进行中的移交申请。",
                "transfer_id": pending_transfer.id,
            }
        )
    target = db.get(Department, target_dept_id)
    if target is None or target.org_id != tool.org_id or target.status != "ACTIVE":
        blockers.append(
            {"code": "TARGET_DEPARTMENT_INVALID", "message": "接收部门不存在或已停用。"}
        )
    recipient = db.get(Person, recipient_id)
    membership = (
        access.active_membership(db, recipient.id, None, tool.org_id)
        if recipient is not None
        else None
    )
    if recipient is None or recipient.status != "ACTIVE":
        blockers.append(
            {"code": "RECIPIENT_INVALID", "message": "接收维护人不存在或不可用。"}
        )
    elif membership is None or membership.department_id != target_dept_id:
        blockers.append(
            {
                "code": "RECIPIENT_DEPARTMENT_MISMATCH",
                "message": "接收维护人当前主属须为接收部门。",
            }
        )
    sender = db.get(Person, tool.maintainer_id)
    sender_membership = access.active_membership(
        db, tool.maintainer_id, None, tool.org_id
    )
    if (
        sender is None
        or sender.status != "ACTIVE"
        or sender_membership is None
        or sender_membership.department_id != tool.owner_dept_id
    ):
        blockers.append(
            {
                "code": "SENDER_NOT_ELIGIBLE",
                "message": "当前维护人须为在岗人员且主属工具归属部门。",
            }
        )
    return blockers


def _reader_map(summary: dict) -> dict[str, dict]:
    readers: dict[str, dict] = {}
    for kind, key in (
        ("direct", "direct_departments"),
        ("inherited", "inherited_departments"),
    ):
        for item in summary.get(key, []):
            readers.setdefault(
                item["id"],
                {
                    "id": item["id"],
                    "name": item["name"],
                    "path_label": item.get("path_label") or item["name"],
                    "visibility": kind,
                },
            )
    return readers


_AUDIENCE_SUMMARY_LABELS = {
    "OWNER_ONLY": "本部门直接共享",
    "OWNER_TREE": "本部门及下级",
    "SELECTED": "指定部门",
    "ORG": "全组织",
}


def _can_view_reader_directory(
    db: OrmSession, person: Person, assignment: Assignment | None = None
) -> bool:
    if assignment is not None:
        return access.assignment_has_permission(
            db, assignment, "directory.read"
        ) or access.assignment_has_permission(db, assignment, "departments.read")
    permissions = set(access.permission_keys_for(db, person))
    return bool(permissions & {"directory.read", "departments.read"})


def _redacted_audience(mode: str, summary: dict) -> dict:
    direct = summary.get("direct_departments") or []
    inherited = summary.get("inherited_departments") or []
    has_inherited = bool(inherited or summary.get("has_inherited_readers"))
    return {
        "mode": mode,
        "summary": {
            "policy_version": summary.get("policy_version"),
            "inheritance_policy": summary.get("inheritance_policy", "strict"),
            "mode": mode,
            "has_inherited_readers": has_inherited,
            "selection_revision": summary.get("selection_revision"),
            "reader_count": len(direct) + len(inherited),
            "direct_label": _AUDIENCE_SUMMARY_LABELS.get(mode, mode),
            "inherited_label": "另有上级继承读者" if has_inherited else "",
            "redacted": True,
        },
    }


def _reader_changes(
    db: OrmSession,
    tool: Tool,
    *,
    to_department_id: str,
    mode: str,
    selected: list[str],
    redacted: bool = False,
) -> dict:
    current = access.audience_summary(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        revision=tool.revision,
    )
    proposed = access.audience_summary(
        db,
        mode,
        to_department_id,
        selected,
        revision=tool.revision + 1,
    )
    before = _reader_map(current)
    after = _reader_map(proposed)

    def rows(keys: set[str], source: dict[str, dict]) -> list[dict]:
        return sorted(
            (source[key] for key in keys),
            key=lambda item: (item["path_label"], item["id"]),
        )

    added_ids = set(after) - set(before)
    removed_ids = set(before) - set(after)
    retained_ids = set(before) & set(after)
    added = rows(added_ids, after)
    removed = rows(removed_ids, before)
    retained = rows(retained_ids, after)
    counts = {
        "added": len(added),
        "removed": len(removed),
        "retained": len(retained),
    }
    if redacted:
        return {
            "redacted": True,
            "added": [],
            "removed": [],
            "retained": [],
            "counts": counts,
            "policy_version": proposed["policy_version"],
            "summary": (
                f"新增读者 {counts['added']} 个；失去读者 {counts['removed']} 个；"
                f"保留读者 {counts['retained']} 个。"
                "当前身份未授予部门目录读取权限，具体名单已隐藏。"
            ),
        }

    def names(items: list[dict]) -> str:
        return "、".join(item["name"] for item in items) or "无"

    return {
        "redacted": False,
        "added": added,
        "removed": removed,
        "retained": retained,
        "counts": counts,
        "policy_version": proposed["policy_version"],
        "summary": (
            f"新增读者：{names(added)}；失去读者：{names(removed)}；"
            f"保留读者：{names(retained)}"
        ),
    }


def _transfer_preview_payload(
    db: OrmSession,
    person: Person,
    tool: Tool,
    payload: TransferCreate,
    settings: Settings,
) -> tuple[dict, list[dict]]:
    target = db.get(Department, payload.new_department_id)
    if target is None or target.org_id != person.org_id:
        raise invalid("目标部门不存在。")
    recipient = db.get(Person, payload.new_maintainer_id)
    if recipient is None or recipient.org_id != person.org_id:
        raise invalid("接收维护人不存在。")
    mode, selected, audience_blockers = _transfer_audience(
        db, person.org_id, target.id, payload.audience
    )
    blockers = _transfer_blockers(
        db, tool, target.id, recipient.id, mode, selected, audience_blockers
    )
    current_audience = audience_payload(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        revision=tool.revision,
    )
    if mode is None:
        proposed_audience = None
        reader_changes = None
        approval_scope = None
    else:
        proposed_audience = audience_payload(
            db,
            mode,
            target.id,
            selected,
            revision=tool.revision + 1,
        )
        reader_changes = _reader_changes(
            db,
            tool,
            to_department_id=target.id,
            mode=mode,
            selected=selected,
        )
        scope_kind, scope_id, scope_label = access.approval_scope_for_audience(
            db, tool.org_id, target.id, mode, selected
        )
        approval_scope = {
            "kind": scope_kind,
            "id": scope_id,
            "label": scope_label,
        }
    return {
        "from_department": brief_department(db.get(Department, tool.owner_dept_id)),
        "to_department": brief_department(target),
        "from_maintainer": brief_person(db.get(Person, tool.maintainer_id)),
        "to_maintainer": brief_person(recipient),
        "current_audience": current_audience,
        "proposed_audience": proposed_audience,
        "reader_changes": reader_changes,
        "approval_scope": approval_scope,
        "blockers": blockers,
        "policy_version": (
            proposed_audience["summary"]["policy_version"]
            if proposed_audience is not None
            else current_audience["summary"]["policy_version"]
        ),
        "can_submit": not blockers,
    }, blockers


@router.post("/tools/{tool_id}/transfer-preview")
def transfer_preview(
    tool_id: str,
    payload: TransferCreate,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = db.get(Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    assignment = access.require_permission(
        db,
        person,
        "tools.transfer",
        assignment_id=_require_header(request),
        department_id=tool.owner_dept_id,
    )
    target = db.get(Department, payload.new_department_id)
    if target is not None and target.org_id == person.org_id and not access.assignment_covers_department(
        db, assignment, target.id
    ):
        raise forbidden("目标部门超出当前任职范围。", "OUT_OF_SCOPE")
    preview_payload, blockers = _transfer_preview_payload(
        db, person, tool, payload, settings
    )
    normalized_mode, normalized_selected, _audience_errors = _transfer_audience(
        db, person.org_id, payload.new_department_id, payload.audience
    )
    preview_basis = transfer_rules.basis(
        db,
        tool,
        payload.new_department_id,
        payload.new_maintainer_id,
        normalized_mode or tool.audience_mode,
        normalized_selected,
    )
    row = preview.create(
        db,
        settings,
        kind="transfer",
        actor=person,
        object_type="tool",
        object_id=tool.id,
        revision=tool.revision,
        payload={
            "new_department_id": payload.new_department_id,
            "new_maintainer_id": payload.new_maintainer_id,
            "audience_mode": normalized_mode,
            "audience_department_ids": normalized_selected,
            "from_dept_id": tool.owner_dept_id,
            "from_maintainer_id": tool.maintainer_id,
            "policy_version": preview_payload["policy_version"],
            "reason": payload.reason,
            "approval_scope": preview_basis["approval_scope"],
            "tool_revision_at_start": preview_basis["tool_revision_at_start"],
            "from_membership_id": preview_basis["from_membership_id"],
            "to_membership_id": preview_basis["to_membership_id"],
        },
    )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="transfer.previewed",
        object_type="tool",
        object_id=tool.id,
        after={
            "preview_id": row.id,
            "to_dept_id": payload.new_department_id,
            "to_maintainer_id": payload.new_maintainer_id,
            "blocker_codes": [item["code"] for item in blockers],
        },
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "preview_id": row.id,
        "tool_id": tool.id,
        "revision": tool.revision,
        "expires_at": iso(row.expires_at, settings.time_zone),
        **preview_payload,
    }


@router.post("/tools/{tool_id}/transfers", status_code=201)
def create_transfer(
    tool_id: str,
    payload: TransferCreate,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = lock_row(db, Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    assignment = access.require_permission(
        db,
        person,
        "tools.transfer",
        assignment_id=_require_header(request),
        department_id=tool.owner_dept_id,
    )
    target = db.get(Department, payload.new_department_id)
    if target is None or target.org_id != person.org_id:
        raise invalid("目标部门不存在。")
    if not access.assignment_covers_department(db, assignment, target.id):
        raise forbidden("目标部门超出当前任职范围。", "OUT_OF_SCOPE")
    preview_id = getattr(payload, "preview_id", None)
    if not preview_id:
        raise invalid(
            "请先调用移交预览并携带 preview_id。",
            [{"path": "preview_id", "message": "缺少预览凭据"}],
        )
    recipient = db.get(Person, payload.new_maintainer_id)
    if recipient is None or recipient.org_id != person.org_id:
        raise invalid("接收维护人不存在。")
    mode, selected, audience_blockers = _transfer_audience(
        db, person.org_id, target.id, payload.audience
    )
    blockers = _transfer_blockers(
        db, tool, target.id, recipient.id, mode, selected, audience_blockers
    )
    if blockers:
        raise conflict(
            "TRANSFER_BLOCKED",
            "当前存在阻断项，请按移交预览处理后再发起。",
            details={"blockers": blockers},
        )
    preview_row = preview.consume(
        db,
        preview_id=preview_id,
        kind="transfer",
        actor=person,
        object_id=tool.id,
        revision=tool.revision,
    )
    expected = {
        "new_department_id": target.id,
        "new_maintainer_id": recipient.id,
        "audience_mode": mode,
        "audience_department_ids": selected,
        "from_dept_id": tool.owner_dept_id,
        "from_maintainer_id": tool.maintainer_id,
        **transfer_rules.basis(
            db,
            tool,
            target.id,
            recipient.id,
            mode or tool.audience_mode,
            selected,
        ),
    }
    for key, value in expected.items():
        if preview_row.payload.get(key) != value:
            raise conflict(
                "PREVIEW_STALE",
                "移交内容、归属、资格或共享政策已变化，请重新预览并确认。",
            )
    transfer = Transfer(
        org_id=person.org_id,
        tool_id=tool.id,
        from_dept_id=tool.owner_dept_id,
        to_dept_id=target.id,
        from_maintainer_id=tool.maintainer_id,
        to_maintainer_id=recipient.id,
        audience_mode=mode or tool.audience_mode,
        audience_department_ids=selected,
        reason=payload.reason,
        state="PENDING_CONFIRM",
        created_by_id=person.id,
        tool_revision_at_start=preview_row.payload.get("tool_revision_at_start", tool.revision),
        policy_version=preview_row.payload.get("policy_version") or "D1-strict-v1",
        from_membership_id=preview_row.payload.get("from_membership_id"),
        to_membership_id=preview_row.payload.get("to_membership_id"),
        approval_scope=dict(preview_row.payload.get("approval_scope") or {}),
    )
    db.add(transfer)
    db.flush()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="transfer.created",
        object_type="transfer",
        object_id=transfer.id,
        object_snapshot={"tool_id": tool.id},
        after={
            "to_dept_id": target.id,
            "to_maintainer_id": recipient.id,
            "audience_mode": mode,
        },
        reason=payload.reason or None,
        request_id=request.state.request_id,
    )
    notify(
        db,
        person_id=tool.maintainer_id,
        org_id=tool.org_id,
        type="transfer.confirm",
        text=f"「{tool.name}」申请移交至{target.name}，请确认",
        target_type="transfer",
        target_id=transfer.id,
    )
    notify(
        db,
        person_id=recipient.id,
        org_id=tool.org_id,
        type="transfer.confirm",
        text=f"「{tool.name}」将移交给你维护，请确认接收",
        target_type="transfer",
        target_id=transfer.id,
    )
    db.commit()
    return {
        "id": transfer.id,
        "tool_id": tool.id,
        "state": transfer.state,
        "from_department": brief_department(db.get(Department, transfer.from_dept_id)),
        "to_department": brief_department(target),
        "to_maintainer": brief_person(recipient),
        "preview_id": preview_id,
        "audience": audience_payload(db, mode or tool.audience_mode, target.id, selected),
        "audience_summary": access.audience_summary(
            db,
            mode or tool.audience_mode,
            target.id,
            selected,
            revision=tool.revision + 1,
        ),
        "reader_changes": _reader_changes(
            db,
            tool,
            to_department_id=target.id,
            mode=mode or tool.audience_mode,
            selected=selected,
        ),
        "etag": etag(transfer.revision),
    }


def _transfer_payload(
    db: OrmSession,
    transfer: Transfer,
    person: Person,
    tz: str,
    *,
    can_view_directory: bool | None = None,
) -> dict:
    tool = db.get(Tool, transfer.tool_id)
    approval = db.scalars(
        select(Approval)
        .where(Approval.transfer_id == transfer.id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
    ).first()
    if can_view_directory is None:
        can_view_directory = _can_view_reader_directory(db, person)
    proposed_full = audience_payload(
        db,
        transfer.audience_mode,
        transfer.to_dept_id,
        list(transfer.audience_department_ids or []),
        revision=(
            tool.revision + 1
            if tool is not None
            else transfer.tool_revision_at_start + 1
        ),
    )
    proposed_audience = (
        proposed_full
        if can_view_directory
        else _redacted_audience(transfer.audience_mode, proposed_full["summary"])
    )
    current_audience = None
    if tool is not None:
        current_full = audience_payload(
            db,
            tool.audience_mode,
            tool.owner_dept_id,
            list(tool.audience_department_ids or []),
            revision=tool.revision,
        )
        current_audience = (
            current_full
            if can_view_directory
            else _redacted_audience(tool.audience_mode, current_full["summary"])
        )
    summary = proposed_audience["summary"]
    changes = None
    if tool is not None:
        changes = _reader_changes(
            db,
            tool,
            to_department_id=transfer.to_dept_id,
            mode=transfer.audience_mode,
            selected=list(transfer.audience_department_ids or []),
            redacted=not can_view_directory,
        )
    actions: list[str] = []
    if transfer.state == "PENDING_CONFIRM":
        if person.id == transfer.from_maintainer_id and transfer.sender_confirmed_at is None:
            actions.append("transfer.confirm_sender")
        if person.id == transfer.to_maintainer_id and transfer.receiver_confirmed_at is None:
            actions.append("transfer.confirm_receiver")
    return {
        "id": transfer.id,
        "tool": (
            {
                "id": tool.id,
                "name": tool.name,
                "kind": tool.kind,
                "status": tool.status,
            }
            if tool is not None
            else None
        ),
        "from_department": brief_department(db.get(Department, transfer.from_dept_id)),
        "to_department": brief_department(db.get(Department, transfer.to_dept_id)),
        "from_maintainer": brief_person(db.get(Person, transfer.from_maintainer_id)),
        "to_maintainer": brief_person(db.get(Person, transfer.to_maintainer_id)),
        "created_by": brief_person(db.get(Person, transfer.created_by_id)),
        "audience": proposed_audience,
        "audience_summary": summary,
        "current_audience": current_audience,
        "proposed_audience": proposed_audience,
        "reader_changes": changes,
        "reason": transfer.reason,
        "state": transfer.state,
        "sender_confirmed": transfer.sender_confirmed_at is not None,
        "receiver_confirmed": transfer.receiver_confirmed_at is not None,
        "sender_confirmed_at": iso(transfer.sender_confirmed_at, tz),
        "receiver_confirmed_at": iso(transfer.receiver_confirmed_at, tz),
        "effective_at": iso(transfer.effective_at, tz),
        "returned_reason": transfer.returned_reason,
        "returned_at": iso(transfer.returned_at, tz),
        "approval_id": approval.id if approval is not None else None,
        "approval_state": approval.state if approval is not None else None,
        "actions": actions,
        "revision": transfer.revision,
        "etag": etag(transfer.revision),
        "created_at": iso(transfer.created_at, tz),
    }


def _transfer_snapshot_row(db: OrmSession, row: Transfer) -> tuple:
    tool = db.get(Tool, row.tool_id)
    approval = db.scalars(
        select(Approval)
        .where(Approval.transfer_id == row.id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
    ).first()
    from_maintainer = db.get(Person, row.from_maintainer_id)
    to_maintainer = db.get(Person, row.to_maintainer_id)
    creator = db.get(Person, row.created_by_id)

    def person_state(person: Person | None) -> tuple | None:
        if person is None:
            return None
        return (
            person.id,
            person.display_name,
            person.avatar_url,
            person.status,
            person.job_title or "",
        )

    return (
        row.id,
        row.revision,
        row.tool_id,
        row.from_dept_id,
        row.to_dept_id,
        row.from_maintainer_id,
        row.to_maintainer_id,
        row.audience_mode,
        tuple(sorted(row.audience_department_ids or [])),
        row.reason or "",
        row.state,
        row.returned_reason or "",
        row.returned_by_id or "",
        row.returned_at.isoformat() if row.returned_at else "",
        row.created_by_id,
        row.sender_confirmed_at.isoformat() if row.sender_confirmed_at else "",
        row.receiver_confirmed_at.isoformat() if row.receiver_confirmed_at else "",
        row.effective_at.isoformat() if row.effective_at else "",
        row.tool_revision_at_start,
        row.policy_version,
        row.from_membership_id or "",
        row.to_membership_id or "",
        row.approval_scope,
        row.created_at.isoformat() if row.created_at else "",
        (
            tool.id,
            tool.revision,
            tool.name,
            tool.kind,
            tool.status,
            tool.creator_id,
            tool.owner_dept_id,
            tool.maintainer_id,
            tool.audience_mode,
            tuple(sorted(tool.audience_department_ids or [])),
            tool.current_version_id or "",
            tool.updated_at.isoformat() if tool.updated_at else "",
        )
        if tool is not None
        else None,
        person_state(from_maintainer),
        person_state(to_maintainer),
        person_state(creator),
        (
            approval.id,
            approval.revision,
            approval.subject_type,
            approval.state,
            approval.scope_kind,
            approval.scope_id,
            approval.submitted_by_id,
            approval.decided_by_id or "",
            approval.reason or "",
            approval.created_at.isoformat() if approval.created_at else "",
        )
        if approval is not None
        else None,
    )


@router.get("/transfers")
def list_transfers(
    request: Request,
    state: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    stmt = select(Transfer).where(Transfer.org_id == person.org_id)
    state_key = state.upper() if state and state.upper() != "ALL" else "ALL"
    if state_key != "ALL":
        stmt = stmt.where(Transfer.state == state_key)
    rows = list(
        db.scalars(
            stmt.order_by(Transfer.created_at.desc(), Transfer.id.desc())
        ).all()
    )
    assignment = None
    assignment_id = request.headers.get("X-Assignment-Id")
    if assignment_id:
        try:
            assignment = access.require_any_permission(
                db,
                person,
                ("tools.transfer", "release.review", "ops.department"),
                assignment_id=assignment_id,
            )
        except ApiError:
            assignment = None
    visible = []
    for row in rows:
        tool = db.get(Tool, row.tool_id)
        involved = person.id in {
            row.from_maintainer_id,
            row.to_maintainer_id,
            row.created_by_id,
        }
        if involved:
            visible.append(row)
            continue
        if assignment is not None and tool is not None:
            if access.assignment_covers_department(
                db, assignment, tool.owner_dept_id
            ) or access.assignment_covers_department(db, assignment, row.to_dept_id):
                visible.append(row)
    assignment_scope = None
    assignment_context = None
    if assignment is not None:
        scope_departments = access.assignment_scope_departments(db, assignment)
        assignment_scope = (
            assignment.scope_kind,
            assignment.scope_id,
            bool(assignment.include_descendants),
            tuple(sorted(scope_departments)),
        )
        assignment_context = (
            assignment.role_id,
            assignment.scope_label or "",
            assignment.valid_from.isoformat() if assignment.valid_from else "",
            assignment.valid_to.isoformat() if assignment.valid_to else "",
            assignment.revoked_at.isoformat() if assignment.revoked_at else "",
        )
    snapshot_rows = tuple(_transfer_snapshot_row(db, row) for row in visible)
    fp = pagination.fingerprint(
        kind="transfers",
        person=person.id,
        org_id=person.org_id,
        requested_assignment=assignment_id,
        assignment=assignment.id if assignment else None,
        assignment_revision=assignment.revision if assignment else None,
        assignment_scope=assignment_scope,
        assignment_context=assignment_context,
        state=state_key,
        time_zone=settings.time_zone,
        audience_inheritance_policy=getattr(
            db.info, "audience_inheritance_policy", "strict"
        ),
        org_tree_fingerprint=transfer_rules.org_tree_fingerprint(db, person.org_id),
        sort="created_at_desc,id_desc",
        snapshot=snapshot_rows,
        ordered=tuple(row.id for row in visible),
    )
    window, next_cursor = pagination.paginate(visible, cursor, fp, limit)
    can_view_directory = _can_view_reader_directory(db, person, assignment)
    return pagination.page_response(
        [
            _transfer_payload(
                db,
                row,
                person,
                settings.time_zone,
                can_view_directory=can_view_directory,
            )
            for row in window
        ],
        next_cursor,
        total=len(visible),
    )


@router.get("/transfers/{transfer_id}")
def get_transfer(
    transfer_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    transfer = db.get(Transfer, transfer_id)
    if transfer is None or transfer.org_id != person.org_id:
        raise not_found("移交申请不存在或不可见。")
    tool = db.get(Tool, transfer.tool_id)
    involved = person.id in {
        transfer.from_maintainer_id,
        transfer.to_maintainer_id,
        transfer.created_by_id,
    }
    assignment = None
    assignment_id = request.headers.get("X-Assignment-Id")
    if assignment_id:
        try:
            assignment = access.require_any_permission(
                db,
                person,
                ("tools.transfer", "release.review", "ops.department"),
                assignment_id=assignment_id,
            )
        except ApiError:
            assignment = None
    if not involved:
        allowed = False
        if assignment is not None and tool is not None and (
            access.assignment_covers_department(db, assignment, tool.owner_dept_id)
            or access.assignment_covers_department(db, assignment, transfer.to_dept_id)
        ):
            allowed = True
        if not allowed:
            raise not_found("移交申请不存在或不可见。")
    return _transfer_payload(
        db,
        transfer,
        person,
        settings.time_zone,
        can_view_directory=_can_view_reader_directory(db, person, assignment),
    )


@router.post("/transfers/{transfer_id}/confirm")
def confirm_transfer(
    transfer_id: str,
    request: Request,
    payload: TransferConfirm | None = None,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    transfer = lock_row(db, Transfer, transfer_id)
    if transfer is None or transfer.org_id != person.org_id:
        raise not_found()
    if transfer.state not in {"PENDING_CONFIRM", "PENDING_APPROVAL"}:
        raise conflict("TRANSFER_NOT_PENDING", "该移交已结束，不能重复确认。")
    if person.id not in {transfer.from_maintainer_id, transfer.to_maintainer_id}:
        raise not_found("移交申请不存在或不可见。")
    assignment = _acting_assignment(db, person, request)
    require_if_match(request, transfer.revision)
    tool = lock_row(db, Tool, transfer.tool_id)
    if tool is None:
        raise not_found()
    stale = transfer_rules.stale_reasons(db, transfer, tool)
    if stale:
        transfer_rules.mark_stale(db, transfer, stale, actor_id=person.id)
        audit.record(
            db,
            actor=person,
            assignment=assignment,
            action="transfer.stale_invalidated",
            object_type="transfer",
            object_id=transfer.id,
            before={"state": "PENDING_CONFIRM"},
            after={
                "state": transfer.state,
                "sender_confirmed": False,
                "receiver_confirmed": False,
            },
            reason="移交依据已变化，原确认失效。",
            request_id=request.state.request_id,
        )
        db.commit()
        raise conflict(
            "TRANSFER_STALE",
            "移交依据已变化，原确认已失效，请重新预览并发起移交。",
            details={"reasons": stale},
        )
    now = now_utc()
    changed = False
    if person.id == transfer.from_maintainer_id:
        if transfer.sender_confirmed_at is None:
            transfer.sender_confirmed_at = now
            changed = True
    elif person.id == transfer.to_maintainer_id:
        if transfer.receiver_confirmed_at is None:
            transfer.receiver_confirmed_at = now
            changed = True
    approval_payload = None
    if transfer.state == "PENDING_CONFIRM" and transfer.sender_confirmed_at and transfer.receiver_confirmed_at:
        scope_kind, scope_id, scope_label = access.approval_scope_for_audience(
            db,
            transfer.org_id,
            transfer.to_dept_id,
            transfer.audience_mode,
            list(transfer.audience_department_ids or []),
        )
        approval = Approval(
            org_id=transfer.org_id,
            subject_type="TRANSFER",
            tool_id=tool.id,
            transfer_id=transfer.id,
            submitted_by_id=person.id,
            scope_kind=scope_kind,
            scope_id=scope_id,
            scope_label=scope_label,
            state="UNASSIGNED",
            revision=1,
        )
        db.add(approval)
        db.flush()
        candidates = access.reviewer_candidates(db, approval)
        approval.state = "OPEN" if candidates else "UNASSIGNED"
        transfer.state = "PENDING_APPROVAL"
        transfer.revision += 1
        for _assignment, reviewer in candidates:
            notify(
                db,
                person_id=reviewer.id,
                org_id=transfer.org_id,
                type="approval.pending",
                text=f"「{tool.name}」的归属移交等待审核",
                target_type="approval",
                target_id=approval.id,
            )
        approval_payload = {"approval_id": approval.id, "state": approval.state}
    else:
        approval_payload = None
    if transfer.state == "PENDING_CONFIRM" and changed:
        transfer.revision += 1
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="transfer.confirmed",
        object_type="transfer",
        object_id=transfer.id,
        after={
            "sender_confirmed": transfer.sender_confirmed_at is not None,
            "receiver_confirmed": transfer.receiver_confirmed_at is not None,
            "state": transfer.state,
        },
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "id": transfer.id,
        "state": transfer.state,
        "sender_confirmed": transfer.sender_confirmed_at is not None,
        "receiver_confirmed": transfer.receiver_confirmed_at is not None,
        "approval": approval_payload,
        "audience_summary": access.audience_summary(
            db,
            transfer.audience_mode,
            transfer.to_dept_id,
            list(transfer.audience_department_ids or []),
            revision=tool.revision + 1,
        ),
        "etag": etag(transfer.revision),
    }
