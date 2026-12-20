"""Read-only audit trail."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError
from ..models import Audit, Person
from ..services import access, pagination
from ..services.validation import parse_time
from ..timeutil import iso

router = APIRouter(prefix="/audits", tags=["audits"])


@router.get("")
def list_audits(
    request: Request,
    object_type: str | None = None,
    object_id: str | None = None,
    action: str | None = None,
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment_id = request.headers.get("X-Assignment-Id")
    if not assignment_id:
        raise ApiError(
            400,
            "ASSIGNMENT_REQUIRED",
            "审计查询必须携带 X-Assignment-Id，并使用当前页面的有效任职。",
        )
    access.require_permission(db, person, "audit.read", assignment_id=assignment_id)
    audit_assignments = access.permission_assignments(db, person, "audit.read")
    stmt = select(Audit).where(Audit.org_id == person.org_id)
    if not any(row.scope_kind == "ROOT" for row in audit_assignments):
        allowed: set[str] = set()
        for row in audit_assignments:
            allowed |= access.assignment_scope_departments(db, row)
        if not allowed:
            raise ApiError(403, "OUT_OF_SCOPE", "当前任职没有可查看的审计范围。")
        stmt = stmt.where(
            Audit.scope_kind == "DEPARTMENT", Audit.scope_id.in_(allowed)
        )
    if object_type:
        stmt = stmt.where(Audit.object_type == object_type)
    if object_id:
        stmt = stmt.where(Audit.object_id == object_id)
    if action:
        stmt = stmt.where(Audit.action == action)
    start = parse_time(from_, settings.time_zone, "from", "起始时间")
    end = parse_time(to, settings.time_zone, "to", "结束时间")
    if start:
        stmt = stmt.where(Audit.occurred_at >= start)
    if end:
        stmt = stmt.where(Audit.occurred_at < end)
    rows = list(
        db.scalars(
            stmt.order_by(Audit.occurred_at.desc(), Audit.id.desc())
        ).all()
    )
    fp = pagination.fingerprint(
        kind="audits",
        person=person.id,
        object_type=object_type,
        object_id=object_id,
        action=action,
        from_=from_,
        to=to,
    )
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    items = [
        {
            "id": row.id,
            "action": row.action,
            "actor_id": row.actor_id,
            "actor_snapshot": row.actor_snapshot,
            "assignment_id": row.assignment_id,
            "scope_kind": row.scope_kind,
            "scope_id": row.scope_id,
            "object_type": row.object_type,
            "object_id": row.object_id,
            "object_snapshot": row.object_snapshot,
            "before": row.before,
            "after": row.after,
            "reason": row.reason,
            "occurred_at": iso(row.occurred_at, settings.time_zone),
            "request_id": row.request_id,
        }
        for row in window
    ]
    return pagination.page_response(items, next_cursor, total=len(rows))
