"""Business domain catalog: rename, order, migrate and retire."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, invalid, not_found
from ..models import Domain, Person, Tool, ToolVersion
from ..schemas import DomainCreate, DomainOrder, DomainPatch, MigrateDelete, MigrationPreview
from ..services import access, audit, preview
from ..services.preconditions import etag, require_if_match
from ..services.validation import normalize_key, validate_domain_name
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/domains", tags=["domains"])


def _catalog_revision(db: OrmSession, org_id: str) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(Domain.revision), 0)).where(Domain.org_id == org_id)
    )
    return int(total or 0)


def _domain_payload(db: OrmSession, domain: Domain, tz: str, visible_count: int | None = None) -> dict:
    payload = {
        "id": domain.id,
        "display_name": domain.display_name,
        "icon_key": domain.icon_key,
        "sort_order": domain.sort_order,
        "status": domain.status,
        "revision": domain.revision,
        "etag": etag(domain.revision),
        "updated_at": iso(domain.updated_at, tz),
    }
    if visible_count is not None:
        payload["visible_count"] = visible_count
    return payload


def _active_domains(db: OrmSession, org_id: str) -> list[Domain]:
    return list(
        db.scalars(
            select(Domain)
            .where(Domain.org_id == org_id, Domain.status == "ACTIVE")
            .order_by(Domain.sort_order, Domain.id)
        ).all()
    )


def _require_domain(db: OrmSession, domain_id: str, person: Person) -> Domain:
    domain = db.get(Domain, domain_id)
    if domain is None or domain.org_id != person.org_id:
        raise not_found("领域不存在或不可见。")
    return domain


def _require_name_free(db: OrmSession, org_id: str, name: str, exclude_id: str | None = None) -> None:
    key = normalize_key(name)
    stmt = select(Domain).where(Domain.org_id == org_id)
    if exclude_id:
        stmt = stmt.where(Domain.id != exclude_id)
    for row in db.scalars(stmt).all():
        if row.normalized_name == key:
            raise conflict("DOMAIN_NAME_TAKEN", "领域名称已被使用。")


@router.get("")
def list_domains(
    response: Response,
    include_counts: bool = False,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    domains = _active_domains(db, person.org_id)
    revision = _catalog_revision(db, person.org_id)
    counts: dict[str, int] = {}
    if include_counts:
        from ..services import catalog

        visible = catalog.visible_listed(db, person)
        for tool in visible:
            if tool.domain_id:
                counts[tool.domain_id] = counts.get(tool.domain_id, 0) + 1
    response.headers["ETag"] = etag(revision)
    return {
        "items": [
            _domain_payload(
                db,
                domain,
                settings.time_zone,
                counts.get(domain.id, 0) if include_counts else None,
            )
            for domain in domains
        ],
        "next_cursor": None,
        "total": len(domains),
    }


@router.post("", status_code=201)
def create_domain(
    payload: DomainCreate,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "domains.manage", assignment_id=request.headers.get("X-Assignment-Id")
    )
    name = validate_domain_name(payload.display_name)
    _require_name_free(db, person.org_id, name)
    icon = payload.icon_key.strip() or "layers"
    if not icon.replace("-", "").replace("_", "").isalnum():
        raise invalid("icon_key 只能包含字母、数字、下划线和短横线。")
    max_order = db.scalar(
        select(func.coalesce(func.max(Domain.sort_order), 0)).where(Domain.org_id == person.org_id)
    )
    domain = Domain(
        org_id=person.org_id,
        display_name=name,
        normalized_name=normalize_key(name),
        icon_key=icon,
        sort_order=int(max_order or 0) + 10,
    )
    db.add(domain)
    db.flush()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="domain.created",
        object_type="domain",
        object_id=domain.id,
        object_snapshot={"display_name": name},
        after={"display_name": name, "icon_key": icon},
        request_id=request.state.request_id,
    )
    db.commit()
    revision = _catalog_revision(db, person.org_id)
    response.headers["ETag"] = etag(revision)
    response.headers["Location"] = f"/api/v1/domains/{domain.id}"
    return _domain_payload(db, domain, settings.time_zone)


@router.patch("/{domain_id}")
def update_domain(
    domain_id: str,
    payload: DomainPatch,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "domains.manage", assignment_id=request.headers.get("X-Assignment-Id")
    )
    domain = _require_domain(db, domain_id, person)
    if payload.display_name is None and payload.icon_key is None:
        raise invalid("请至少提供一个可修改字段。")
    require_if_match(request, domain.revision)
    before = {"display_name": domain.display_name, "icon_key": domain.icon_key}
    if payload.display_name is not None:
        name = validate_domain_name(payload.display_name)
        _require_name_free(db, person.org_id, name, exclude_id=domain.id)
        domain.display_name = name
        domain.normalized_name = normalize_key(name)
    if payload.icon_key is not None:
        icon = payload.icon_key.strip()
        if not icon or not icon.replace("-", "").replace("_", "").isalnum():
            raise invalid("icon_key 只能包含字母、数字、下划线和短横线。")
        domain.icon_key = icon
    domain.revision += 1
    domain.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="domain.updated",
        object_type="domain",
        object_id=domain.id,
        before=before,
        after={"display_name": domain.display_name, "icon_key": domain.icon_key},
        request_id=request.state.request_id,
    )
    db.commit()
    payload_out = _domain_payload(db, domain, settings.time_zone)
    return payload_out


@router.put("/order")
def reorder_domains(
    payload: DomainOrder,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "domains.manage", assignment_id=request.headers.get("X-Assignment-Id")
    )
    domains = _active_domains(db, person.org_id)
    current_ids = [row.id for row in domains]
    if sorted(payload.ordered_ids) != sorted(current_ids):
        raise invalid(
            "ordered_ids 必须完整且不重复地包含全部活动领域。",
            [{"path": "ordered_ids", "message": "字段与当前目录不一致"}],
        )
    require_if_match(request, _catalog_revision(db, person.org_id))
    rows = {row.id: row for row in domains}
    for index, domain_id in enumerate(payload.ordered_ids):
        row = rows[domain_id]
        row.sort_order = (index + 1) * 10
        row.revision += 1
        row.updated_at = now_utc()
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="domain.reordered",
        object_type="domain_catalog",
        object_id=person.org_id,
        before={"ordered_ids": current_ids},
        after={"ordered_ids": payload.ordered_ids},
        request_id=request.state.request_id,
    )
    db.commit()
    ordered = _active_domains(db, person.org_id)
    return {
        "items": [_domain_payload(db, row, settings.time_zone) for row in ordered],
        "next_cursor": None,
        "total": len(ordered),
    }


@router.post("/{domain_id}/migration-preview")
def migration_preview(
    domain_id: str,
    payload: MigrationPreview,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "domains.manage", assignment_id=request.headers.get("X-Assignment-Id")
    )
    source = _require_domain(db, domain_id, person)
    target = _require_domain(db, payload.target_domain_id, person)
    if target.id == source.id:
        raise invalid("不能迁移到自身。", [{"path": "target_domain_id", "message": "请选择其他领域"}])
    if target.status != "ACTIVE":
        raise invalid("目标领域已停用。")
    active = _active_domains(db, person.org_id)
    if len(active) <= 1:
        raise conflict("LAST_DOMAIN", "不能停用最后一个领域。")
    tools = list(
        db.scalars(select(Tool).where(Tool.org_id == person.org_id, Tool.domain_id == source.id)).all()
    )
    listed = [tool for tool in tools if tool.status == "LISTED"]
    draft_versions = db.scalar(
        select(func.count(ToolVersion.id))
        .join(Tool, Tool.id == ToolVersion.tool_id)
        .where(
            Tool.org_id == person.org_id,
            Tool.domain_id == source.id,
            ToolVersion.state.in_(("DRAFT", "RETURNED", "PENDING")),
        )
    )
    preview_row = preview.create(
        db,
        settings,
        kind="migration",
        actor=person,
        object_type="domain",
        object_id=source.id,
        revision=source.revision,
        payload={
            "target_domain_id": target.id,
            "listed_tools": len(listed),
            "drafts": int(draft_versions or 0),
            "total_tools": len(tools),
        },
    )
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="domain.migration_previewed",
        object_type="domain",
        object_id=source.id,
        after={"target_domain_id": target.id, "preview_id": preview_row.id},
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "preview_id": preview_row.id,
        "domain_id": source.id,
        "target_domain": {"id": target.id, "display_name": target.display_name},
        "revision": source.revision,
        "expires_at": iso(preview_row.expires_at, settings.time_zone),
        "impact": {
            "published_tools": len(listed),
            "drafts": int(draft_versions or 0),
            "total_tools": len(tools),
            "historical_references": len(tools),
        },
    }


@router.post("/{domain_id}/migrate-and-delete")
def migrate_and_delete(
    domain_id: str,
    payload: MigrateDelete,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_permission(
        db, person, "domains.manage", assignment_id=request.headers.get("X-Assignment-Id")
    )
    source = _require_domain(db, domain_id, person)
    if payload.target_domain_id == source.id:
        raise invalid("不能迁移到自身。")
    target = _require_domain(db, payload.target_domain_id, person)
    if target.status != "ACTIVE":
        raise invalid("目标领域已停用。")
    if len(_active_domains(db, person.org_id)) <= 1:
        raise conflict("LAST_DOMAIN", "不能停用最后一个领域。")
    preview_row = preview.consume(
        db,
        preview_id=payload.preview_id,
        kind="migration",
        actor=person,
        object_id=source.id,
        revision=source.revision,
    )
    if preview_row.payload.get("target_domain_id") != target.id:
        raise ApiError(409, "PREVIEW_INVALID", "预览目标与本次迁移不一致，请重新预览。")
    tools = list(
        db.scalars(select(Tool).where(Tool.org_id == person.org_id, Tool.domain_id == source.id)).all()
    )
    now = now_utc()
    for tool in tools:
        tool.domain_id = target.id
        tool.updated_at = now
    source.status = "INACTIVE"
    source.revision += 1
    source.updated_at = now
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action="domain.migrated",
        object_type="domain",
        object_id=source.id,
        object_snapshot={"display_name": source.display_name},
        before={"domain_id": source.id, "tool_count": len(tools)},
        after={"domain_id": target.id, "tool_count": len(tools)},
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        "domain_id": source.id,
        "target_domain": {"id": target.id, "display_name": target.display_name},
        "migrated_tools": len(tools),
        "catalog_revision": _catalog_revision(db, person.org_id),
        "etag": etag(_catalog_revision(db, person.org_id)),
    }
