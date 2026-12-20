"""Shared recent-tool projection for the personal dashboard and /me."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..models import Person, Tool, UsageFact
from ..serializers import tool_cards
from ..timeutil import iso
from . import access


def recent_tool_rows(
    db: OrmSession,
    person: Person,
    *,
    tz: str,
    kind: str | None = None,
    limit: int | None = None,
) -> tuple[list[dict], int]:
    """Return verified recent tools without treating downloads as successful use."""
    department = access.primary_department(db, person)
    used_rows = db.execute(
        select(
            UsageFact.tool_id,
            func.max(UsageFact.occurred_at),
            func.count(UsageFact.id),
        )
        .where(
            UsageFact.org_id == person.org_id,
            UsageFact.person_id == person.id,
            UsageFact.type == "USE_SUCCEEDED",
            UsageFact.status == "accepted",
        )
        .group_by(UsageFact.tool_id)
        .order_by(func.max(UsageFact.occurred_at).desc())
    ).all()
    acquired_rows = db.execute(
        select(
            UsageFact.tool_id,
            func.max(UsageFact.occurred_at),
            func.count(UsageFact.id),
        )
        .where(
            UsageFact.org_id == person.org_id,
            UsageFact.person_id == person.id,
            UsageFact.type == "DOWNLOAD_COMPLETED",
            UsageFact.status == "accepted",
        )
        .group_by(UsageFact.tool_id)
    ).all()
    acquired_map = {
        tool_id: (last, int(runs or 0)) for tool_id, last, runs in acquired_rows
    }
    used_map = {
        tool_id: (last_used, int(runs or 0)) for tool_id, last_used, runs in used_rows
    }
    rows: list[tuple[str, object, int, object, int, str]] = []
    if kind == "used":
        for tool_id, (last_used, runs) in used_map.items():
            acquired = acquired_map.get(tool_id)
            rows.append(
                (
                    tool_id,
                    last_used,
                    runs,
                    acquired[0] if acquired else None,
                    acquired[1] if acquired else 0,
                    "used",
                )
            )
    elif kind == "acquired":
        for tool_id, (last_acquired, acquired_count) in acquired_map.items():
            used = used_map.get(tool_id)
            rows.append(
                (
                    tool_id,
                    used[0] if used else None,
                    used[1] if used else 0,
                    last_acquired,
                    acquired_count,
                    "acquired",
                )
            )
    else:
        for tool_id, (last_used, runs) in used_map.items():
            acquired = acquired_map.get(tool_id)
            rows.append(
                (
                    tool_id,
                    last_used,
                    runs,
                    acquired[0] if acquired else None,
                    acquired[1] if acquired else 0,
                    "used",
                )
            )
        # Download-only tools stay visible under a separate label and never
        # masquerade as a successful task.
        for tool_id, (last_acquired, acquired_count) in acquired_map.items():
            if tool_id not in used_map:
                rows.append(
                    (tool_id, None, 0, last_acquired, acquired_count, "acquired")
                )
    rows.sort(key=lambda item: item[1] or item[3], reverse=True)

    visible_rows = []
    for tool_id, last_used, runs, last_acquired, acquired_count, row_kind in rows:
        tool = db.get(Tool, tool_id)
        if tool is not None and access.tool_visible(db, tool, person, department):
            visible_rows.append(
                (
                    tool,
                    last_used,
                    int(runs or 0),
                    last_acquired,
                    acquired_count,
                    row_kind,
                )
            )
    total = len(visible_rows)
    if limit is not None:
        visible_rows = visible_rows[: max(0, limit)]
    cards = tool_cards(
        db,
        [tool for tool, *_ in visible_rows],
        person,
        tz,
        department,
    )
    items: list[dict] = []
    for card, (_tool, last_used, runs, last_acquired, acquired_runs, row_kind) in zip(
        cards, visible_rows, strict=False
    ):
        items.append(
            {
                "tool": card,
                "kind": row_kind,
                "last_used_at": iso(last_used, tz),
                "effective_runs": runs,
                "last_acquired_at": iso(last_acquired, tz),
                "acquired_at": iso(last_acquired, tz),
                "acquired_count": acquired_runs,
                "recent_source": row_kind,
            }
        )
    return items, total
