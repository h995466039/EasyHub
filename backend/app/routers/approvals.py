"""Review queue and approval decisions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, invalid, not_found
from ..models import Approval, Artifact, Person, Tool, ToolVersion, Transfer
from ..schemas import DecisionRequest
from ..serializers import approval_payload, audience_payload, brief_person
from ..services import access, audit, score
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


def _visible_approval(db: OrmSession, approval_id: str, person: Person) -> tuple[Approval, access.Assignment]:
    approval = db.get(Approval, approval_id)
    if approval is None or approval.org_id != person.org_id:
        raise not_found("审批任务不存在或不可见。")
    assignment = access.can_review(db, person, approval)
    return approval, assignment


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
    access.require_permission(
        db, person, "release.review", assignment_id=_require_header(request)
    )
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
    visible = []
    for row in approvals:
        candidates = access.reviewer_candidates(db, row)
        if any(candidate.id == person.id for _assignment, candidate in candidates):
            visible.append(row)
    from ..services import pagination

    fp = pagination.fingerprint(
        kind="approvals",
        person=person.id,
        state=state,
        scope_id=scope_id,
        overdue=bool(overdue),
    )
    window, next_cursor = pagination.paginate(visible, cursor, fp, limit)
    return pagination.page_response(
        [approval_payload(db, row, settings.time_zone) for row in window],
        next_cursor,
        total=len(visible),
    )


@router.get("/{approval_id}")
def get_approval(
    approval_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    approval, assignment = _visible_approval(db, approval_id, person)
    tool = db.get(Tool, approval.tool_id)
    version = db.get(ToolVersion, approval.version_id) if approval.version_id else None
    artifact = (
        db.get(Artifact, version.artifact_id)
        if version is not None and version.artifact_id
        else None
    )
    payload = approval_payload(db, approval, settings.time_zone)
    payload["reviewer"] = brief_person(person)
    payload["review_assignment"] = {
        "id": assignment.id,
        "scope_label": access.scope_label(db, assignment),
    }
    if tool is not None:
        from ..models import Department
        from ..serializers import brief_department

        payload["tool"] = {
            "id": tool.id,
            "name": tool.name,
            "kind": tool.kind,
            "owner_department": brief_department(db.get(Department, tool.owner_dept_id)),
            "creator": brief_person(db.get(Person, tool.creator_id)),
            "maintainer": brief_person(db.get(Person, tool.maintainer_id)),
        }
        payload["current_version_id"] = tool.current_version_id
    if version is not None:
        payload["declaration"] = {
            "name": tool.name if tool else "",
            "summary": tool.summary if tool else "",
            "instructions": tool.instructions if tool else "",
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
                        "check_reason": artifact.check_reason,
                    }
                    if artifact is not None
                    else None
                ),
            },
            "audience": audience_payload(
                db,
                version.audience_mode,
                tool.owner_dept_id if tool else "",
                list(version.audience_department_ids or []),
            ),
            "submitted_at": iso(version.submitted_at, settings.time_zone),
        }
    if approval.subject_type == "TRANSFER" and approval.transfer_id:
        transfer = db.get(Transfer, approval.transfer_id)
        if transfer is not None:
            payload["transfer"] = {
                "id": transfer.id,
                "from_department_id": transfer.from_dept_id,
                "to_department_id": transfer.to_dept_id,
                "to_maintainer": brief_person(db.get(Person, transfer.to_maintainer_id)),
                "audience": audience_payload(
                    db,
                    transfer.audience_mode,
                    transfer.to_dept_id,
                    list(transfer.audience_department_ids or []),
                ),
                "reason": transfer.reason,
            }
    payload["actions"] = ["approvals.decision"] if approval.state == "OPEN" else []
    return payload


def _apply_version_approval(db: OrmSession, approval: Approval, reviewer: Person) -> ToolVersion:
    tool = lock_row(db, Tool, approval.tool_id)
    version = lock_row(db, ToolVersion, approval.version_id or "")
    if tool is None or version is None:
        raise not_found("审批对象不存在。")
    if version.source_type == "FILE":
        artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
        if artifact is None or artifact.check_state != "PASSED":
            raise conflict("ARTIFACT_NOT_READY", "附件尚未通过检查，不能批准上架。")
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
    tool.current_version_id = version.id
    tool.audience_mode = version.audience_mode
    tool.audience_department_ids = list(version.audience_department_ids or [])
    tool.status = "LISTED"
    tool.suspended_at = None
    tool.archived_at = None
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
    notify(
        db,
        person_id=tool.creator_id,
        org_id=tool.org_id,
        type="version.approved",
        text=f"「{tool.name}」{version.semver} 已通过审核并上架",
        target_type="tool",
        target_id=tool.id,
    )
    return version


def _apply_transfer_approval(db: OrmSession, approval: Approval) -> None:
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
    notify(
        db,
        person_id=tool.creator_id,
        org_id=tool.org_id,
        type="transfer.effective",
        text=f"「{tool.name}」的归属移交已生效",
        target_type="tool",
        target_id=tool.id,
    )
    notify(
        db,
        person_id=transfer.to_maintainer_id,
        org_id=tool.org_id,
        type="transfer.effective",
        text=f"你已成为「{tool.name}」的维护人",
        target_type="tool",
        target_id=tool.id,
    )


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
    approval = lock_row(db, Approval, approval_id)
    if approval is None or approval.org_id != person.org_id:
        raise not_found("审批任务不存在或不可见。")
    assignment = access.can_review(db, person, approval)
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
    if payload.decision == "approve":
        if approval.subject_type == "TRANSFER":
            _apply_transfer_approval(db, approval)
        else:
            version = _apply_version_approval(db, approval, person)
            version_state = version.state
        approval.state = "APPROVED"
    else:
        if approval.subject_type == "VERSION" and approval.version_id:
            version = db.get(ToolVersion, approval.version_id)
            if version is not None:
                version.state = "RETURNED"
                version.returned_reason = reason
                version.updated_at = now
                version.revision += 1
                version_state = version.state
                tool = db.get(Tool, approval.tool_id)
                notify(
                    db,
                    person_id=approval.submitted_by_id,
                    org_id=approval.org_id,
                    type="version.returned",
                    text=f"「{tool.name if tool else ''}」被退回：{reason}",
                    target_type="tool",
                    target_id=approval.tool_id,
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
        object_snapshot={"tool_id": approval.tool_id, "version_id": approval.version_id},
        after={
            "decision": payload.decision,
            "reason": reason or None,
            "version_state": version_state,
        },
        reason=reason or None,
        request_id=request.state.request_id,
    )
    db.commit()
    response.headers["ETag"] = etag(approval.revision)
    return {
        "id": approval.id,
        "state": approval.state,
        "tool_id": approval.tool_id,
        "version_id": approval.version_id,
        "version_state": version_state,
        "reason": approval.reason,
        "revision": approval.revision,
    }
