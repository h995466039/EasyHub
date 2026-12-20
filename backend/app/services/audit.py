"""Append-only audit trail. Actors and objects keep event-time names."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session as OrmSession

from ..models import Assignment, Audit, Person


def record(
    db: OrmSession,
    *,
    actor: Person,
    action: str,
    object_type: str,
    object_id: str,
    assignment: Assignment | None = None,
    object_snapshot: dict[str, Any] | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    request_id: str | None = None,
    org_id: str | None = None,
    scope_kind: str | None = None,
    scope_id: str | None = None,
) -> Audit:
    if scope_kind is None:
        if assignment is not None:
            scope_kind = assignment.scope_kind
            scope_id = assignment.scope_id
        else:
            scope_kind = "SELF"
            scope_id = actor.id
    row = Audit(
        org_id=org_id or actor.org_id,
        actor_id=actor.id,
        actor_snapshot={"id": actor.id, "display_name": actor.display_name},
        assignment_id=assignment.id if assignment else None,
        scope_kind=scope_kind,
        scope_id=scope_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        object_snapshot=object_snapshot or {},
        before=before or {},
        after=after or {},
        reason=reason,
        request_id=request_id,
    )
    db.add(row)
    return row
