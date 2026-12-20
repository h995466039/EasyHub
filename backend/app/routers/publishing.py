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
from ..services import access, audit, orgtree, pagination, preview, score
from ..services.artifacts import artifact_payload, artifact_ready, check_summary
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, require_if_match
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
    db: OrmSession, tool: Tool, version: ToolVersion, settings: Settings | None = None
) -> list[dict[str, str]]:
    fields: list[dict[str, str]] = []
    snapshot = _version_snapshot(version, tool)

    def missing(path: str, message: str) -> None:
        fields.append({"path": path, "message": message})

    if not str(snapshot["name"]).strip():
        missing("name", "请填写名称")
    if not str(snapshot["summary"]).strip():
        missing("summary", "请填写用途")
    if not str(snapshot["instructions"]).strip():
        missing("instructions", "请填写使用说明")
    if not version.semver:
        missing("semver", "请填写版本号")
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
        item for item in (version.audience_department_ids or []) if item != tool.owner_dept_id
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
    access.require_permission(db, person, "tools.create")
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
        draft_step="basic",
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
    version.draft_step = _progress_step(version)
    audit.record(
        db,
        actor=person,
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
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_EDITABLE", "已提交或已批准的版本不能原地修改。")
    require_if_match(request, version.revision)
    present = set(getattr(payload, "model_fields_set", set()) or set())
    _apply_basic(db, tool, version, payload, settings)
    if "semver" in present:
        raw_semver = (payload.semver or "").strip()
        version.semver = validate_semver(raw_semver) if raw_semver else None
    if payload.change_note is not None:
        version.change_note = payload.change_note
    _apply_audience(db, tool, version, payload.audience, present="audience" in present)
    _apply_source(db, tool, version, payload.source, person, present="source" in present)
    _apply_manifest(version, payload.manifest)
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
    access.require_permission(db, person, "tools.create")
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
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_EDITABLE", "该版本已提交，不能重新预览。")
    fields = _completeness(db, tool, version, settings)
    owner_dept_id, maintainer_id, ownership_changed = _current_owner(db, tool, person)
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
        {"code": "FIELD_MISSING", "message": field["message"], "path": field["path"]}
        for field in fields
    ]
    audience_info = audience_payload(
        db,
        version.audience_mode,
        owner_dept_id,
        list(version.audience_department_ids or []),
        revision=version.audience_revision or 1,
    )
    summary = audience_info["summary"]
    changes = _version_changes(db, tool, version)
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
        "confirm_required": ownership_changed,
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
    if version.state not in {"DRAFT", "RETURNED"}:
        raise conflict("VERSION_NOT_EDITABLE", "该版本已提交，不能重复提交。")
    require_if_match(request, version.revision)
    if not payload.preview_id:
        raise invalid(
            "请先调用提交预览并携带 preview_id。",
            [{"path": "preview_id", "message": "缺少预览凭据"}],
        )
    preview_row = preview.consume(
        db,
        preview_id=payload.preview_id,
        kind="submit",
        actor=person,
        object_id=version.id,
        revision=version.revision,
    )
    fields = _completeness(db, tool, version, settings)
    if fields:
        raise ApiError(
            422,
            "INCOMPLETE_VERSION",
            "版本信息尚未填写完整。",
            fields=fields,
        )
    _validate_semver_for_tool(db, tool, version)
    owner_dept_id, maintainer_id, ownership_changed = _current_owner(db, tool, person)
    if preview_row.payload.get("owner_dept_id") != owner_dept_id:
        raise conflict("OWNERSHIP_CHANGED", "主属已变化，请重新预览并确认归属。")
    if preview_row.payload.get("audience_mode") != version.audience_mode or list(
        preview_row.payload.get("audience_department_ids") or []
    ) != list(version.audience_department_ids or []):
        raise conflict("PREVIEW_STALE", "共享范围已变化，请重新预览后再提交。")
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
    notify(
        db,
        person_id=tool.creator_id,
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
    notify(
        db,
        person_id=tool.creator_id,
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


def _expire_downloads(db: OrmSession, tool_id: str) -> None:
    from ..models import Download

    for row in db.scalars(
        select(Download).where(
            Download.tool_id == tool_id, Download.status == "PENDING"
        )
    ).all():
        row.status = "REVOKED"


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
    if tool.status != "LISTED":
        raise conflict("TOOL_NOT_LISTED", "只有已上架工具可以移交。")
    pending_transfer = db.scalars(
        select(Transfer).where(
            Transfer.tool_id == tool.id,
            Transfer.state.in_(("PENDING_CONFIRM", "PENDING_APPROVAL")),
        )
    ).first()
    if pending_transfer is not None:
        raise conflict(
            "TRANSFER_PENDING",
            "该工具已有进行中的移交申请。",
            details={"transfer_id": pending_transfer.id},
        )
    target = db.get(Department, payload.new_department_id)
    if target is None or target.org_id != person.org_id or target.status != "ACTIVE":
        raise invalid("目标部门不存在或已停用。")
    if not access.assignment_covers_department(db, assignment, target.id):
        raise forbidden("目标部门超出当前任职范围。", "OUT_OF_SCOPE")
    recipient = db.get(Person, payload.new_maintainer_id)
    if recipient is None or recipient.org_id != person.org_id:
        raise invalid("接收维护人不存在。")
    membership = access.active_membership(db, recipient.id, None, person.org_id)
    if membership is None or membership.department_id != target.id:
        raise invalid("接收维护人必须属于目标部门。")
    mode = payload.audience.mode if payload.audience else tool.audience_mode
    selected = (
        list(payload.audience.department_ids)
        if payload.audience
        else list(tool.audience_department_ids or [])
    )
    if mode == "SELECTED" and not [item for item in selected if item != target.id]:
        raise invalid("移交后的共享范围至少包含一个其他有效团队。")
    transfer = Transfer(
        org_id=person.org_id,
        tool_id=tool.id,
        from_dept_id=tool.owner_dept_id,
        to_dept_id=target.id,
        from_maintainer_id=tool.maintainer_id,
        to_maintainer_id=recipient.id,
        audience_mode=mode,
        audience_department_ids=selected,
        reason=payload.reason,
        state="PENDING_CONFIRM",
        created_by_id=person.id,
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
        "audience": audience_payload(db, mode, target.id, selected),
        "etag": etag(transfer.revision),
    }


def _transfer_payload(db: OrmSession, transfer: Transfer, person: Person, tz: str) -> dict:
    tool = db.get(Tool, transfer.tool_id)
    approval = db.scalars(
        select(Approval)
        .where(Approval.transfer_id == transfer.id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
    ).first()
    audience = audience_payload(
        db,
        transfer.audience_mode,
        transfer.to_dept_id,
        list(transfer.audience_department_ids or []),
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
        "audience": audience,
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
    if state and state.upper() != "ALL":
        stmt = stmt.where(Transfer.state == state.upper())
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
        } or (tool is not None and tool.creator_id == person.id)
        if involved:
            visible.append(row)
            continue
        if assignment is not None and tool is not None:
            if access.assignment_covers_department(
                db, assignment, tool.owner_dept_id
            ) or access.assignment_covers_department(db, assignment, row.to_dept_id):
                visible.append(row)
    fp = pagination.fingerprint(
        kind="transfers",
        person=person.id,
        assignment=assignment.id if assignment else None,
        state=state,
    )
    window, next_cursor = pagination.paginate(visible, cursor, fp, limit)
    return pagination.page_response(
        [_transfer_payload(db, row, person, settings.time_zone) for row in window],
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
    } or (tool is not None and tool.creator_id == person.id)
    if not involved:
        assignment_id = request.headers.get("X-Assignment-Id")
        allowed = False
        if assignment_id:
            try:
                assignment = access.require_any_permission(
                    db,
                    person,
                    ("tools.transfer", "release.review", "ops.department"),
                    assignment_id=assignment_id,
                )
                if tool is not None and (
                    access.assignment_covers_department(db, assignment, tool.owner_dept_id)
                    or access.assignment_covers_department(db, assignment, transfer.to_dept_id)
                ):
                    allowed = True
            except ApiError:
                allowed = False
        if not allowed:
            raise not_found("移交申请不存在或不可见。")
    return _transfer_payload(db, transfer, person, settings.time_zone)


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
    else:
        raise not_found("移交申请不存在或不可见。")
    require_if_match(request, transfer.revision)
    tool = lock_row(db, Tool, transfer.tool_id)
    if tool is None:
        raise not_found()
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
        transfer.effective_at = now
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
        "etag": etag(transfer.revision),
    }
