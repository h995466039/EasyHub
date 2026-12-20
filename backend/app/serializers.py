"""Wire formats shared by the REST routers."""

from __future__ import annotations

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session as OrmSession

from .config import Settings
from .constants import KIND_MANIFEST_FIELDS
from .models import (
    Approval,
    Artifact,
    Department,
    Domain,
    Membership,
    Notification,
    Person,
    Review,
    Tool,
    ToolVersion,
)
from .services import access, orgtree, toolstats
from .services.artifacts import artifact_payload, artifact_ready, check_summary
from .services.preconditions import etag
from .timeutil import iso, now_utc


def brief_person(
    person: Person | None, department: Department | None = None
) -> dict | None:
    if person is None:
        return None
    payload = {
        "id": person.id,
        "display_name": person.display_name,
        "avatar_url": person.avatar_url,
    }
    if department is not None:
        payload["department"] = brief_department(department)
    return payload


def brief_department(department: Department | None) -> dict | None:
    if department is None:
        return None
    return {"id": department.id, "name": department.name}


def brief_domain(domain: Domain | None) -> dict | None:
    if domain is None:
        return None
    return {"id": domain.id, "display_name": domain.display_name}


def person_map(db: OrmSession, ids: set[str]) -> dict[str, Person]:
    if not ids:
        return {}
    rows = db.query(Person).filter(Person.id.in_(ids)).all()
    return {row.id: row for row in rows}


def department_map(db: OrmSession, ids: set[str]) -> dict[str, Department]:
    if not ids:
        return {}
    rows = db.query(Department).filter(Department.id.in_(ids)).all()
    return {row.id: row for row in rows}


def person_primary_department_map(
    db: OrmSession, person_ids: set[str]
) -> dict[str, Department]:
    ids = {value for value in person_ids if value}
    if not ids:
        return {}
    moment = now_utc()
    rows = db.scalars(
        select(Membership).where(
            Membership.person_id.in_(ids),
            Membership.is_primary.is_(True),
            Membership.valid_from <= moment,
            or_(Membership.valid_to.is_(None), Membership.valid_to > moment),
        )
    ).all()
    dept_ids = {row.department_id for row in rows}
    departments = department_map(db, dept_ids)
    result: dict[str, Department] = {}
    for row in sorted(rows, key=lambda item: (item.valid_from, item.id), reverse=True):
        if row.person_id not in result and row.department_id in departments:
            result[row.person_id] = departments[row.department_id]
    return result


def person_and_primary_department_map(
    db: OrmSession, person_ids: set[str]
) -> tuple[dict[str, Person], dict[str, Department]]:
    ids = {value for value in person_ids if value}
    if not ids:
        return {}, {}
    moment = now_utc()
    rows = db.execute(
        select(Person, Department)
        .outerjoin(
            Membership,
            and_(
                Membership.person_id == Person.id,
                Membership.org_id == Person.org_id,
                Membership.is_primary.is_(True),
                Membership.valid_from <= moment,
                or_(
                    Membership.valid_to.is_(None),
                    Membership.valid_to > moment,
                ),
            ),
        )
        .outerjoin(Department, Department.id == Membership.department_id)
        .where(Person.id.in_(ids))
        .order_by(
            Person.id,
            Membership.valid_from.desc(),
            Membership.id.desc(),
        )
    ).all()
    people: dict[str, Person] = {}
    departments: dict[str, Department] = {}
    for person, department in rows:
        people[person.id] = person
        if person.id not in departments and department is not None:
            departments[person.id] = department
    return people, departments


def domain_map(db: OrmSession, ids: set[str]) -> dict[str, Domain]:
    if not ids:
        return {}
    rows = db.query(Domain).filter(Domain.id.in_(ids)).all()
    return {row.id: row for row in rows}


def version_map(db: OrmSession, version_ids: set[str | None]) -> dict[str, ToolVersion]:
    ids = {value for value in version_ids if value}
    if not ids:
        return {}
    rows = db.query(ToolVersion).filter(ToolVersion.id.in_(ids)).all()
    return {row.id: row for row in rows}


def artifact_for_version(db: OrmSession, version: ToolVersion | None) -> Artifact | None:
    if version is None or not version.artifact_id:
        return None
    return db.get(Artifact, version.artifact_id)


def audience_payload(
    db: OrmSession,
    mode: str,
    owner_dept_id: str,
    selected_ids: list[str] | None,
    *,
    revision: int = 1,
    departments: list[Department] | None = None,
    summary: dict | None = None,
) -> dict:
    ids = access.audience_departments(
        db, mode, owner_dept_id, selected_ids, departments=departments
    )
    if departments is not None:
        rows = {row.id: row for row in departments if row.id in ids}
    else:
        rows = department_map(db, ids)
    ordered = sorted(rows.values(), key=lambda row: (row.path_ids or [], row.name))
    if summary is None:
        summary = access.audience_summary(
            db,
            mode,
            owner_dept_id,
            selected_ids,
            revision=revision,
            departments=departments,
        )
    return {
        "mode": mode,
        "departments": [brief_department(row) for row in ordered],
        "summary": summary,
    }


def _actions_for(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion | None,
    viewer: Person,
    department: Department | None,
    *,
    include_admin: bool,
    departments: list[Department] | None = None,
    settings: Settings | None = None,
    permission_keys: set[str] | None = None,
) -> list[str]:
    actions = ["tools.read"]
    resolved_permissions = permission_keys

    def permissions() -> set[str]:
        nonlocal resolved_permissions
        if resolved_permissions is None:
            resolved_permissions = access.permission_keys_for_department(
                db,
                viewer,
                tool.owner_dept_id,
                departments=departments,
            )
        return resolved_permissions

    visible = access.tool_visible(db, tool, viewer, department, departments)
    listed = (
        visible
        and tool.status == "LISTED"
        and version is not None
        and version.state == "APPROVED"
        and access.version_visible(
            db, tool, version, viewer, department, departments
        )
    )
    if listed and version and version.source_type == "FILE":
        artifact = artifact_for_version(db, version)
        if artifact_ready(artifact, settings):
            actions.append("tools.download")
    if listed and version and version.source_type == "URL":
        actions.append("tools.open_link")
    if listed and not access.is_tool_owner(tool, viewer):
        actions.extend(["favorites.write", "reviews.write"])
    if include_admin and department is not None:
        allowed = permissions()
        if "tools.archive" in allowed:
            actions.append("tools.archive")
        if "tools.suspend" in allowed:
            actions.append("tools.suspend")
        if "tools.transfer" in allowed:
            actions.append("tools.transfer")
    if tool.status in {"ARCHIVED", "SUSPENDED"} and (
        tool.maintainer_id == viewer.id
        or (
            department is not None
            and bool({"tools.archive", "tools.suspend"} & permissions())
        )
    ):
        actions.append("tools.relist")
    return actions


def _tool_card_sources(
    db: OrmSession,
    tools: list[Tool],
    viewer: Person,
    *,
    person_ids: set[str] | None = None,
    all_departments: list[Department] | None = None,
) -> dict:
    ids = [row.id for row in tools]
    people_ids = (
        person_ids
        if person_ids is not None
        else {row.creator_id for row in tools}
    )
    stats, favorites = toolstats.stats_and_favorites_for(
        db, ids, viewer.id
    )
    department_ids = (
        {row.owner_dept_id for row in tools}
        | {row.origin_dept_id for row in tools}
    )
    if all_departments is not None:
        department_index = orgtree.index(all_departments)
        departments = {
            dept_id: department_index[dept_id]
            for dept_id in department_ids
            if dept_id in department_index
        }
    else:
        departments = department_map(db, department_ids)
    people, people_departments = person_and_primary_department_map(
        db, people_ids
    )
    return {
        "stats": stats,
        "favorites": favorites,
        "versions": version_map(db, {row.current_version_id for row in tools}),
        "departments": departments,
        "domains": domain_map(
            db, {row.domain_id for row in tools if row.domain_id}
        ),
        "people": people,
        "people_departments": people_departments,
    }


def _build_tool_card(
    db: OrmSession,
    tool: Tool,
    viewer: Person,
    tz: str,
    department: Department | None,
    settings: Settings | None,
    all_departments: list[Department],
    sources: dict,
    *,
    include_org_department_lists: bool,
    include_admin_actions: bool,
    permission_keys: set[str] | None,
) -> dict:
    versions = sources["versions"]
    departments = sources["departments"]
    domains = sources["domains"]
    people = sources["people"]
    people_departments = sources["people_departments"]
    version = versions.get(tool.current_version_id or "")
    bucket = sources["stats"].get(tool.id, {})
    audience_summary = access.audience_summary(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        revision=tool.revision,
        departments=all_departments,
        include_department_lists=include_org_department_lists,
    )
    return {
        "id": tool.id,
        "name": tool.name,
        "kind": tool.kind,
        "icon_key": tool.icon_key,
        "summary": tool.summary,
        "tags": list(tool.tags or []),
        "domain": brief_domain(domains.get(tool.domain_id or "")),
        "origin_department": brief_department(
            departments.get(tool.origin_dept_id)
        ),
        "owner_department": brief_department(
            departments.get(tool.owner_dept_id)
        ),
        "creator": brief_person(
            people.get(tool.creator_id),
            people_departments.get(tool.creator_id),
        ),
        "status": tool.status,
        "current_version": (
            {
                "id": version.id,
                "semver": version.semver,
                "source_type": version.source_type,
            }
            if version is not None
            else None
        ),
        "audience_mode": tool.audience_mode,
        "audience_summary": audience_summary,
        "updated_at": iso(tool.updated_at, tz),
        "stats": bucket,
        "my_favorite": tool.id in sources["favorites"],
        "actions": _actions_for(
            db,
            tool,
            version,
            viewer,
            department,
            include_admin=include_admin_actions,
            departments=all_departments,
            settings=settings,
            permission_keys=permission_keys,
        ),
    }


def tool_cards(
    db: OrmSession,
    tools: list[Tool],
    viewer: Person,
    tz: str,
    department: Department | None = None,
    settings: Settings | None = None,
    *,
    all_departments: list[Department] | None = None,
    include_org_department_lists: bool = True,
) -> list[dict]:
    if not tools:
        return []
    if all_departments is None:
        all_departments = orgtree.all_departments(db, tools[0].org_id)
    sources = _tool_card_sources(
        db,
        tools,
        viewer,
        all_departments=all_departments,
    )
    return [
        _build_tool_card(
            db,
            tool,
            viewer,
            tz,
            department,
            settings,
            all_departments,
            sources,
            include_org_department_lists=include_org_department_lists,
            include_admin_actions=False,
            permission_keys=None,
        )
        for tool in tools
    ]


def review_payload(
    db: OrmSession, review: Review, tz: str, author: Person | None = None
) -> dict:
    if author is None:
        author = db.get(Person, review.person_id)
    return {
        "id": review.id,
        "author": brief_person(author),
        "version_id": review.version_id,
        "score": review.score,
        "text": review.text,
        "updated_at": iso(review.updated_at, tz),
        "etag": etag(review.revision),
    }


def version_payload(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion,
    viewer: Person,
    tz: str,
    *,
    include_actions: bool = True,
    settings: Settings | None = None,
) -> dict:
    artifact = artifact_for_version(db, version)
    listed_approved = (
        tool.status == "LISTED"
        and version.state == "APPROVED"
    )
    artifact_ok = version.source_type != "FILE" or artifact_ready(artifact, settings)
    available = listed_approved and artifact_ok
    distributable = available and version.source_type == "FILE"
    audience_owner_id = access.version_audience_owner(db, tool, version)
    payload = {
        "id": version.id,
        "tool_id": tool.id,
        "semver": version.semver,
        "change_note": version.change_note,
        "published_at": iso(version.published_at or version.submitted_at, tz),
        "compatibility": (version.manifest or {}).get("environment"),
        "source_type": version.source_type,
        "source_url": version.https_url,
        "size_bytes": artifact.size_bytes if artifact else None,
        "sha256": artifact.sha256 if artifact else None,
        "distributable": distributable,
        "state": version.state,
        "name": version.name if version.name is not None else tool.name,
        "summary": version.summary if version.summary is not None else tool.summary,
        "instructions": version.instructions if version.instructions is not None else tool.instructions,
        "kind": version.kind or tool.kind,
        "domain_id": version.domain_id if version.domain_id is not None else tool.domain_id,
        "tags": list(version.tags) if version.tags is not None else list(tool.tags or []),
        "icon_key": version.icon_key or tool.icon_key,
        "manifest": dict(version.manifest or {}),
        "audience": audience_payload(
            db,
            version.audience_mode,
            audience_owner_id,
            list(version.audience_department_ids or []),
            revision=version.audience_revision or 1,
        ),
        "artifact": artifact_payload(artifact, settings) if artifact else None,
        "check_summary": check_summary(artifact, settings),
        "available": available,
        "unavailable_reason": (
            None
            if available
            else (
                "工具当前不在架或已停止分发"
                if tool.status != "LISTED"
                else "该版本尚未批准分发"
                if version.state != "APPROVED"
                else "附件尚未通过当前检查策略"
            )
        ),
        "etag": etag(version.revision),
    }
    if include_actions:
        if distributable:
            payload["actions"] = ["tools.download"]
        elif available and version.source_type == "URL":
            payload["actions"] = ["tools.open_link"]
        else:
            payload["actions"] = []
    return payload


def tool_detail(
    db: OrmSession,
    tool: Tool,
    viewer: Person,
    tz: str,
    department: Department | None = None,
    settings: Settings | None = None,
    *,
    all_departments: list[Department] | None = None,
) -> dict:
    if all_departments is None:
        all_departments = orgtree.all_departments(db, tool.org_id)
    people_ids = {tool.creator_id, tool.maintainer_id}
    sources = _tool_card_sources(
        db,
        [tool],
        viewer,
        person_ids=people_ids,
        all_departments=all_departments,
    )
    permission_keys = access.permission_keys_for_department(
        db, viewer, tool.owner_dept_id, departments=all_departments
    )
    card = _build_tool_card(
        db,
        tool,
        viewer,
        tz,
        department,
        settings,
        all_departments,
        sources,
        include_org_department_lists=False,
        include_admin_actions=True,
        permission_keys=permission_keys,
    )
    versions = sources["versions"]
    version = versions.get(tool.current_version_id or "")
    people = sources["people"]
    people_departments = sources["people_departments"]
    latest_review = db.scalars(
        select(Review)
        .where(Review.person_id == viewer.id, Review.tool_id == tool.id)
        .order_by(Review.revision.desc(), Review.id.desc())
    ).first()
    my_review = latest_review if latest_review is not None and latest_review.state == "ACTIVE" else None
    artifact = artifact_for_version(db, version)
    snapshot_kind = (version.kind if version and version.kind else tool.kind)
    actions = list(card["actions"])
    relations = []
    if tool.creator_id == viewer.id:
        relations.append("creator")
    if tool.maintainer_id == viewer.id:
        relations.append("maintainer")
        actions.append("versions.create")
    card.update(
        {
            "origin_department": brief_department(
                sources["departments"].get(tool.origin_dept_id)
            ),
            "creator": brief_person(
                people.get(tool.creator_id), people_departments.get(tool.creator_id)
            ),
            "maintainer": brief_person(
                people.get(tool.maintainer_id), people_departments.get(tool.maintainer_id)
            ),
            "instructions": (
                version.instructions
                if version is not None and version.instructions is not None
                else tool.instructions
            ),
            "manifest": dict(version.manifest or {}) if version else {},
            "audience": audience_payload(
                db,
                tool.audience_mode,
                tool.owner_dept_id,
                list(tool.audience_department_ids or []),
                revision=tool.revision,
                departments=all_departments,
                summary=card["audience_summary"],
            ),
            "source_type": version.source_type if version else None,
            "source_url": version.https_url if version else None,
            "artifact": artifact_payload(artifact, settings) if artifact else None,
            "my_review": review_payload(db, my_review, tz) if my_review else None,
            "my_review_state": (
                latest_review.state if latest_review is not None else "NONE"
            ),
            "my_review_etag": etag(latest_review.revision) if latest_review is not None else None,
            "check_summary": check_summary(artifact, settings),
            "actions": list(dict.fromkeys(actions)),
            "relations": relations,
            "revision": tool.revision,
            "etag": etag(tool.revision),
        }
    )
    whisper = KIND_MANIFEST_FIELDS.get(snapshot_kind, ())
    card["manifest_fields"] = list(whisper)
    return card


def approval_payload(db: OrmSession, approval: Approval, tz: str) -> dict:
    submitter = db.get(Person, approval.submitted_by_id)
    tool = db.get(Tool, approval.tool_id)
    version = db.get(ToolVersion, approval.version_id) if approval.version_id else None
    snapshot_name = (
        version.name
        if version is not None and version.name is not None
        else (tool.name if tool is not None else "")
    )
    snapshot_kind = (
        version.kind
        if version is not None and version.kind
        else (tool.kind if tool is not None else None)
    )
    return {
        "id": approval.id,
        "subject_type": approval.subject_type,
        "tool_id": approval.tool_id,
        "tool": (
            {"id": tool.id, "name": snapshot_name, "kind": snapshot_kind}
            if tool is not None
            else None
        ),
        "version_id": approval.version_id,
        "version": (
            {
                "id": version.id,
                "semver": version.semver,
                "state": version.state,
                "name": version.name if version.name is not None else (tool.name if tool else None),
            }
            if version
            else None
        ),
        "transfer_id": approval.transfer_id,
        "submitted_by": brief_person(submitter),
        "submitted_at": iso(approval.created_at, tz),
        "scope": {
            "kind": approval.scope_kind,
            "id": approval.scope_id,
            "label": (
                "全组织"
                if approval.scope_kind == "ROOT"
                else (
                    db.get(Department, approval.scope_id).name
                    if db.get(Department, approval.scope_id) is not None
                    else approval.scope_label
                )
            ),
        },
        "state": approval.state,
        "decided_at": iso(approval.decided_at, tz),
        "reason": approval.reason,
        "actions": ["approvals.decision"] if approval.state == "OPEN" else [],
        "etag": etag(approval.revision),
    }


def notification_payload(row: Notification, tz: str) -> dict:
    return {
        "id": row.id,
        "type": row.type,
        "text": row.text,
        "created_at": iso(row.created_at, tz),
        "read_at": iso(row.read_at, tz),
        "target": {"type": row.target_type, "id": row.target_id},
    }
