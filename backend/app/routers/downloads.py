"""Short-lived download grants and binary delivery."""

from __future__ import annotations

import logging
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as OrmSession
from starlette.concurrency import run_in_threadpool

from ..config import Settings
from ..deps import get_current_person, get_db, get_optional_person, get_settings
from ..errors import ApiError, conflict, forbidden, not_found, unauthenticated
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
from ..schemas import ApplicationDownload, VersionRef
from ..security import application_from_key, application_key_from_headers
from ..services import access, delegation, metrics_scope, score
from ..services.artifacts import artifact_ready, check_summary
from ..timeutil import iso, now_utc

router = APIRouter(tags=["downloads"])
logger = logging.getLogger(__name__)
STREAM_CHUNK_BYTES = 64 * 1024


def _finalize_download(app, context: dict) -> None:
    """Persist completion only after the response body has been fully consumed.

    The route's request-scoped session may be closed before a streaming
    response finishes on older FastAPI versions, so completion opens its own
    short-lived session after the final chunk was handed to the server.
    """
    factory = getattr(app.state, "session_factory", None)
    if factory is None:
        return
    for _attempt in range(3):
        db = factory()
        try:
            download = db.get(Download, context["download_id"])
            if download is None or download.status != "PENDING":
                return
            now = now_utc()
            existing = db.scalars(
                select(UsageFact).where(
                    UsageFact.org_id == context["org_id"],
                    UsageFact.type == "DOWNLOAD_COMPLETED",
                    UsageFact.source_ref == download.id,
                )
            ).first()
            if existing is None:
                db.add(
                    UsageFact(
                        org_id=context["org_id"],
                        execution_id=download.id,
                        type="DOWNLOAD_COMPLETED",
                        tool_id=context["tool_id"],
                        version_id=context["version_id"],
                        person_id=context["effective_person_id"],
                        app_id=context["app_id"],
                        channel=context["channel"],
                        occurred_at=now,
                        provider_dept_id=context["provider_dept_id"],
                        consumer_dept_id=context["consumer_dept_id"],
                        provider_path_ids=metrics_scope.department_path(
                            db, context["provider_dept_id"]
                        ),
                        consumer_path_ids=metrics_scope.department_path(
                            db, context["consumer_dept_id"]
                        ),
                        source_ref=download.id,
                    )
                )
            download.status = "COMPLETED"
            download.completed_at = now
            try:
                db.commit()
                return
            except IntegrityError:
                db.rollback()
        finally:
            db.close()


async def _stream_download(content: bytes, *, app, context: dict):
    for offset in range(0, len(content), STREAM_CHUNK_BYTES):
        yield content[offset : offset + STREAM_CHUNK_BYTES]
    try:
        await run_in_threadpool(_finalize_download, app, context)
    except Exception:  # noqa: BLE001 - bytes are already delivered; retry can reconcile
        logger.exception("failed to finalize completed download %s", context["download_id"])


@router.post("/tools/{tool_id}/downloads", status_code=201)
def create_download(
    tool_id: str,
    payload: VersionRef,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    if application_key_from_headers(request.headers):
        from .applications import _app_key, app_create_download

        app = _app_key(request, db, settings)
        return app_create_download(
            app.id,
            tool_id,
            ApplicationDownload(version_id=payload.version_id),
            request,
            db,
            settings,
        )
    if person is None:
        raise unauthenticated()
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
    now = now_utc()
    app_key = application_key_from_headers(request.headers)
    app = application_from_key(db, app_key) if app_key else None
    if app_key and app is None:
        raise ApiError(401, "APP_UNAUTHENTICATED", "应用密钥无效或应用已停用。")
    if app is not None:
        if app.status == "REVOKED":
            raise forbidden("应用已撤销。", "APP_DISABLED")
        if app.status == "PAUSED":
            raise forbidden("应用已暂停。", "APP_DISABLED")
        if app.status != "ACTIVE":
            raise forbidden("应用尚未获得独立批准。", "APPLICATION_NOT_APPROVED")
        if app.valid_to is not None and app.valid_to <= now:
            raise forbidden("应用授权已过期。", "APP_EXPIRED")
    download = db.get(Download, download_id)
    if download is None:
        raise not_found()
    if app is not None and (
        download.app_id != app.id or download.org_id != app.org_id
    ):
        raise not_found()
    tool = db.get(Tool, download.tool_id)
    version = db.get(ToolVersion, download.version_id)
    artifact = db.get(Artifact, download.artifact_id)
    if tool is None or version is None or artifact is None:
        raise not_found()
    if not artifact_ready(artifact, settings):
        raise conflict("ARTIFACT_NOT_READY", "附件当前未通过策略要求的检查，不能分发。")

    if app is not None:
        if download.status == "REVOKED":
            raise forbidden("该下载引用已因工具下架或归档失效。", "DOWNLOAD_REVOKED")
        if download.status == "EXPIRED" or now >= download.expires_at:
            download.status = "EXPIRED"
            db.commit()
            raise ApiError(410, "DOWNLOAD_EXPIRED", "下载引用已过期，请重新申请。")
        grants = db.scalars(
            select(ApplicationGrant).where(
                ApplicationGrant.org_id == app.org_id,
                ApplicationGrant.app_id == app.id,
                ApplicationGrant.status == "ACTIVE",
            )
        ).all()
        if "tools.download" not in (app.scopes or []):
            raise forbidden(
                "应用没有有效的文件下载授权。",
                "APP_DOWNLOAD_FORBIDDEN",
            )
        active_grants = [
            grant
            for grant in grants
            if (grant.valid_to is None or grant.valid_to > now)
            and "tools.download" in (grant.scopes or [])
        ]
        app_department = db.get(Department, app.department_id)
        owner = db.get(Person, app.owner_id)
        if owner is None or app_department is None:
            raise forbidden("应用负责人或所属部门已失效。", "APP_DOWNLOAD_FORBIDDEN")
        needs_delegation = (
            download.delegation_id is not None
            or download.person_id != app.owner_id
            or delegation.has_credentials(request.headers)
        )
        if needs_delegation:
            if not active_grants and download.delegation_id is None:
                raise forbidden(
                    "应用没有该范围的下载授权。",
                    "APP_DOWNLOAD_FORBIDDEN",
                )
            resolved = delegation.resolve(
                db,
                headers=request.headers,
                app=app,
                grants=active_grants,
                settings=settings,
                required_scope="tools.download",
            )
            if resolved is None:
                raise forbidden(
                    "委托下载必须携带有效的委托凭证。",
                    "DELEGATION_TOKEN_REQUIRED",
                )
            if resolved.person.id != download.person_id:
                raise forbidden(
                    "委托使用者与下载引用不一致。",
                    "DELEGATE_MISMATCH",
                )
            if (
                download.delegation_id is not None
                and resolved.delegation_id != download.delegation_id
            ):
                raise forbidden(
                    "委托凭证与下载引用不一致。",
                    "DELEGATION_INVALID",
                )
            if download.delegation_id is None and resolved.delegation_id is not None:
                raise forbidden(
                    "该下载引用未绑定委托凭证，请重新申请。",
                    "DELEGATION_INVALID",
                )
            consumer_department_id = resolved.department.id
            acting_person = resolved.person
            effective_grants = resolved.grants
        else:
            effective_grants = [
                grant
                for grant in active_grants
                if app_department.id in access.audience_departments(
                    db,
                    grant.audience_mode,
                    app.department_id,
                    list(grant.audience_department_ids or []),
                )
            ]
            if not effective_grants:
                raise forbidden(
                    "应用没有该范围的下载授权。",
                    "APP_DOWNLOAD_FORBIDDEN",
                )
            consumer_department_id = app.department_id
            acting_person = owner
        if not any(
            consumer_department_id
            in access.audience_departments(
                db,
                grant.audience_mode,
                app.department_id,
                list(grant.audience_department_ids or []),
            )
            for grant in effective_grants
        ):
            raise forbidden(
                "使用者不在下载授权受众范围内。",
                "APP_DOWNLOAD_FORBIDDEN",
            )
        if (
            tool.status != "LISTED"
            or version.state != "APPROVED"
            or not access.department_visible_under(
                db,
                tool.audience_mode,
                tool.owner_dept_id,
                list(tool.audience_department_ids or []),
                consumer_department_id,
            )
            or not access.version_visible(
                db,
                tool,
                version,
                acting_person,
                db.get(Department, consumer_department_id),
            )
        ):
            raise forbidden("应用授权范围已变更，不能再获取该文件。", "DOWNLOAD_FORBIDDEN")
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
    content = path.read_bytes()
    digest = sha256(content).hexdigest()
    if len(content) != artifact.size_bytes or digest != artifact.sha256:
        raise ApiError(
            500,
            "ARTIFACT_INTEGRITY_ERROR",
            "附件长度或摘要校验失败，已阻止分发。",
        )

    completion_context = {
        "download_id": download.id,
        "org_id": tool.org_id,
        "tool_id": tool.id,
        "version_id": version.id,
        "effective_person_id": (
            None
            if app is not None and not needs_delegation
            else download.person_id
        ),
        "app_id": app.id if app is not None else None,
        "channel": "APP" if app is not None else "WEB",
        "provider_dept_id": score.owner_at(db, tool, now),
        "consumer_dept_id": consumer_department_id,
    }

    return StreamingResponse(
        _stream_download(content, app=request.app, context=completion_context),
        media_type="application/octet-stream",
        headers={
            "Cache-Control": "no-store",
            "Content-Length": str(len(content)),
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(artifact.filename, safe='')}"
            ),
            "X-Content-Sha256": artifact.sha256,
            "X-Content-Size": str(artifact.size_bytes),
            "X-Download-Id": download.id,
        },
    )
