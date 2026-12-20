"""Employee context, personal workspace, notification inbox."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import UPLOAD_POLICY_REVISION
from ..deps import get_current_person, get_db, get_settings
from ..errors import not_found
from ..models import (
    Approval,
    Favorite,
    Notification,
    Organization,
    Person,
    Review,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..schemas import ReadAllRequest
from ..serializers import (
    brief_department,
    notification_payload,
    tool_cards,
)
from ..services import access, pagination, score
from ..services.notify import mark_read, unread_count
from ..services.validation import parse_time
from ..timeutil import iso, now_utc

router = APIRouter(tags=["me"])


@router.get("/me")
def get_me(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    organization = db.get(Organization, person.org_id)
    department = access.primary_department(db, person)
    return {
        "id": person.id,
        "display_name": person.display_name,
        "avatar_url": person.avatar_url,
        "status": access.person_status(db, person),
        "job_title": person.job_title,
        "department": brief_department(department),
        "organization": (
            {
                "id": organization.id,
                "display_name": organization.display_name,
                "time_zone": organization.time_zone,
            }
            if organization
            else None
        ),
        "actions": access.permission_keys_for(db, person),
        "contexts": access.assignment_contexts(db, person),
        "upload_policy": {
            "max_bytes": settings.max_upload_bytes,
            "extensions": list(settings.allowed_extensions),
            "policy_revision": UPLOAD_POLICY_REVISION,
            "check_level": settings.file_check_level,
            "file_policy_revision": settings.file_check_policy_revision,
        },
    }


@router.get("/me/views")
def get_views(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    items = access.views_for(db, person)
    return {"items": items, "next_cursor": None}


@router.get("/me/drafts")
def get_drafts(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    cursor: str | None = None,
    limit: int | None = 20,
):
    rows = db.execute(
        select(ToolVersion, Tool)
        .join(Tool, Tool.id == ToolVersion.tool_id)
        .where(
            Tool.maintainer_id == person.id,
            ToolVersion.state.in_(("DRAFT", "RETURNED")),
        )
        .order_by(ToolVersion.updated_at.desc(), ToolVersion.id.desc())
    ).all()
    fp = pagination.fingerprint(kind="me.drafts", person=person.id)
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    items = []
    for version, tool in window:
        items.append(
            {
                "tool_id": tool.id,
                "version_id": version.id,
                "name": version.name if version.name is not None else tool.name,
                "kind": version.kind or tool.kind,
                "step": version.draft_step,
                "state": version.state,
                "returned_reason": version.returned_reason,
                "updated_at": iso(version.updated_at, settings.time_zone),
                "revision": version.revision,
                "etag": f'"{version.revision}"',
            }
        )
    return pagination.page_response(items, next_cursor, total=len(rows))


@router.get("/me/tools")
def get_my_tools(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    relation: str = Query("creator", pattern="^(creator|maintainer)$"),
    state: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
):
    department = access.primary_department(db, person)
    stmt = select(Tool).where(Tool.org_id == person.org_id)
    if relation == "creator":
        stmt = stmt.where(Tool.creator_id == person.id)
    else:
        stmt = stmt.where(Tool.maintainer_id == person.id)
    if state:
        stmt = stmt.where(Tool.status == state.upper())
    stmt = stmt.order_by(Tool.updated_at.desc(), Tool.id.desc())
    tools = list(db.scalars(stmt).all())
    fp = pagination.fingerprint(
        kind="me.tools", person=person.id, relation=relation, state=state
    )
    window, next_cursor = pagination.paginate(tools, cursor, fp, limit)
    cards = tool_cards(db, window, person, settings.time_zone, department)
    for card, tool in zip(cards, window, strict=False):
        card["status"] = tool.status
        versions = list(
            db.scalars(
                select(ToolVersion)
                .where(ToolVersion.tool_id == tool.id)
                .order_by(ToolVersion.updated_at.desc(), ToolVersion.id.desc())
            ).all()
        )
        submissions = []
        for version in versions:
            if version.state not in {"DRAFT", "PENDING", "RETURNED", "APPROVED"}:
                continue
            approval = db.scalars(
                select(Approval)
                .where(Approval.version_id == version.id)
                .order_by(Approval.created_at.desc(), Approval.id.desc())
            ).first()
            if version.state == "APPROVED" and version.id == tool.current_version_id:
                continue
            actions = []
            if version.state in {"DRAFT", "RETURNED"} and tool.maintainer_id == person.id:
                actions = ["versions.update", "versions.submit", "versions.delete"]
            submissions.append(
                {
                    "id": version.id,
                    "semver": version.semver,
                    "name": version.name if version.name is not None else tool.name,
                    "kind": version.kind or tool.kind,
                    "state": version.state,
                    "returned_reason": version.returned_reason,
                    "approval_id": approval.id if approval else None,
                    "approval_state": approval.state if approval else None,
                    "submitted_at": iso(version.submitted_at, settings.time_zone),
                    "updated_at": iso(version.updated_at, settings.time_zone),
                    "actions": actions,
                }
            )
        pending = next((row for row in submissions if row["state"] == "PENDING"), None)
        returned = next((row for row in submissions if row["state"] == "RETURNED"), None)
        card["submissions"] = submissions
        if not card.get("name"):
            preferred = next(
                (
                    row
                    for row in submissions
                    if row["state"] in {"PENDING", "RETURNED", "DRAFT"}
                ),
                submissions[0] if submissions else None,
            )
            if preferred is not None:
                card["name"] = preferred["name"]
                card["kind"] = preferred["kind"]
        card["pending_version"] = (
            {
                "id": pending["id"],
                "semver": pending["semver"],
                "submitted_at": pending["submitted_at"],
                "approval_state": pending["approval_state"],
            }
            if pending
            else None
        )
        card["returned_reason"] = returned["returned_reason"] if returned else None
        card["relations"] = [
            label
            for label, condition in (
                ("creator", tool.creator_id == person.id),
                ("maintainer", tool.maintainer_id == person.id),
            )
            if condition
        ]
    return pagination.page_response(cards, next_cursor, total=len(tools))


@router.get("/me/favorites")
def get_my_favorites(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    cursor: str | None = None,
    limit: int | None = 20,
):
    department = access.primary_department(db, person)
    rows = db.execute(
        select(Favorite, Tool)
        .join(Tool, Tool.id == Favorite.tool_id)
        .where(
            Favorite.person_id == person.id,
            Favorite.org_id == person.org_id,
            Favorite.active.is_(True),
        )
        .order_by(Favorite.saved_at.desc(), Favorite.id.desc())
    ).all()
    visible = [(row, tool) for row, tool in rows if access.tool_visible(db, tool, person, department)]
    fp = pagination.fingerprint(kind="me.favorites", person=person.id)
    window, next_cursor = pagination.paginate(visible, cursor, fp, limit)
    cards = tool_cards(db, [tool for _, tool in window], person, settings.time_zone, department)
    for card, (favorite, _tool) in zip(cards, window, strict=False):
        card["saved_at"] = iso(favorite.saved_at, settings.time_zone)
    return pagination.page_response(cards, next_cursor, total=len(visible))


@router.get("/me/reviews")
def get_my_reviews(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    cursor: str | None = None,
    limit: int | None = 20,
):
    rows = db.execute(
        select(Review, Tool)
        .join(Tool, Tool.id == Review.tool_id)
        .where(Review.person_id == person.id, Review.state == "ACTIVE")
        .order_by(Review.updated_at.desc(), Review.id.desc())
    ).all()
    fp = pagination.fingerprint(kind="me.reviews", person=person.id)
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    from ..models import Department, Domain
    from ..serializers import brief_department, brief_domain, brief_person, person_primary_department_map

    creator_ids = {tool.creator_id for _review, tool in window}
    creator_rows = db.execute(
        select(Person).where(Person.id.in_(creator_ids))
    ).scalars().all() if creator_ids else []
    creator_map = {row.id: row for row in creator_rows}
    creator_depts = person_primary_department_map(db, creator_ids)
    dept_ids = {tool.owner_dept_id for _review, tool in window}
    depts = {
        row.id: row
        for row in db.scalars(select(Department).where(Department.id.in_(dept_ids))).all()
    } if dept_ids else {}
    domain_ids = {tool.domain_id for _review, tool in window if tool.domain_id}
    doms = {
        row.id: row
        for row in db.scalars(select(Domain).where(Domain.id.in_(domain_ids))).all()
    } if domain_ids else {}
    items = []
    for review, tool in window:
        version = db.get(ToolVersion, review.version_id) if review.version_id else None
        items.append(
            {
                "tool": {
                    "id": tool.id,
                    "name": (version.name if version and version.name is not None else tool.name),
                    "kind": (version.kind if version and version.kind else tool.kind),
                    "icon_key": tool.icon_key,
                    "summary": (version.summary if version and version.summary is not None else tool.summary),
                    "owner_department": brief_department(depts.get(tool.owner_dept_id)),
                    "creator": brief_person(creator_map.get(tool.creator_id), creator_depts.get(tool.creator_id)),
                    "domain": brief_domain(doms.get(tool.domain_id or "")),
                    "audience_mode": tool.audience_mode,
                },
                "score": review.score,
                "text": review.text,
                "version_id": review.version_id,
                "updated_at": iso(review.updated_at, settings.time_zone),
                "etag": f'"{review.revision}"',
            }
        )
    return pagination.page_response(items, next_cursor, total=len(rows))


@router.get("/me/recent-tools")
def get_recent_tools(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    cursor: str | None = None,
    limit: int | None = 20,
):
    department = access.primary_department(db, person)
    rows = db.execute(
        select(
            UsageFact.tool_id,
            func.max(UsageFact.occurred_at),
            func.count(UsageFact.id),
        )
        .where(
            UsageFact.person_id == person.id,
            UsageFact.type == "USE_SUCCEEDED",
            UsageFact.status == "accepted",
        )
        .group_by(UsageFact.tool_id)
        .order_by(func.max(UsageFact.occurred_at).desc())
    ).all()
    visible_rows = []
    for tool_id, last_used, runs in rows:
        tool = db.get(Tool, tool_id)
        if tool is not None and access.tool_visible(db, tool, person, department):
            visible_rows.append((tool, last_used, int(runs or 0)))
    fp = pagination.fingerprint(kind="me.recent", person=person.id)
    window, next_cursor = pagination.paginate(visible_rows, cursor, fp, limit)
    cards = tool_cards(db, [tool for tool, _, _ in window], person, settings.time_zone, department)
    items = []
    for card, (_tool, last_used, runs) in zip(cards, window, strict=False):
        items.append(
            {
                "tool": card,
                "last_used_at": iso(last_used, settings.time_zone),
                "effective_runs": runs,
            }
        )
    return pagination.page_response(items, next_cursor, total=len(visible_rows))


@router.get("/me/contributions")
def get_my_contributions(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
    tool_id: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
):
    entries = score.entries_for(db, person.id)
    if from_ or to:
        start = parse_time(from_, settings.time_zone, "from", "起始时间")
        end = parse_time(to, settings.time_zone, "to", "结束时间")
        filtered = []
        for entry in entries:
            if start and entry.occurred_at < start:
                continue
            if end and entry.occurred_at >= end:
                continue
            filtered.append(entry)
        entries = filtered
    if tool_id:
        entries = [entry for entry in entries if entry.tool_id == tool_id]
    fp = pagination.fingerprint(
        kind="me.contributions", person=person.id, from_=from_, to=to, tool_id=tool_id
    )
    window, next_cursor = pagination.paginate(entries, cursor, fp, limit)
    tool_ids = {entry.tool_id for entry in window}
    tools = {row.id: row for row in db.scalars(select(Tool).where(Tool.id.in_(tool_ids))).all()} if tool_ids else {}
    items = [
        {
            "id": entry.id,
            "tool_id": entry.tool_id,
            "tool": (
                {"id": tools[entry.tool_id].id, "name": tools[entry.tool_id].name}
                if entry.tool_id in tools
                else None
            ),
            "reason": entry.reason,
            "delta": entry.delta,
            "occurred_at": iso(entry.occurred_at, settings.time_zone),
            "rule_version": entry.rule_version,
            "reversal_of": entry.reversal_of,
        }
        for entry in window
    ]
    return pagination.page_response(items, next_cursor, total=len(entries))


@router.get("/me/notifications")
def get_notifications(
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    unread_only: bool = False,
    cursor: str | None = None,
    limit: int | None = 20,
):
    stmt = select(Notification).where(
        Notification.person_id == person.id,
        Notification.org_id == person.org_id,
    )
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = list(
        db.scalars(stmt.order_by(Notification.created_at.desc(), Notification.id.desc())).all()
    )
    fp = pagination.fingerprint(
        kind="me.notifications", person=person.id, unread_only=unread_only
    )
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    return {
        "items": [notification_payload(row, settings.time_zone) for row in window],
        "next_cursor": next_cursor,
        "total": len(rows),
        "unread_count": unread_count(db, person.id, person.org_id),
    }


@router.put("/me/notifications/{notification_id}/read")
def read_notification(
    notification_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    row = mark_read(db, person.id, notification_id)
    if row is None:
        raise not_found("消息不存在或不可见。")
    db.commit()
    return {
        "notification": notification_payload(row, settings.time_zone),
        "unread_count": unread_count(db, person.id, person.org_id),
    }


@router.post("/me/notifications/read-all")
def read_all_notifications(
    payload: ReadAllRequest | None = Body(default=None),
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    through = parse_time(
        payload.through if payload else None,
        settings.time_zone,
        "through",
        "截止时间",
    )
    stmt = select(Notification).where(
        Notification.person_id == person.id,
        Notification.org_id == person.org_id,
        Notification.read_at.is_(None),
    )
    if through is not None:
        stmt = stmt.where(Notification.created_at <= through)
    stamp = now_utc()
    for row in db.scalars(stmt).all():
        row.read_at = stamp
    db.commit()
    return {"unread_count": unread_count(db, person.id, person.org_id)}
