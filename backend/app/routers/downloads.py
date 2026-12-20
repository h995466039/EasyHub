"""Short-lived download grants and binary delivery."""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_optional_person, get_settings
from ..errors import ApiError, conflict, forbidden, not_found
from ..models import (
    ApplicationGrant,
    Artifact,
    Assignment,
    Department,
    Download,
    Person,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..schemas import VersionRef
from ..security import application_from_key
from ..services import access, score
from ..services.artifacts import artifact_ready, check_summary
from ..timeutil import iso, now_utc

router = APIRouter(tags=["downloads"])


@router.post("/tools/{tool_id}/downloads", status_code=201)
def create_download(
    tool_id: str,
    payload: VersionRef,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = db.get(Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    department = access.primary_department(db, person)
    if not access.tool_visible(db, tool, person, department):
        raise not_found()
    if tool.status != "LISTED":
        raise conflict("TOOL_NOT_LISTED", "该工具当前不可分发。")
    version = db.get(ToolVersion, payload.version_id)
    if version is None or version.tool_id != tool.id:
        raise not_found("版本不存在或不可见。")
    if not access.version_visible(db, tool, version, person, department):
        raise not_found("该版本不在你的访问范围内。")
    if version.state != "APPROVED":
        raise conflict("VERSION_NOT_APPROVED", "该版本尚未批准分发。")
    if version.source_type != "FILE":
        raise conflict("NOT_A_FILE", "外链资源不提供文件分发，请使用外链入口。")
    artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
    if not artifact_ready(artifact, settings):
        raise conflict("ARTIFACT_NOT_READY", "附件尚未通过当前策略要求的检查，不能分发。")

    assignment_id = request.headers.get("X-Assignment-Id")
    if assignment_id:
        assignment = db.get(Assignment, assignment_id)
        if (
            assignment is None
            or assignment.person_id != person.id
            or assignment.org_id != person.org_id
            or not access.assignment_has_permission(db, assignment, "tools.download")
        ):
            raise forbidden("当前任职无权下载该资源。", "ASSIGNMENT_INVALID")
    else:
        candidates = access.permission_assignments(db, person, "tools.download")
        if not candidates:
            raise forbidden("当前身份没有下载权限。", "DOWNLOAD_FORBIDDEN")
        assignment = candidates[0]

    now = now_utc()
    download = Download(
        org_id=tool.org_id,
        tool_id=tool.id,
        version_id=version.id,
        artifact_id=artifact.id,
        person_id=person.id,
        assignment_id=assignment.id,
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
    }


@router.get("/downloads/{download_id}/content")
def download_content(
    download_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    download = db.get(Download, download_id)
    if download is None:
        raise not_found()
    now = now_utc()
    tool = db.get(Tool, download.tool_id)
    version = db.get(ToolVersion, download.version_id)
    artifact = db.get(Artifact, download.artifact_id)
    if tool is None or version is None or artifact is None:
        raise not_found()
    if not artifact_ready(artifact, settings):
        raise conflict("ARTIFACT_NOT_READY", "附件当前未通过策略要求的检查，不能分发。")

    app = None
    app_key = request.headers.get("X-App-Key")
    if app_key:
        app = application_from_key(db, app_key)
        if (
            app is None
            or app.status != "ACTIVE"
            or download.app_id != app.id
            or download.org_id != app.org_id
        ):
            raise not_found()
        if app.valid_to is not None and app.valid_to <= now:
            raise forbidden("应用授权已过期。", "APP_EXPIRED")
        if download.status == "REVOKED":
            raise forbidden("该下载引用已因工具下架或归档失效。", "DOWNLOAD_REVOKED")
        grants = db.scalars(
            select(ApplicationGrant).where(
                ApplicationGrant.org_id == app.org_id,
                ApplicationGrant.app_id == app.id,
                ApplicationGrant.status == "ACTIVE",
            )
        ).all()
        allowed = False
        for grant in grants:
            if grant.valid_to is not None and grant.valid_to <= now:
                continue
            if "tools.download" not in (grant.scopes or []):
                continue
            departments = access.audience_departments(
                db,
                grant.audience_mode,
                app.department_id,
                list(grant.audience_department_ids or []),
            )
            if app.department_id in departments:
                allowed = True
                break
        if not allowed:
            raise forbidden("应用没有该范围的下载授权。", "APP_DOWNLOAD_FORBIDDEN")
        app_department = db.get(Department, app.department_id)
        owner = db.get(Person, app.owner_id)
        if (
            tool.status != "LISTED"
            or version.state != "APPROVED"
            or not access.version_visible(db, tool, version, owner, app_department)
        ):
            raise forbidden("应用授权范围已变更，不能再获取该文件。", "DOWNLOAD_FORBIDDEN")
        consumer_department_id = app.department_id
        if download.person_id != app.owner_id:
            delegated = db.get(Person, download.person_id)
            if delegated is None or access.active_membership(
                db, delegated.id, None, app.org_id
            ) is None:
                raise forbidden("委托用户已失效。", "DELEGATE_INACTIVE")
            delegated_membership = access.active_membership(
                db, delegated.id, None, app.org_id
            )
            delegated_department = (
                db.get(Department, delegated_membership.department_id)
                if delegated_membership is not None
                else None
            )
            if delegated_department is None or not access.version_visible(
                db, tool, version, delegated, delegated_department
            ):
                raise forbidden(
                    "委托用户当前访问范围已变更，不能再获取该文件。",
                    "DOWNLOAD_FORBIDDEN",
                )
            consumer_department_id = delegated_department.id
    else:
        if person is None or download.org_id != person.org_id or download.person_id != person.id:
            raise not_found()
        if download.status == "REVOKED":
            raise forbidden("该下载引用已因工具下架或归档失效。", "DOWNLOAD_REVOKED")
        department = access.primary_department(db, person)
        consumer_department_id = department.id if department else None
        if download.assignment_id:
            assignment = db.get(Assignment, download.assignment_id)
            if (
                assignment is None
                or assignment.person_id != person.id
                or not access.assignment_has_permission(db, assignment, "tools.download")
            ):
                raise forbidden(
                    "申请下载时的任职已失效，请重新申请。", "DOWNLOAD_FORBIDDEN"
                )
        if not access.version_visible(db, tool, version, person, department):
            raise forbidden("你的访问范围已变更，不能再获取该文件。", "DOWNLOAD_FORBIDDEN")

    if download.status == "REVOKED":
        raise forbidden("该下载引用已因工具下架或归档失效。", "DOWNLOAD_REVOKED")
    if download.status == "REVOKED":
        raise forbidden("该下载引用已因工具下架或归档失效。", "DOWNLOAD_REVOKED")
    if download.status == "EXPIRED" or now >= download.expires_at:
        download.status = "EXPIRED"
        db.commit()
        raise ApiError(410, "DOWNLOAD_EXPIRED", "下载引用已过期，请重新申请。")
    if tool.status != "LISTED":
        raise forbidden("该工具已停止分发。", "TOOL_NOT_LISTED")

    base = Path(settings.storage_dir).resolve()
    path = (base / artifact.object_ref).resolve()
    if base not in path.parents or not path.is_file():
        raise not_found("附件内容不可用。")
    digest = sha256(path.read_bytes()).hexdigest()
    if digest != artifact.sha256:
        raise ApiError(500, "ARTIFACT_INTEGRITY_ERROR", "附件摘要校验失败，已阻止分发。")

    if download.status != "COMPLETED":
        download.status = "COMPLETED"
        download.completed_at = now
        existing = db.scalars(
            select(UsageFact).where(
                UsageFact.type == "DOWNLOAD_COMPLETED",
                UsageFact.source_ref == download.id,
            )
        ).first()
        if existing is None:
            db.add(
                UsageFact(
                    org_id=tool.org_id,
                    execution_id=download.id,
                    type="DOWNLOAD_COMPLETED",
                    tool_id=tool.id,
                    version_id=version.id,
                    person_id=(
                        None
                        if app is not None and download.person_id == app.owner_id
                        else download.person_id
                    ),
                    app_id=app.id if app is not None else None,
                    channel="APP" if app is not None else "WEB",
                    occurred_at=now,
                    provider_dept_id=score.owner_at(db, tool, now),
                    consumer_dept_id=consumer_department_id,
                    source_ref=download.id,
                )
            )
        db.commit()

    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=artifact.filename,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Sha256": artifact.sha256,
            "X-Content-Size": str(artifact.size_bytes),
            "X-Download-Id": download.id,
        },
    )
