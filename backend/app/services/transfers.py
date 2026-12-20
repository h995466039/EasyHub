"""Transfer basis capture and stale-confirmation detection."""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..models import Approval, Department, Person, Tool, ToolVersion, Transfer
from ..timeutil import now_utc
from . import access, orgtree
from .notify import notify


def org_tree_fingerprint(db: OrmSession, org_id: str) -> str:
    rows = sorted(
        (
            row.id,
            row.parent_id or "",
            row.status,
            row.name,
        )
        for row in orgtree.all_departments(db, org_id)
    )
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def active_membership_id(
    db: OrmSession, person_id: str, org_id: str
) -> str | None:
    membership = access.active_membership(db, person_id, None, org_id)
    return membership.id if membership is not None else None


def basis(
    db: OrmSession,
    tool: Tool,
    target_dept_id: str,
    recipient_id: str,
    mode: str,
    selected: list[str],
) -> dict:
    scope_kind, scope_id, scope_label = access.approval_scope_for_audience(
        db, tool.org_id, target_dept_id, mode, selected
    )
    summary = access.audience_summary(
        db,
        mode,
        target_dept_id,
        selected,
        revision=tool.revision + 1,
    )
    return {
        "tool_revision_at_start": tool.revision,
        "policy_version": summary["policy_version"],
        "from_membership_id": active_membership_id(db, tool.maintainer_id, tool.org_id),
        "to_membership_id": active_membership_id(db, recipient_id, tool.org_id),
        "approval_scope": {
            "kind": scope_kind,
            "id": scope_id,
            "label": scope_label,
            "tree_fingerprint": org_tree_fingerprint(db, tool.org_id),
        },
    }


def stale_reasons(db: OrmSession, transfer: Transfer, tool: Tool | None) -> list[str]:
    if tool is None:
        return ["工具已不存在"]
    reasons: list[str] = []
    if tool.status != "LISTED":
        reasons.append("工具已不在架")
    if tool.revision != transfer.tool_revision_at_start:
        reasons.append("工具修订已变化")
    if tool.owner_dept_id != transfer.from_dept_id:
        reasons.append("工具归属部门已变化")
    if tool.maintainer_id != transfer.from_maintainer_id:
        reasons.append("工具当前维护人已变化")

    sender = db.get(Person, transfer.from_maintainer_id)
    sender_membership = access.active_membership(
        db, transfer.from_maintainer_id, None, transfer.org_id
    )
    if (
        sender is None
        or sender.status != "ACTIVE"
        or sender_membership is None
        or sender_membership.department_id != transfer.from_dept_id
        or (
            transfer.from_membership_id
            and sender_membership.id != transfer.from_membership_id
        )
    ):
        reasons.append("发出方资格或主属已变化")

    recipient = db.get(Person, transfer.to_maintainer_id)
    recipient_membership = access.active_membership(
        db, transfer.to_maintainer_id, None, transfer.org_id
    )
    target = db.get(Department, transfer.to_dept_id)
    if (
        recipient is None
        or recipient.status != "ACTIVE"
        or recipient_membership is None
        or recipient_membership.department_id != transfer.to_dept_id
        or (
            transfer.to_membership_id
            and recipient_membership.id != transfer.to_membership_id
        )
        or target is None
        or target.status != "ACTIVE"
    ):
        reasons.append("接收方资格、主属或部门状态已变化")

    scope = dict(transfer.approval_scope or {})
    stored_fingerprint = scope.get("tree_fingerprint")
    if stored_fingerprint and stored_fingerprint != org_tree_fingerprint(
        db, transfer.org_id
    ):
        reasons.append("组织树已变化")
    current_scope_kind, current_scope_id, _label = access.approval_scope_for_audience(
        db,
        transfer.org_id,
        transfer.to_dept_id,
        transfer.audience_mode,
        list(transfer.audience_department_ids or []),
    )
    if (
        scope
        and (
            scope.get("kind") != current_scope_kind
            or scope.get("id") != current_scope_id
        )
    ):
        reasons.append("拟审批范围已变化")
    summary = access.audience_summary(
        db,
        transfer.audience_mode,
        transfer.to_dept_id,
        list(transfer.audience_department_ids or []),
        revision=transfer.tool_revision_at_start + 1,
    )
    if transfer.policy_version and summary["policy_version"] != transfer.policy_version:
        reasons.append("读者政策已变化")

    unresolved_version = db.scalars(
        select(ToolVersion).where(
            ToolVersion.tool_id == tool.id,
            ToolVersion.state.in_(("DRAFT", "PENDING", "RETURNED")),
        )
    ).first()
    if unresolved_version is not None:
        reasons.append("工具出现未决版本申报")
    pending_submission = db.scalars(
        select(Approval).where(
            Approval.tool_id == tool.id,
            Approval.subject_type.in_(("VERSION", "RELIST")),
            Approval.state.in_(("OPEN", "UNASSIGNED")),
        )
    ).first()
    if pending_submission is not None:
        reasons.append("工具出现待处理审核任务")
    return list(dict.fromkeys(reasons))


def mark_stale(
    db: OrmSession,
    transfer: Transfer,
    reasons: list[str],
    *,
    actor_id: str | None,
) -> None:
    reason = "移交依据已变化：" + "、".join(reasons) + "。请重新预览并发起移交。"
    transfer.state = "RETURNED"
    transfer.returned_reason = reason
    transfer.returned_by_id = actor_id
    transfer.returned_at = now_utc()
    transfer.sender_confirmed_at = None
    transfer.receiver_confirmed_at = None
    transfer.revision += 1
    timestamp = now_utc()
    for approval in db.scalars(
        select(Approval).where(
            Approval.transfer_id == transfer.id,
            Approval.subject_type == "TRANSFER",
            Approval.state.in_(("OPEN", "UNASSIGNED")),
        )
    ).all():
        approval.state = "RETURNED"
        approval.decided_by_id = actor_id
        approval.reason = reason
        approval.decided_at = timestamp
        approval.revision += 1
    tool = db.get(Tool, transfer.tool_id)
    for person_id in dict.fromkeys(
        (
            transfer.from_maintainer_id,
            transfer.to_maintainer_id,
            transfer.created_by_id,
        )
    ):
        notify(
            db,
            person_id=person_id,
            org_id=transfer.org_id,
            type="transfer.returned",
            text=f"「{tool.name if tool else transfer.tool_id}」{reason}",
            target_type="transfer",
            target_id=transfer.id,
        )
