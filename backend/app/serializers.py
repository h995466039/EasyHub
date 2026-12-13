"""Wire formats shared by the REST routers."""

from __future__ import annotations

from sqlalchemy.orm import Session as OrmSession

from .constants import KIND_MANIFEST_FIELDS
from .models import (
    Approval,
    Artifact,
    Department,
    Domain,
    Notification,
    Person,
    Review,
    Tool,
    ToolVersion,
)
from .services import access, orgtree, toolstats
from .services.preconditions import etag
from .timeutil import iso


def brief_person(person: Person | None) -> dict | None:
    if person is None:
        return None
    return {
        "id": person.id,
        "display_name": person.display_name,
        "avatar_url": person.avatar_url,
    }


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
) -> dict:
    ids = access.audience_departments(db, mode, owner_dept_id, selected_ids)
    rows = department_map(db, ids)
    ordered = sorted(rows.values(), key=lambda row: (row.path_ids or [], row.name))
    return {"mode": mode, "departments": [brief_department(row) for row in ordered]}


def _actions_for(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion | None,
    viewer: Person,
    department: Department | None,
    *,
    include_admin: bool,
    departments: list[Department] | None = None,
) -> list[str]:
    actions = ["tools.read"]
    visible = access.tool_visible(db, tool, viewer, department, departments)
    listed = (
        visible
        and tool.status == "LISTED"
        and version is not None
        and version.state == "APPROVED"
    )
    if listed and version and version.source_type == "FILE":
        actions.append("tools.download")
    if listed and version and version.source_type == "URL":
        actions.append("tools.open_link")
    if listed and not access.is_tool_owner(tool, viewer):
        actions.extend(["favorites.write", "reviews.write"])
    if include_admin and department is not None:
        if access.has_permission_for_department(db, viewer, "tools.archive", tool.owner_dept_id):
            actions.append("tools.archive")
        if access.has_permission_for_department(db, viewer, "tools.suspend", tool.owner_dept_id):
            actions.append("tools.suspend")
        if access.has_permission_for_department(db, viewer, "tools.transfer", tool.owner_dept_id):
            actions.append("tools.transfer")
    return actions


def tool_cards(
    db: OrmSession,
    tools: list[Tool],
    viewer: Person,
    tz: str,
    department: Department | None = None,
) -> list[dict]:
    if not tools:
        return []
    ids = [row.id for row in tools]
    stats = toolstats.stats_for(db, ids)
    favorites = toolstats.my_favorite_ids(db, viewer.id, ids)
    versions = version_map(db, {row.current_version_id for row in tools})
    departments = department_map(db, {row.owner_dept_id for row in tools})
    all_departments = orgtree.all_departments(db, tools[0].org_id)
    domains = domain_map(db, {row.domain_id for row in tools if row.domain_id})
    people = person_map(db, {row.creator_id for row in tools})

    cards: list[dict] = []
    for tool in tools:
        version = versions.get(tool.current_version_id or "")
        bucket = stats.get(tool.id, {})
        cards.append(
            {
                "id": tool.id,
                "name": tool.name,
                "kind": tool.kind,
                "icon_key": tool.icon_key,
                "summary": tool.summary,
                "tags": list(tool.tags or []),
                "domain": brief_domain(domains.get(tool.domain_id or "")),
                "owner_department": brief_department(departments.get(tool.owner_dept_id)),
                "creator": brief_person(people.get(tool.creator_id)),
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
                "updated_at": iso(tool.updated_at, tz),
                "stats": bucket,
                "my_favorite": tool.id in favorites,
                "actions": _actions_for(
                    db,
                    tool,
                    version,
                    viewer,
                    department,
                    include_admin=False,
                    departments=all_departments,
                ),
            }
        )
    return cards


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
) -> dict:
    artifact = artifact_for_version(db, version)
    distributable = (
        tool.status == "LISTED"
        and version.state == "APPROVED"
        and version.source_type == "FILE"
        and artifact is not None
        and artifact.check_state == "PASSED"
    )
    payload = {
        "id": version.id,
        "tool_id": tool.id,
        "semver": version.semver,
        "change_note": version.change_note,
        "published_at": iso(version.published_at or version.submitted_at, tz),
        "compatibility": (version.manifest or {}).get("environment"),
        "source_type": version.source_type,
        "size_bytes": artifact.size_bytes if artifact else None,
        "sha256": artifact.sha256 if artifact else None,
        "distributable": distributable,
        "state": version.state,
        "etag": etag(version.revision),
    }
    if include_actions:
        payload["actions"] = ["tools.download"] if distributable else []
    return payload


def tool_detail(
    db: OrmSession,
    tool: Tool,
    viewer: Person,
    tz: str,
    department: Department | None = None,
) -> dict:
    card = tool_cards(db, [tool], viewer, tz, department)[0]
    versions = version_map(db, {tool.current_version_id})
    version = versions.get(tool.current_version_id or "")
    people = person_map(db, {tool.maintainer_id})
    my_review = toolstats.my_review(db, viewer.id, tool.id)
    card.update(
        {
            "maintainer": brief_person(people.get(tool.maintainer_id)),
            "instructions": tool.instructions,
            "manifest": dict(version.manifest or {}) if version else {},
            "audience": audience_payload(
                db, tool.audience_mode, tool.owner_dept_id, list(tool.audience_department_ids or [])
            ),
            "source_type": version.source_type if version else None,
            "source_url": version.https_url if version else None,
            "my_review": review_payload(db, my_review, tz) if my_review else None,
            "actions": _actions_for(
                db, tool, version, viewer, department, include_admin=True
            ),
            "revision": tool.revision,
            "etag": etag(tool.revision),
        }
    )
    whisper = KIND_MANIFEST_FIELDS.get(tool.kind, ())
    card["manifest_fields"] = list(whisper)
    return card


def approval_payload(db: OrmSession, approval: Approval, tz: str) -> dict:
    submitter = db.get(Person, approval.submitted_by_id)
    tool = db.get(Tool, approval.tool_id)
    version = db.get(ToolVersion, approval.version_id) if approval.version_id else None
    return {
        "id": approval.id,
        "subject_type": approval.subject_type,
        "tool_id": approval.tool_id,
        "tool": {"id": tool.id, "name": tool.name, "kind": tool.kind} if tool else None,
        "version_id": approval.version_id,
        "version": (
            {"id": version.id, "semver": version.semver, "state": version.state}
            if version
            else None
        ),
        "transfer_id": approval.transfer_id,
        "submitted_by": brief_person(submitter),
        "submitted_at": iso(approval.created_at, tz),
        "scope": {
            "kind": approval.scope_kind,
            "id": approval.scope_id,
            "label": approval.scope_label,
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
