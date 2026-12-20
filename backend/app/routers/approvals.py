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
from ..services import access, audit, pagination, score, transfers as transfer_rules
from ..services.artifacts import artifact_ready, check_summary
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, require_if_match
from ..services.validation import semver_key
from ..services.version_diff import version_changes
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


def _approval_snapshot_row(
    db: OrmSession, row: Approval, now
) -> tuple:
    submitter = db.get(Person, row.submitted_by_id)
    tool = db.get(Tool, row.tool_id)
    version = db.get(ToolVersion, row.version_id) if row.version_id else None
    transfer = db.get(Transfer, row.transfer_id) if row.transfer_id else None
    scope_department = (
        db.get(Department, row.scope_id) if row.scope_kind != "ROOT" else None
    )
    return (
        row.id,
        row.revision,
        row.subject_type,
        row.tool_id,
        row.version_id or "",
        row.transfer_id or "",
        row.submitted_by_id,
        row.scope_kind,
        row.scope_id,
        row.scope_label,
        row.state,
        row.decided_by_id or "",
        row.reason or "",
        row.decided_at.isoformat() if row.decided_at else "",
        row.due_at.isoformat() if row.due_at else "",
        bool(row.due_at and row.due_at < now),
        row.created_at.isoformat() if row.created_at else "",
        (
            submitter.id,
            submitter.display_name,
            submitter.avatar_url,
        )
        if submitter is not None
        else None,
        (
            tool.id,
            tool.revision,
            tool.name,
            tool.kind,
            tool.status,
            tool.creator_id,
            tool.maintainer_id,
            tool.owner_dept_id,
            tool.audience_mode,
            tuple(sorted(tool.audience_department_ids or [])),
            tool.current_version_id or "",
        )
        if tool is not None
        else None,
        (
            version.id,
            version.revision,
            version.tool_id,
            version.semver,
            version.state,
            version.name,
        )
        if version is not None
        else None,
        (
            transfer.id,
            transfer.revision,
            transfer.tool_id,
            transfer.state,
            transfer.from_dept_id,
            transfer.to_dept_id,
            transfer.from_maintainer_id,
            transfer.to_maintainer_id,
            transfer.created_by_id,
        )
        if transfer is not None
        else None,
        (
            scope_department.id,
            scope_department.name,
        )
        if scope_department is not None
        else None,
    )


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


def _can_view_reader_directory(role: Role | None) -> bool:
    if not access.active_role(role):
        return False
    permissions = set(role.permission_keys or []) if role is not None else set()
    return bool(permissions & {"directory.read", "departments.read"})


_AUDIENCE_SUMMARY_LABELS = {
    "OWNER_ONLY": "本部门直接共享",
    "OWNER_TREE": "本部门及下级",
    "SELECTED": "指定部门",
    "ORG": "全组织",
}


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


def _redacted_diff_audience(value) -> dict:
    data = value if isinstance(value, dict) else {}
    mode = str(data.get("mode") or "")
    return {
        "mode": mode,
        "policy_version": data.get("policy_version"),
        "direct_label": _AUDIENCE_SUMMARY_LABELS.get(mode, mode or "共享范围"),
        "inherited_label": "另有上级继承读者" if data.get("inherited_label") else "",
        "reader_count": data.get("reader_count"),
        "redacted": True,
    }


def _redacted_diff_audience_label(value) -> str:
    data = value if isinstance(value, dict) else {}
    mode = str(data.get("mode") or "")
    label = _AUDIENCE_SUMMARY_LABELS.get(mode, mode or "共享范围")
    if data.get("inherited_label"):
        label += "；另有上级继承读者"
    count = data.get("reader_count")
    if isinstance(count, int) and not isinstance(count, bool) and count > 0:
        label += f"（共 {count} 个可见部门）"
    return label


def _redact_version_changes(changes: list[dict]) -> list[dict]:
    redacted: list[dict] = []
    for change in changes:
        if change.get("field") != "audience":
            redacted.append(change)
            continue
        item = dict(change)
        item["before"] = _redacted_diff_audience(change.get("before"))
        item["after"] = _redacted_diff_audience(change.get("after"))
        item["before_label"] = _redacted_diff_audience_label(change.get("before"))
        item["after_label"] = _redacted_diff_audience_label(change.get("after"))
        redacted.append(item)
    return redacted


def _approval_audience(
    db: OrmSession,
    mode: str,
    owner_dept_id: str,
    selected: list[str],
    *,
    revision: int,
    can_view_directory: bool,
) -> dict:
    full = audience_payload(
        db,
        mode,
        owner_dept_id,
        selected,
        revision=revision,
    )
    if can_view_directory:
        return full
    return _redacted_audience(mode, full["summary"])


def _reader_map(summary: dict) -> dict[str, dict]:
    readers: dict[str, dict] = {}
    for visibility, key in (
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
                    "visibility": visibility,
                },
            )
    return readers


def _approval_reader_changes(
    current: dict,
    proposed: dict,
    *,
    redacted: bool,
) -> dict:
    before = _reader_map(current)
    after = _reader_map(proposed)

    def rows(keys: set[str], source: dict[str, dict]) -> list[dict]:
        return sorted(
            (source[key] for key in keys),
            key=lambda item: (item["path_label"], item["id"]),
        )

    added = rows(set(after) - set(before), after)
    removed = rows(set(before) - set(after), before)
    retained = rows(set(before) & set(after), after)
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
            "policy_version": proposed.get("policy_version"),
            "summary": (
                f"新增读者 {counts['added']} 个；失去读者 {counts['removed']} 个；"
                f"保留读者 {counts['retained']} 个。"
                "当前任职未授予部门目录读取权限，具体名单已隐藏。"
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
        "policy_version": proposed.get("policy_version"),
        "summary": (
            f"新增读者：{names(added)}；失去读者：{names(removed)}；"
            f"保留读者：{names(retained)}"
        ),
    }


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
    state_key = state.upper() if state and state.upper() != "ALL" else "ALL"
    if state_key != "ALL":
        stmt = stmt.where(Approval.state == state_key)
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
    scope_departments = access.assignment_scope_departments(db, assignment)
    snapshot_rows = tuple(_approval_snapshot_row(db, row, now) for row in visible)
    fp = pagination.fingerprint(
        kind="approvals",
        person=person.id,
        org_id=person.org_id,
        assignment=assignment.id,
        assignment_revision=assignment.revision,
        assignment_scope=(
            assignment.scope_kind,
            assignment.scope_id,
            bool(assignment.include_descendants),
            tuple(sorted(scope_departments)),
        ),
        assignment_context=(
            assignment.role_id,
            assignment.scope_label or "",
            assignment.valid_from.isoformat() if assignment.valid_from else "",
            assignment.valid_to.isoformat() if assignment.valid_to else "",
            assignment.revoked_at.isoformat() if assignment.revoked_at else "",
        ),
        assignment_scope_label=access.scope_label(db, assignment),
        state=state_key,
        scope_id=scope_id,
        overdue=bool(overdue),
        time_zone=settings.time_zone,
        sort="created_at_desc,id_desc",
        snapshot=snapshot_rows,
        ordered=tuple(row.id for row in visible),
    )
    window, next_cursor = pagination.paginate(visible, cursor, fp, limit)
    items = []
    for row in window:
        payload = approval_payload(db, row, settings.time_zone)
        payload["actions"] = ["approvals.decision"] if row.state == "OPEN" else []
        payload["assignment_id"] = assignment.id
        items.append(payload)
    total = len(visible)
    if state_key == "OPEN":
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
    can_view_directory = _can_view_reader_directory(role)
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
        payload["ownership"] = {
            "creator": brief_person(
                db.get(Person, tool.creator_id),
                people_depts.get(tool.creator_id),
            ),
            "origin_department": brief_department(
                db.get(Department, tool.origin_dept_id)
            ),
            "owner_department": brief_department(
                db.get(Department, tool.owner_dept_id)
            ),
            "maintainer": brief_person(
                db.get(Person, tool.maintainer_id),
                people_depts.get(tool.maintainer_id),
            ),
        }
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
            "audience": _approval_audience(
                db,
                version.audience_mode,
                tool.owner_dept_id if tool else "",
                list(version.audience_department_ids or []),
                revision=version.audience_revision or 1,
                can_view_directory=can_view_directory,
            ),
            "submitted_at": iso(version.submitted_at, settings.time_zone),
        }
        # Declaration changes against the currently listed version, if any.
        current = db.get(ToolVersion, tool.current_version_id) if tool and tool.current_version_id else None
        if current is not None and current.id != version.id:
            changes = version_changes(db, tool, version, settings)
            if not can_view_directory:
                changes = _redact_version_changes(changes)
            payload["changes"] = changes
    if approval.subject_type == "TRANSFER" and approval.transfer_id:
        transfer = db.get(Transfer, approval.transfer_id)
        if transfer is not None:
            current_audience = None
            proposed_audience = None
            reader_changes = None
            if tool is not None:
                current_selected = list(tool.audience_department_ids or [])
                proposed_selected = list(transfer.audience_department_ids or [])
                current_summary = access.audience_summary(
                    db,
                    tool.audience_mode,
                    tool.owner_dept_id,
                    current_selected,
                    revision=tool.revision,
                )
                proposed_summary = access.audience_summary(
                    db,
                    transfer.audience_mode,
                    transfer.to_dept_id,
                    proposed_selected,
                    revision=tool.revision + 1,
                )
                current_audience = _approval_audience(
                    db,
                    tool.audience_mode,
                    tool.owner_dept_id,
                    current_selected,
                    revision=tool.revision,
                    can_view_directory=can_view_directory,
                )
                proposed_audience = _approval_audience(
                    db,
                    transfer.audience_mode,
                    transfer.to_dept_id,
                    proposed_selected,
                    revision=tool.revision + 1,
                    can_view_directory=can_view_directory,
                )
                reader_changes = _approval_reader_changes(
                    current_summary,
                    proposed_summary,
                    redacted=not can_view_directory,
                )
            else:
                proposed_audience = _approval_audience(
                    db,
                    transfer.audience_mode,
                    transfer.to_dept_id,
                    list(transfer.audience_department_ids or []),
                    revision=1,
                    can_view_directory=can_view_directory,
                )
            payload["transfer"] = {
                "id": transfer.id,
                "from_department": brief_department(db.get(Department, transfer.from_dept_id)),
                "to_department": brief_department(db.get(Department, transfer.to_dept_id)),
                "from_department_id": transfer.from_dept_id,
                "to_department_id": transfer.to_dept_id,
                "from_maintainer": brief_person(db.get(Person, transfer.from_maintainer_id)),
                "to_maintainer": brief_person(db.get(Person, transfer.to_maintainer_id)),
                "audience": proposed_audience,
                "audience_summary": proposed_audience["summary"],
                "current_audience": current_audience,
                "proposed_audience": proposed_audience,
                "reader_changes": reader_changes,
                "reason": transfer.reason,
                "state": transfer.state,
                "returned_reason": transfer.returned_reason,
            }
    if approval.subject_type == "RELIST" and tool is not None:
        payload["reinstatement"] = {
            "tool_id": tool.id,
            "from_status": tool.status,
            "current_version_id": version.id if version is not None else None,
            "status_reason": tool.status_reason,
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
    if version.tool_id != tool.id:
        raise conflict("REVIEW_STALE", "版本已不属于当前工具，本次审批不再适用。")
    if version.state != "PENDING":
        raise conflict("VERSION_NOT_PENDING", "该版本已不在待审核状态。")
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
    restricted = tool.status in {"ARCHIVED", "SUSPENDED"}
    if not restricted:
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
            text=(
                f"「{tool.name}」{version.semver} 已通过审核，"
                "工具仍保持停止分发状态，需完成恢复复核"
                if restricted
                else f"「{tool.name}」{version.semver} 已通过审核并上架"
            ),
            target_type="tool",
            target_id=tool.id,
        )
    return version


def _apply_transfer_approval(db: OrmSession, approval: Approval) -> Transfer:
    transfer = lock_row(db, Transfer, approval.transfer_id or "")
    tool = lock_row(db, Tool, approval.tool_id)
    if transfer is None or tool is None:
        raise not_found("移交对象不存在。")
    if transfer.state != "PENDING_APPROVAL":
        raise conflict("TRANSFER_NOT_PENDING", "该移交已不在待审批状态。")
    stale = transfer_rules.stale_reasons(db, transfer, tool)
    if stale:
        raise conflict(
            "TRANSFER_STALE",
            "工具归属、资格、政策或组织树已变化，请重新预览并发起移交。",
            details={"reasons": stale},
        )
    if (
        tool.owner_dept_id != transfer.from_dept_id
        or tool.maintainer_id != transfer.from_maintainer_id
        or tool.status != "LISTED"
    ):
        raise conflict(
            "TRANSFER_STALE",
            "工具归属、维护人或分发状态已变化，请重新预览并发起移交。",
        )
    recipient = db.get(Person, transfer.to_maintainer_id)
    membership = (
        access.active_membership(db, recipient.id, None, tool.org_id)
        if recipient is not None
        else None
    )
    target = db.get(Department, transfer.to_dept_id)
    if (
        recipient is None
        or recipient.status != "ACTIVE"
        or membership is None
        or membership.department_id != transfer.to_dept_id
        or target is None
        or target.status != "ACTIVE"
    ):
        raise conflict(
            "TRANSFER_STALE",
            "接收部门或维护人的资格已变化，请重新预览并发起移交。",
        )
    if db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.state.in_(("DRAFT", "PENDING", "RETURNED")),
        )
    ).first() is not None:
        raise conflict(
            "TRANSFER_STALE",
            "工具出现了未决版本申报，请先处理后再复核移交。",
        )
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


def _apply_relist_approval(
    db: OrmSession, approval: Approval, settings: Settings
) -> Tool:
    tool = lock_row(db, Tool, approval.tool_id)
    if tool is None:
        raise not_found("工具不存在。")
    if tool.status not in {"ARCHIVED", "SUSPENDED"}:
        raise conflict("REVIEW_STALE", "工具的恢复状态已变化，本次复核不再适用。")
    version = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    if version is None or version.state != "APPROVED":
        raise conflict("NO_APPROVED_VERSION", "没有可恢复的已批准版本。")
    if version.source_type == "FILE":
        artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
        if not artifact_ready(artifact, settings):
            raise conflict("ARTIFACT_NOT_READY", "当前附件未通过检查，不能恢复分发。")
    now = now_utc()
    before_status = tool.status
    tool.status = "LISTED"
    tool.archived_at = None
    tool.suspended_at = None
    tool.status_reason = None
    tool.revision += 1
    tool.updated_at = now
    for target in {tool.creator_id, tool.maintainer_id}:
        notify(
            db,
            person_id=target,
            org_id=tool.org_id,
            type="tool.relisted",
            text=f"「{tool.name}」已复核恢复上架",
            target_type="tool",
            target_id=tool.id,
        )
    db.flush()
    return tool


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
    if payload.decision == "approve" and approval.subject_type == "TRANSFER":
        transfer = lock_row(db, Transfer, approval.transfer_id or "")
        tool = lock_row(db, Tool, approval.tool_id)
        if transfer is not None:
            stale = transfer_rules.stale_reasons(db, transfer, tool)
            if stale:
                transfer_rules.mark_stale(
                    db, transfer, stale, actor_id=person.id
                )
                audit.record(
                    db,
                    actor=person,
                    assignment=assignment,
                    action="approval.transfer_stale",
                    object_type="approval",
                    object_id=approval.id,
                    object_snapshot={
                        "tool_id": approval.tool_id,
                        "transfer_id": transfer.id,
                    },
                    after={
                        "decision": "returned_by_system",
                        "transfer_state": transfer.state,
                        "approval_state": approval.state,
                        "reasons": stale,
                    },
                    reason="移交依据已变化，原确认失效。",
                    request_id=request.state.request_id,
                )
                db.commit()
                raise conflict(
                    "TRANSFER_STALE",
                    "移交依据已变化，任务已自动退回，请重新预览并发起移交。",
                    details={"reasons": stale},
                )
    version_state = None
    transfer_state = None
    tool_state = None
    if payload.decision == "approve":
        if approval.subject_type == "TRANSFER":
            transfer = _apply_transfer_approval(db, approval)
            transfer_state = transfer.state
        elif approval.subject_type == "RELIST":
            tool = _apply_relist_approval(db, approval, settings)
            tool_state = tool.status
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
        elif approval.subject_type == "RELIST":
            tool = db.get(Tool, approval.tool_id)
            targets = {approval.submitted_by_id}
            if tool is not None:
                targets.update({tool.creator_id, tool.maintainer_id})
            for target in targets:
                notify(
                    db,
                    person_id=target,
                    org_id=approval.org_id,
                    type="tool.relist_returned",
                    text=f"「{tool.name if tool else approval.tool_id}」恢复上架被退回：{reason}",
                    target_type="approval",
                    target_id=approval.id,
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
            "tool_state": tool_state,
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
        "tool_state": tool_state,
        "reason": approval.reason,
        "decided_at": iso(approval.decided_at, settings.time_zone),
        "assignment_id": assignment.id,
        "revision": approval.revision,
    }
