"""Review queue and approval decisions bound to one effective assignment."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, forbidden, invalid, not_found
from ..models import (
    Approval,
    Artifact,
    Assignment,
    Department,
    Person,
    Role,
    Tool,
    ToolVersion,
    Transfer,
)
from ..schemas import DecisionRequest
from ..serializers import (
    approval_payload,
    audience_payload,
    brief_department,
    brief_person,
    person_primary_department_map,
)
from ..services import access, audit, score
from ..services.artifacts import artifact_ready, check_summary
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, require_if_match
from ..services.validation import semver_key
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _require_header(request: Request) -> str:
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "审批请求必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    return assignment_id


def _selected_assignment(
    db: OrmSession, person: Person, request: Request
) -> Assignment:
    """Resolve and validate the single assignment this request acts under."""
    return access.require_permission(
        db,
        person,
        "release.review",
        assignment_id=_require_header(request),
    )


def _involved(db: OrmSession, approval: Approval) -> set[str]:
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


def _assignment_can_see(
    db: OrmSession, assignment: Assignment, approval: Approval, person: Person
) -> bool:
    if approval.org_id != assignment.org_id:
        return False
    if person.id in _involved(db, approval):
        return False
    if not access.assignment_effective(assignment):
        return False
    return access.assignment_covers_department(db, assignment, approval.scope_id)


def _visible_approval(
    db: OrmSession, approval_id: str, person: Person, assignment: Assignment
) -> Approval:
    approval = db.get(Approval, approval_id)
    if approval is None or approval.org_id != person.org_id:
        raise not_found("审批任务不存在或不可见。")
    if not _assignment_can_see(db, assignment, approval, person):
        raise forbidden(
            "该审批任务不在当前任职的审核范围内，或你属于需回避的人员。",
            "REVIEW_FORBIDDEN",
        )
    return approval


@router.get("")
def list_approvals(
    request: Request,
    state: str = "OPEN",
    scope_id: str | None = None,
    overdue: bool | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = _selected_assignment(db, person, request)
    stmt = select(Approval).where(Approval.org_id == person.org_id)
    if state and state.upper() != "ALL":
        stmt = stmt.where(Approval.state == state.upper())
    if scope_id:
        stmt = stmt.where(Approval.scope_id == scope_id)
    now = now_utc()
    if overdue:
        stmt = stmt.where(Approval.due_at.is_not(None), Approval.due_at < now)
    approvals = list(
        db.scalars(
            stmt.order_by(Approval.created_at.desc(), Approval.id.desc())
        ).all()
    )
    visible = [
        row for row in approvals if _assignment_can_see(db, assignment, row, person)
    ]
    from ..services import pagination

    fp = pagination.fingerprint(
        kind="approvals",
        person=person.id,
        assignment=assignment.id,
        state=state,
        scope_id=scope_id,
        overdue=bool(overdue),
    )
    window, next_cursor = pagination.paginate(visible, cursor, fp, limit)
    items = []
    for row in window:
        payload = approval_payload(db, row, settings.time_zone)
        payload["actions"] = ["approvals.decision"] if row.state == "OPEN" else []
        payload["assignment_id"] = assignment.id
        items.append(payload)
    total = len(visible)
    if state and state.upper() == "OPEN":
        total = sum(1 for row in visible if row.state == "OPEN")
    return {
        "items": items,
        "next_cursor": next_cursor,
        "total": total,
        "assignment_id": assignment.id,
        "scope_label": access.scope_label(db, assignment),
    }


@router.get("/{approval_id}")
def get_approval(
    approval_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = _selected_assignment(db, person, request)
    approval = _visible_approval(db, approval_id, person, assignment)
    tool = db.get(Tool, approval.tool_id)
    version = db.get(ToolVersion, approval.version_id) if approval.version_id else None
    artifact = (
        db.get(Artifact, version.artifact_id)
        if version is not None and version.artifact_id
        else None
    )
    payload = approval_payload(db, approval, settings.time_zone)
    people_depts = person_primary_department_map(
        db, {person.id} | ({tool.creator_id, tool.maintainer_id} if tool else set())
    )
    payload["reviewer"] = brief_person(person, people_depts.get(person.id))
    role = db.get(Role, assignment.role_id)
    payload["review_assignment"] = {
        "id": assignment.id,
        "role_id": assignment.role_id,
        "display_name": role.display_name if role is not None else "",
        "scope_label": access.scope_label(db, assignment),
        "scope_kind": assignment.scope_kind,
        "scope_id": assignment.scope_id,
    }
    payload["assignment_id"] = assignment.id
    if tool is not None:
        payload["tool"] = {
            "id": tool.id,
            "name": version.name if version is not None and version.name is not None else tool.name,
            "kind": version.kind if version is not None and version.kind else tool.kind,
            "owner_department": brief_department(db.get(Department, tool.owner_dept_id)),
            "creator": brief_person(db.get(Person, tool.creator_id), people_depts.get(tool.creator_id)),
            "maintainer": brief_person(db.get(Person, tool.maintainer_id), people_depts.get(tool.maintainer_id)),
        }
        payload["current_version_id"] = tool.current_version_id
        current = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
        payload["current_version"] = (
            {
                "id": current.id,
                "semver": current.semver,
                "name": current.name if current.name is not None else tool.name,
                "summary": current.summary if current.summary is not None else tool.summary,
                "published_at": iso(current.published_at, settings.time_zone),
            }
            if current is not None
            else None
        )
    if version is not None:
        snapshot_name = version.name if version.name is not None else (tool.name if tool else "")
        snapshot_summary = version.summary if version.summary is not None else (tool.summary if tool else "")
        snapshot_instructions = version.instructions if version.instructions is not None else (tool.instructions if tool else "")
        snapshot_kind = version.kind if version.kind else (tool.kind if tool else "UTILITY")
        payload["declaration"] = {
            "name": snapshot_name,
            "kind": snapshot_kind,
            "summary": snapshot_summary,
            "instructions": snapshot_instructions,
            "change_note": version.change_note,
            "semver": version.semver,
            "manifest": dict(version.manifest or {}),
            "source": {
                "type": version.source_type,
                "https_url": version.https_url,
                "artifact": (
                    {
                        "id": artifact.id,
                        "filename": artifact.filename,
                        "size_bytes": artifact.size_bytes,
                        "sha256": artifact.sha256,
                        "check_state": artifact.check_state,
                        "check_level": artifact.check_level,
                        "policy_revision": artifact.policy_revision,
                        "check_reason": artifact.check_reason,
                        "check_summary": check_summary(artifact, settings),
                    }
                    if artifact is not None
                    else None
                ),
            },
            "check_summary": check_summary(artifact, settings),
            "audience": audience_payload(
                db,
                version.audience_mode,
                tool.owner_dept_id if tool else "",
                list(version.audience_department_ids or []),
                revision=version.audience_revision or 1,
            ),
            "submitted_at": iso(version.submitted_at, settings.time_zone),
        }
        # Declaration changes against the currently listed version, if any.
        current = db.get(ToolVersion, tool.current_version_id) if tool and tool.current_version_id else None
        if current is not None and current.id != version.id:
            changes = []
            for field, label in (
                ("name", "名称"),
                ("summary", "用途"),
                ("instructions", "使用说明"),
            ):
                before = getattr(current, field)
                if before is None:
                    before = getattr(tool, field) if tool else ""
                after = getattr(version, field)
                if after is None:
                    after = getattr(tool, field) if tool else ""
                if before != after:
                    changes.append({"field": field, "label": label, "before": before, "after": after})
            if current.audience_mode != version.audience_mode or list(current.audience_department_ids or []) != list(version.audience_department_ids or []):
                changes.append(
                    {
                        "field": "audience",
                        "label": "共享范围",
                        "before": {"mode": current.audience_mode, "departments": list(current.audience_department_ids or [])},
                        "after": {"mode": version.audience_mode, "departments": list(version.audience_department_ids or [])},
                    }
                )
            payload["changes"] = changes
    if approval.subject_type == "TRANSFER" and approval.transfer_id:
        transfer = db.get(Transfer, approval.transfer_id)
        if transfer is not None:
            payload["transfer"] = {
                "id": transfer.id,
                "from_department": brief_department(db.get(Department, transfer.from_dept_id)),
                "to_department": brief_department(db.get(Department, transfer.to_dept_id)),
                "from_department_id": transfer.from_dept_id,
                "to_department_id": transfer.to_dept_id,
                "from_maintainer": brief_person(db.get(Person, transfer.from_maintainer_id)),
                "to_maintainer": brief_person(db.get(Person, transfer.to_maintainer_id)),
                "audience": audience_payload(
                    db,
                    transfer.audience_mode,
                    transfer.to_dept_id,
                    list(transfer.audience_department_ids or []),
                ),
                "reason": transfer.reason,
                "state": transfer.state,
                "returned_reason": transfer.returned_reason,
            }
    payload["actions"] = ["approvals.decision"] if approval.state == "OPEN" else []
    payload["assignment_id"] = assignment.id
    return payload


def _apply_version_approval(
    db: OrmSession,
    approval: Approval,
    reviewer: Person,
    assignment: Assignment,
    settings: Settings,
) -> ToolVersion:
    tool = lock_row(db, Tool, approval.tool_id)
    version = lock_row(db, ToolVersion, approval.version_id or "")
    if tool is None or version is None:
        raise not_found("审批对象不存在。")
    if version.source_type == "FILE":
        artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
        if not artifact_ready(artifact, settings):
            summary = check_summary(artifact, settings)
            if (artifact is not None and (artifact.check_level or "BASIC") == "BASIC"
                    and settings.file_check_level == "CONTENT"):
                message = "当前附件仅通过基础格式检查，尚未完成内容检查，不能批准上架。"
            elif summary.get("state") == "TIMEOUT":
                message = "附件检查超时，请重试检查后再批准。"
            elif artifact is not None and artifact.check_state == "FAILED":
                message = "附件检查未通过，不能批准上架。"
            else:
                message = "附件尚未通过检查，不能批准上架。"
            raise conflict("ARTIFACT_NOT_READY", message)
    if version.semver is None:
        raise conflict("INCOMPLETE_VERSION", "版本号缺失，不能批准。")
    current = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    if (
        current is not None
        and current.id != version.id
        and current.state == "APPROVED"
        and current.semver
        and semver_key(version.semver) <= semver_key(current.semver)
    ):
        raise conflict("VERSION_OUTDATED", "已有更高或相同版本上架，本次审批已过时。")
    now = now_utc()
    version.state = "APPROVED"
    version.published_at = now
    version.updated_at = now
    version.revision += 1

    # The approved version is the sole source of the listed projection.
    snapshot = {
        "kind": version.kind or tool.kind,
        "name": version.name if version.name is not None else tool.name,
        "summary": version.summary if version.summary is not None else tool.summary,
        "instructions": version.instructions if version.instructions is not None else tool.instructions,
        "domain_id": version.domain_id if version.domain_id is not None else tool.domain_id,
        "tags": list(version.tags) if version.tags is not None else list(tool.tags or []),
        "icon_key": version.icon_key or tool.icon_key,
    }
    tool.kind = snapshot["kind"]
    tool.name = snapshot["name"]
    tool.summary = snapshot["summary"]
    tool.instructions = snapshot["instructions"]
    tool.domain_id = snapshot["domain_id"]
    tool.tags = snapshot["tags"]
    tool.icon_key = snapshot["icon_key"]
    tool.current_version_id = version.id
    tool.audience_mode = version.audience_mode
    tool.audience_department_ids = list(version.audience_department_ids or [])
    tool.status = "LISTED"
    tool.suspended_at = None
    tool.archived_at = None
    tool.status_reason = None
    tool.updated_at = now
    tool.revision += 1
    if tool.first_listed_at is None:
        tool.first_listed_at = now
        score.award(
            db,
            tool=tool,
            reason="FIRST_LISTED",
            cause_id=f"first_listed:{tool.id}",
            occurred_at=now,
            person_id=tool.creator_id,
            department_id=tool.owner_dept_id,
        )
    for target in {tool.creator_id, tool.maintainer_id}:
        notify(
            db,
            person_id=target,
            org_id=tool.org_id,
            type="version.approved",
            text=f"「{tool.name}」{version.semver} 已通过审核并上架",
            target_type="tool",
            target_id=tool.id,
        )
    return version


def _apply_transfer_approval(db: OrmSession, approval: Approval) -> Transfer:
    transfer = lock_row(db, Transfer, approval.transfer_id or "")
    tool = lock_row(db, Tool, approval.tool_id)
    if transfer is None or tool is None:
        raise not_found("移交对象不存在。")
    now = now_utc()
    tool.owner_dept_id = transfer.to_dept_id
    tool.maintainer_id = transfer.to_maintainer_id
    tool.audience_mode = transfer.audience_mode
    tool.audience_department_ids = list(transfer.audience_department_ids or [])
    tool.updated_at = now
    tool.revision += 1
    score.record_ownership(
        db,
        tool,
        owner_dept_id=transfer.to_dept_id,
        maintainer_id=transfer.to_maintainer_id,
        effective_at=now,
    )
    transfer.state = "EFFECTIVE"
    transfer.effective_at = now
    transfer.revision += 1
    for target in {
        transfer.from_maintainer_id,
        transfer.to_maintainer_id,
        tool.creator_id,
    }:
        notify(
            db,
            person_id=target,
            org_id=tool.org_id,
            type="transfer.effective",
            text=f"「{tool.name}」的归属移交已生效",
            target_type="tool",
            target_id=tool.id,
        )
    return transfer


@router.post("/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    payload: DecisionRequest,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = _selected_assignment(db, person, request)
    approval = lock_row(db, Approval, approval_id)
    if approval is None or approval.org_id != person.org_id:
        raise not_found("审批任务不存在或不可见。")
    if not _assignment_can_see(db, assignment, approval, person):
        raise forbidden(
            "该审批任务不在当前任职的审核范围内，或你属于需回避的人员。",
            "REVIEW_FORBIDDEN",
        )
    require_if_match(request, approval.revision)
    if approval.state == "UNASSIGNED":
        raise conflict("APPROVAL_UNASSIGNED", "该任务尚未分派审核人，不能处理。")
    if approval.state != "OPEN":
        raise conflict("APPROVAL_ALREADY_DECIDED", "该审批任务已有终态，请勿重复操作。")
    now = now_utc()
    reason = (payload.reason or "").strip()
    if payload.decision == "return":
        if not reason:
            raise invalid(
                "退回时必须填写原因。",
                [{"path": "reason", "message": "请填写退回原因"}],
            )
    version_state = None
    transfer_state = None
    if payload.decision == "approve":
        if approval.subject_type == "TRANSFER":
            transfer = _apply_transfer_approval(db, approval)
            transfer_state = transfer.state
        else:
            version = _apply_version_approval(db, approval, person, assignment, settings)
            version_state = version.state
        approval.state = "APPROVED"
    else:
        if approval.subject_type == "TRANSFER" and approval.transfer_id:
            transfer = lock_row(db, Transfer, approval.transfer_id)
            tool = db.get(Tool, approval.tool_id)
            if transfer is not None:
                transfer.state = "RETURNED"
                transfer.returned_reason = reason
                transfer.returned_by_id = person.id
                transfer.returned_at = now
                transfer.revision += 1
                transfer_state = transfer.state
                for target in {
                    transfer.from_maintainer_id,
                    transfer.to_maintainer_id,
                    transfer.created_by_id,
                }:
                    notify(
                        db,
                        person_id=target,
                        org_id=approval.org_id,
                        type="transfer.returned",
                        text=f"「{tool.name if tool else approval.tool_id}」的归属移交被退回：{reason}",
                        target_type="transfer",
                        target_id=transfer.id,
                    )
        elif approval.subject_type == "VERSION" and approval.version_id:
            version = lock_row(db, ToolVersion, approval.version_id)
            if version is not None:
                version.state = "RETURNED"
                version.returned_reason = reason
                version.updated_at = now
                version.revision += 1
                version_state = version.state
                tool = db.get(Tool, approval.tool_id)
                targets = {approval.submitted_by_id}
                if tool is not None:
                    targets.update({tool.creator_id, tool.maintainer_id})
                version_name = version.name if version.name is not None else (tool.name if tool else approval.tool_id)
                for target in targets:
                    notify(
                        db,
                        person_id=target,
                        org_id=approval.org_id,
                        type="version.returned",
                        text=f"「{version_name}」{version.semver} 被退回：{reason}",
                        target_type="version",
                        target_id=version.id,
                    )
        approval.state = "RETURNED"
    approval.decided_by_id = person.id
    approval.reason = reason or None
    approval.decided_at = now
    approval.revision += 1
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action=f"approval.{payload.decision}",
        object_type="approval",
        object_id=approval.id,
        object_snapshot={
            "tool_id": approval.tool_id,
            "version_id": approval.version_id,
            "transfer_id": approval.transfer_id,
        },
        after={
            "decision": payload.decision,
            "reason": reason or None,
            "version_state": version_state,
            "transfer_state": transfer_state,
            "subject_type": approval.subject_type,
        },
        reason=reason or None,
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(approval.revision)
    return {
        "id": approval.id,
        "state": approval.state,
        "subject_type": approval.subject_type,
        "tool_id": approval.tool_id,
        "version_id": approval.version_id,
        "transfer_id": approval.transfer_id,
        "version_state": version_state,
        "transfer_state": transfer_state,
        "reason": approval.reason,
        "decided_at": iso(approval.decided_at, settings.time_zone),
        "assignment_id": assignment.id,
        "revision": approval.revision,
    }
