"""Approved application ingress and metadata endpoints."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import (
    AUDIENCE_MODES,
    KIND_MANIFEST_FIELDS,
    KIND_MANIFEST_LABELS,
    KINDS,
    KNOWN_PERMISSIONS,
    SCORE_RULE_V1,
    TEMPLATE_CAPABILITY,
    TEMPLATE_COMPONENTS,
    UPLOAD_POLICY_REVISION,
)
from ..deps import get_current_person, get_db, get_settings
from ..errors import ApiError, conflict, forbidden, invalid, not_found
from ..models import (
    Application,
    ApplicationGrant,
    Department,
    Person,
    Tool,
    ToolVersion,
    UsageConflict,
    UsageFact,
)
from ..schemas import UsageEvent, UsageExceptionResolve
from ..security import application_from_key, application_key_from_headers
from ..services import access, audit, delegation, metrics_scope, pagination, score
from ..services.locking import lock_row
from ..services.validation import parse_time
from ..timeutil import iso, now_utc

router = APIRouter(tags=["usage"])


def _application(
    request: Request, db: OrmSession
) -> tuple[Application, list[ApplicationGrant]]:
    key = application_key_from_headers(request.headers)
    application = application_from_key(db, key)
    if application is None:
        raise ApiError(401, "APP_UNAUTHENTICATED", "应用密钥无效或应用已停用。")
    if application.status == "REVOKED":
        raise forbidden("应用已撤销。", "APP_DISABLED")
    if application.status == "PAUSED":
        raise forbidden("应用已暂停。", "APP_DISABLED")
    if application.status != "ACTIVE":
        raise forbidden("应用尚未获得独立批准。", "APPLICATION_NOT_APPROVED")
    now = now_utc()
    if application.valid_to is not None and application.valid_to <= now:
        raise forbidden("应用授权已过期。", "APP_EXPIRED")
    grants = [
        row
        for row in db.scalars(
            select(ApplicationGrant).where(
                ApplicationGrant.org_id == application.org_id,
                ApplicationGrant.app_id == application.id,
                ApplicationGrant.status == "ACTIVE",
            )
        ).all()
        if row.valid_to is None or row.valid_to > now
    ]
    if not any("usage.write" in (grant.scopes or []) for grant in grants):
        raise forbidden("该应用尚未获得有效的使用事件回传授权。", "SCOPE_DENIED")
    return application, grants


def _grant_departments(
    db: OrmSession, app: Application, grant: ApplicationGrant
) -> set[str]:
    return access.audience_departments(
        db,
        grant.audience_mode,
        app.department_id,
        list(grant.audience_department_ids or []),
    )


def _event_fingerprint(
    payload: UsageEvent, occurred_at, effective_person_id: str | None
) -> dict:
    return {
        "tool_id": payload.tool_id,
        "version_id": payload.version_id,
        "type": payload.type,
        "occurred_at": occurred_at.isoformat(),
        "person_id": effective_person_id,
        "execution_id": payload.execution_id,
    }


def _persist_conflict(
    db: OrmSession,
    *,
    application: Application,
    payload: UsageEvent,
    occurred_at,
    effective_person_id: str | None,
    version_id: str | None,
    existing: UsageFact,
    conflict_kind: str,
) -> UsageConflict:
    incoming = _event_fingerprint(payload, occurred_at, effective_person_id)
    stmt = select(UsageConflict).where(
        UsageConflict.org_id == application.org_id,
        UsageConflict.existing_fact_id == existing.id,
        UsageConflict.conflict_kind == conflict_kind,
    ).order_by(UsageConflict.created_at.desc(), UsageConflict.id.desc())
    if conflict_kind == "EXECUTION_CONFLICT":
        stmt = stmt.where(
            UsageConflict.tool_id == payload.tool_id,
            UsageConflict.execution_id == (payload.execution_id or ""),
        )
    else:
        stmt = stmt.where(
            UsageConflict.app_id == application.id,
            UsageConflict.event_id == payload.event_id,
        )
    related_conflicts = list(db.scalars(stmt).all())
    existing_conflict = next(
        (row for row in related_conflicts if row.status == "pending_review"),
        None,
    )
    if existing_conflict is None:
        existing_conflict = next(
            (
                row
                for row in related_conflicts
                if (row.payload or {}).get("incoming") == incoming
                or any(
                    attempt.get("incoming") == incoming
                    for attempt in (row.payload or {}).get("attempts") or []
                    if isinstance(attempt, dict)
                )
            ),
            None,
        )
    if existing_conflict is None:
        existing_conflict = UsageConflict(
            org_id=application.org_id,
            app_id=application.id,
            event_id=payload.event_id,
            execution_id=payload.execution_id or "",
            tool_id=payload.tool_id,
            version_id=version_id,
            person_id=effective_person_id,
            type=payload.type,
            occurred_at=occurred_at,
            existing_fact_id=existing.id,
            conflict_kind=conflict_kind,
            payload={
                "incoming": incoming,
                "existing": existing.payload or {},
            },
            status="pending_review",
        )
        db.add(existing_conflict)
        db.commit()
    elif existing_conflict.status == "pending_review":
        snapshot = dict(existing_conflict.payload or {})
        attempts = list(snapshot.get("attempts") or [])
        attempt = {
            "app_id": application.id,
            "event_id": payload.event_id,
            "incoming": incoming,
        }
        if incoming != snapshot.get("incoming") and attempt not in attempts:
            attempts.append(attempt)
            snapshot["attempts"] = attempts
            existing_conflict.payload = snapshot
        db.commit()
    return existing_conflict


def _same_execution(
    fact: UsageFact,
    *,
    payload: UsageEvent,
    occurred_at,
    effective_person_id: str | None,
    version_id: str | None,
    provider_dept_id: str | None,
    consumer_dept_id: str | None,
) -> bool:
    return (
        fact.type == payload.type
        and fact.person_id == effective_person_id
        and fact.version_id == version_id
        and fact.provider_dept_id == provider_dept_id
        and fact.consumer_dept_id == consumer_dept_id
        and fact.occurred_at == occurred_at
    )


def _raise_execution_conflict(
    db: OrmSession,
    *,
    application: Application,
    payload: UsageEvent,
    occurred_at,
    effective_person_id: str | None,
    version_id: str | None,
    existing: UsageFact,
) -> None:
    conflict_row = _persist_conflict(
        db,
        application=application,
        payload=payload,
        occurred_at=occurred_at,
        effective_person_id=effective_person_id,
        version_id=version_id,
        existing=existing,
        conflict_kind="EXECUTION_CONFLICT",
    )
    raise conflict(
        "EXECUTION_CONFLICT",
        "同一 execution_id 已关联不同的人员、版本、类型或结果，已进入待核查。",
        details={"fact_id": existing.id, "conflict_id": conflict_row.id},
    )


def _raise_event_conflict(
    db: OrmSession,
    *,
    application: Application,
    payload: UsageEvent,
    occurred_at,
    effective_person_id: str | None,
    version_id: str | None,
    existing: UsageFact,
) -> None:
    conflict_row = _persist_conflict(
        db,
        application=application,
        payload=payload,
        occurred_at=occurred_at,
        effective_person_id=effective_person_id,
        version_id=version_id,
        existing=existing,
        conflict_kind="EVENT_CONFLICT",
    )
    raise conflict(
        "EVENT_CONFLICT",
        "同一 event_id 携带了不同的业务内容，已进入待核查。",
        details={"fact_id": existing.id, "conflict_id": conflict_row.id},
    )


@router.post("/usage-events")
def post_usage_event(
    payload: UsageEvent,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    application, grants = _application(request, db)
    occurred_at = parse_time(
        payload.occurred_at, settings.time_zone, "occurred_at", "事件时间"
    )
    if occurred_at is None:
        raise invalid("occurred_at 必须为 RFC 3339 时间。")
    for field_name in ("event_id", "tool_id"):
        if not str(getattr(payload, field_name) or "").strip():
            raise invalid(
                f"{field_name} 不能为空。",
                [{"path": field_name, "message": "必填字段"}],
            )
    if payload.execution_id is not None and not payload.execution_id.strip():
        raise invalid(
            "execution_id 不能为空白。",
            [{"path": "execution_id", "message": "请提供原始执行编号"}],
        )
    if payload.person_id and not payload.person_id.strip():
        raise invalid(
            "person_id 不能为空白。",
            [{"path": "person_id", "message": "请移除空白身份字段"}],
        )
    credentials_present = delegation.has_credentials(request.headers)
    if payload.type == "AUTOMATION_RUN" and credentials_present:
        raise invalid(
            "无人值守运行不应携带委托使用者。",
            [{"path": "person_id", "message": "无人值守事件不关联人员"}],
        )
    delegation_context = None
    if payload.type == "USE_SUCCEEDED":
        if not payload.execution_id or not payload.version_id:
            raise invalid(
                "人工有效使用必须具备可核实的执行编号和版本。",
                [
                    {
                        "path": "execution_id" if not payload.execution_id else "version_id",
                        "message": "缺少必填字段",
                    }
                ],
            )
        delegation_context = delegation.resolve(
            db,
            headers=request.headers,
            app=application,
            grants=grants,
            settings=settings,
            required_scope="usage.write",
        )
        if delegation_context is None:
            raise invalid(
                "人工有效使用必须来自已核准的委托关联。",
                [{"path": "person_id", "message": "缺少委托使用者上下文"}],
            )
    effective_person_id = (
        delegation_context.person.id if delegation_context is not None else None
    )
    if payload.person_id and payload.person_id != effective_person_id:
        raise invalid(
            "人员身份必须来自已核验的委托关联，不能由事件载荷自报。",
            [{"path": "person_id", "message": "请使用委托上下文中的使用者"}],
        )
    fingerprint = _event_fingerprint(payload, occurred_at, effective_person_id)
    existing = db.scalars(
        select(UsageFact).where(
            UsageFact.org_id == application.org_id,
            UsageFact.app_id == application.id,
            UsageFact.event_id == payload.event_id,
        )
    ).first()
    if existing is not None:
        if (existing.payload or {}).get("fingerprint") != fingerprint:
            _raise_event_conflict(
                db,
                application=application,
                payload=payload,
                occurred_at=occurred_at,
                effective_person_id=effective_person_id,
                version_id=payload.version_id,
                existing=existing,
            )
        response.status_code = 200
        return {
            "event_id": payload.event_id,
            "fact_id": existing.id,
            "status": existing.status,
            "duplicate": True,
        }

    tool = db.get(Tool, payload.tool_id)
    if tool is None or tool.org_id != application.org_id:
        raise not_found("工具不存在或不可见。")
    version = None
    if payload.version_id:
        version = db.get(ToolVersion, payload.version_id)
        if version is None or version.tool_id != tool.id or version.state != "APPROVED":
            raise invalid("版本不存在或尚未批准。")
    elif tool.current_version_id:
        version = db.get(ToolVersion, tool.current_version_id)

    person: Person | None = None
    consumer_dept_id: str | None = application.department_id
    unverified_identity = False
    matched_grant: ApplicationGrant | None = None
    if payload.type == "AUTOMATION_RUN":
        allowed_grants = [
            grant
            for grant in grants
            if "usage.write" in (grant.scopes or [])
            and application.department_id in _grant_departments(db, application, grant)
        ]
        if not allowed_grants:
            raise forbidden("应用所属部门不在回传授权范围内。", "OUT_OF_AUDIENCE")
        matched_grant = allowed_grants[0]
    else:
        if delegation_context is None:  # pragma: no cover - guarded above
            raise invalid(
                "人工有效使用必须来自已核准的委托关联。",
                [{"path": "person_id", "message": "缺少委托使用者上下文"}],
            )
        person = delegation_context.person
        user_grants = delegation_context.grants
        membership = access.active_membership(
            db, person.id, occurred_at, application.org_id
        )
        if membership is None:
            unverified_identity = True
            consumer_dept_id = None
        else:
            consumer_dept_id = membership.department_id
            matched_grant = next(
                (
                    grant
                    for grant in user_grants
                    if "usage.write" in (grant.scopes or [])
                    and consumer_dept_id
                    in _grant_departments(db, application, grant)
                ),
                None,
            )
            if matched_grant is None:
                raise forbidden(
                    "委托使用者所属部门不在回传授权范围内。",
                    "OUT_OF_AUDIENCE",
                )
            if not access.department_visible_under(
                db,
                tool.audience_mode,
                tool.owner_dept_id,
                list(tool.audience_department_ids or []),
                consumer_dept_id,
            ) or (
                version is not None
                and not access.department_visible_under(
                    db,
                    version.audience_mode,
                    tool.owner_dept_id,
                    list(version.audience_department_ids or []),
                    consumer_dept_id,
                )
            ):
                raise forbidden("该工具或版本不在使用者的授权范围内。", "OUT_OF_AUDIENCE")
    if payload.type == "AUTOMATION_RUN" and not access.department_visible_under(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        consumer_dept_id,
    ):
        raise forbidden("该工具不在应用授权范围内。", "OUT_OF_AUDIENCE")

    provider_dept_id = score.owner_at(db, tool, occurred_at)
    if payload.execution_id:
        cross = db.scalars(
            select(UsageFact).where(
                UsageFact.org_id == application.org_id,
                UsageFact.tool_id == tool.id,
                UsageFact.execution_id == payload.execution_id,
            )
        ).first()
        if cross is not None:
            version_id = version.id if version else None
            same = _same_execution(
                cross,
                payload=payload,
                occurred_at=occurred_at,
                effective_person_id=effective_person_id,
                version_id=version_id,
                provider_dept_id=provider_dept_id,
                consumer_dept_id=consumer_dept_id,
            )
            if same:
                response.status_code = 200
                return {
                    "event_id": payload.event_id,
                    "fact_id": cross.id,
                    "status": cross.status,
                    "duplicate": True,
                }
            _raise_execution_conflict(
                db,
                application=application,
                payload=payload,
                occurred_at=occurred_at,
                effective_person_id=effective_person_id,
                version_id=version_id,
                existing=cross,
            )

    now = now_utc()
    app_org_id = application.org_id
    app_id = application.id
    version_id = version.id if version else None
    future = occurred_at > now + timedelta(minutes=5)
    delayed = occurred_at < now - timedelta(days=7) or future or unverified_identity
    fact = UsageFact(
        org_id=app_org_id,
        event_id=payload.event_id,
        execution_id=payload.execution_id,
        type=payload.type,
        tool_id=tool.id,
        version_id=version_id,
        person_id=effective_person_id,
        app_id=app_id,
        channel="REST",
        occurred_at=occurred_at,
        provider_dept_id=provider_dept_id,
        consumer_dept_id=consumer_dept_id,
        status="pending_review" if delayed else "accepted",
        provider_path_ids=metrics_scope.department_path(
            db, provider_dept_id
        ),
        consumer_path_ids=metrics_scope.department_path(db, consumer_dept_id),
        payload={
            "fingerprint": fingerprint,
            "delegation": (
                {
                    "mode": "USER",
                    "person_id": effective_person_id,
                    "grant_id": matched_grant.id if matched_grant else None,
                    "delegation_id": (
                        delegation_context.delegation_id
                        if delegation_context is not None
                        else None
                    ),
                    "legacy": (
                        delegation_context.legacy
                        if delegation_context is not None
                        else None
                    ),
                }
                if effective_person_id
                else {"mode": "NONE"}
            ),
        },
    )
    db.add(fact)
    try:
        db.flush()
        if (
            not delayed
            and payload.type == "USE_SUCCEEDED"
            and effective_person_id
            and not score.is_author_or_maintainer(db, tool, effective_person_id, occurred_at)
        ):
            score.award(
                db,
                tool=tool,
                reason="FIRST_USE",
                cause_id=f"first_use:{tool.id}:{effective_person_id}",
                occurred_at=occurred_at,
            )
        db.commit()
    except IntegrityError:
        # Two concurrent deliveries of the same event: the unique constraints
        # decide the winner. The loser returns the winner's result.
        db.rollback()
        existing = db.scalars(
            select(UsageFact).where(
                UsageFact.org_id == app_org_id,
                UsageFact.app_id == app_id,
                UsageFact.event_id == payload.event_id,
            )
        ).first()
        if existing is not None:
            if (existing.payload or {}).get("fingerprint") != fingerprint:
                _raise_event_conflict(
                    db,
                    application=application,
                    payload=payload,
                    occurred_at=occurred_at,
                    effective_person_id=effective_person_id,
                    version_id=version_id,
                    existing=existing,
                )
            response.status_code = 200
            return {
                "event_id": payload.event_id,
                "fact_id": existing.id,
                "status": existing.status,
                "duplicate": True,
            }
        cross = db.scalars(
            select(UsageFact).where(
                UsageFact.org_id == app_org_id,
                UsageFact.tool_id == tool.id,
                UsageFact.execution_id == payload.execution_id,
            )
        ).first()
        if cross is not None:
            same = _same_execution(
                cross,
                payload=payload,
                occurred_at=occurred_at,
                effective_person_id=effective_person_id,
                version_id=version_id,
                provider_dept_id=provider_dept_id,
                consumer_dept_id=consumer_dept_id,
            )
            if not same:
                _raise_execution_conflict(
                    db,
                    application=application,
                    payload=payload,
                    occurred_at=occurred_at,
                    effective_person_id=effective_person_id,
                    version_id=version_id,
                    existing=cross,
                )
            response.status_code = 200
            return {
                "event_id": payload.event_id,
                "fact_id": cross.id,
                "status": cross.status,
                "duplicate": True,
            }
        raise
    response.status_code = 202 if delayed else 201
    return {
        "event_id": payload.event_id,
        "fact_id": fact.id,
        "status": fact.status,
        "duplicate": False,
    }


def _exception_reason(fact: UsageFact) -> str:
    delta = fact.received_at - fact.occurred_at
    if delta.total_seconds() < -300:
        return "事件时间超出允许时钟偏差"
    if delta.total_seconds() > 7 * 86400:
        return "事件回传超过 7 天受理窗口"
    if fact.type == "USE_SUCCEEDED" and not fact.person_id:
        return "缺少可验证的使用者身份"
    if fact.consumer_dept_id is None:
        return "无法确认事件时点的有效主属"
    return "需要人工核查"


def _exception_payload(fact: UsageFact, tz: str) -> dict:
    return {
        "id": fact.id,
        "event_id": fact.event_id,
        "execution_id": fact.execution_id,
        "tool_id": fact.tool_id,
        "version_id": fact.version_id,
        "person_id": fact.person_id,
        "app_id": fact.app_id,
        "channel": fact.channel,
        "type": fact.type,
        "occurred_at": iso(fact.occurred_at, tz),
        "received_at": iso(fact.received_at, tz),
        "provider_dept_id": fact.provider_dept_id,
        "consumer_dept_id": fact.consumer_dept_id,
        "status": fact.status,
        "source_ref": fact.source_ref,
        "reason": _exception_reason(fact),
    }


def _conflict_reason(row: UsageConflict) -> str:
    if row.conflict_kind == "EVENT_CONFLICT":
        return "同一 event_id 携带了不同的业务内容"
    if (row.payload or {}).get("legacy"):
        return "历史数据中同一执行编号存在多条不同类型的事实，需核对原事件与账本"
    return "同一执行编号出现不同的人员、版本、类型、时间或回传结果"


def _conflict_payload(row: UsageConflict, tz: str) -> dict:
    snapshot = row.payload or {}
    return {
        "id": row.id,
        "kind": row.conflict_kind,
        "conflict_kind": row.conflict_kind,
        "event_id": row.event_id,
        "execution_id": row.execution_id,
        "tool_id": row.tool_id,
        "version_id": row.version_id,
        "person_id": row.person_id,
        "app_id": row.app_id,
        "type": row.type,
        "occurred_at": iso(row.occurred_at, tz),
        "existing_fact_id": row.existing_fact_id,
        "status": row.status,
        "reason": _conflict_reason(row),
        "resolution": snapshot.get("resolution"),
        "resolved_by": row.resolved_by,
        "resolved_at": iso(row.resolved_at, tz),
        "resolution_reason": row.resolution_reason,
        "created_at": iso(row.created_at, tz),
    }


def _fact_in_scope(
    fact: UsageFact | None,
    *,
    assignment,
    scope: set[str],
) -> bool:
    if assignment.scope_kind == "ROOT":
        return True
    if fact is None or not scope:
        return False
    involved = {fact.provider_dept_id, fact.consumer_dept_id} - {None}
    return bool(involved & scope)


def _conflict_in_scope(
    db: OrmSession,
    conflict: UsageConflict,
    *,
    assignment,
    scope: set[str],
) -> bool:
    if assignment.scope_kind == "ROOT":
        return True
    fact = db.get(UsageFact, conflict.existing_fact_id)
    if fact is not None:
        return _fact_in_scope(fact, assignment=assignment, scope=scope)
    if not scope:
        return False
    tool = db.get(Tool, conflict.tool_id)
    return tool is not None and tool.owner_dept_id in scope


@router.get("/usage-exceptions")
def list_usage_exceptions(
    request: Request,
    state: str = "pending_review",
    cursor: str | None = None,
    limit: int | None = 20,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_any_permission(
        db,
        person,
        ("ops.department", "ops.platform", "audit.read"),
        assignment_id=request.headers.get("X-Assignment-Id"),
    )
    wanted_state = (
        state.lower() if state and state.lower() != "all" else None
    )
    stmt = select(UsageFact).where(UsageFact.org_id == person.org_id)
    if wanted_state:
        stmt = stmt.where(UsageFact.status == wanted_state)
    scope = access.assignment_scope_departments(db, assignment)
    if assignment.scope_kind != "ROOT":
        if not scope:
            return {
                "items": [],
                "next_cursor": None,
                "total": 0,
                "conflicts": [],
                "conflict_total": 0,
                "pending_conflict_total": 0,
                "pending_fact_total": 0,
                "pending_total": 0,
            }
        stmt = stmt.where(
            or_(
                UsageFact.provider_dept_id.in_(scope),
                UsageFact.consumer_dept_id.in_(scope),
            )
        )
    rows = list(
        db.scalars(
            stmt.order_by(UsageFact.occurred_at.desc(), UsageFact.id.desc())
        ).all()
    )
    fp = pagination.fingerprint(
        kind="usage.exceptions",
        person=person.id,
        assignment=assignment.id,
        state=state,
    )
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    conflict_stmt = select(UsageConflict).where(
        UsageConflict.org_id == person.org_id,
    )
    conflicts = list(
        db.scalars(
            conflict_stmt.order_by(
                UsageConflict.created_at.desc(), UsageConflict.id.desc()
            )
        ).all()
    )
    visible_conflicts = [
        row
        for row in conflicts
        if _conflict_in_scope(
            db, row, assignment=assignment, scope=scope
        )
    ]
    conflict_rows = [
        _conflict_payload(row, settings.time_zone)
        for row in visible_conflicts
        if wanted_state is None or row.status == wanted_state
    ]
    pending_conflict_total = sum(
        1 for row in visible_conflicts if row.status == "pending_review"
    )
    pending_fact_stmt = select(func.count()).select_from(UsageFact).where(
        UsageFact.org_id == person.org_id,
        UsageFact.status == "pending_review",
    )
    if assignment.scope_kind != "ROOT":
        pending_fact_stmt = pending_fact_stmt.where(
            or_(
                UsageFact.provider_dept_id.in_(scope),
                UsageFact.consumer_dept_id.in_(scope),
            )
        )
    pending_fact_total = int(db.scalar(pending_fact_stmt) or 0)
    return {
        "items": [_exception_payload(row, settings.time_zone) for row in window],
        "next_cursor": next_cursor,
        "total": len(rows),
        "conflicts": conflict_rows,
        "conflict_total": len(conflict_rows),
        "pending_conflict_total": pending_conflict_total,
        "pending_fact_total": pending_fact_total,
        "pending_total": pending_conflict_total + pending_fact_total,
    }


@router.post("/usage-exceptions/{fact_id}/resolve")
def resolve_usage_exception(
    fact_id: str,
    payload: UsageExceptionResolve,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    assignment = access.require_any_permission(
        db,
        person,
        ("ops.department", "ops.platform", "audit.read"),
        assignment_id=request.headers.get("X-Assignment-Id"),
    )
    fact = lock_row(db, UsageFact, fact_id)
    scope = access.assignment_scope_departments(db, assignment)
    if fact is None:
        conflict_row = lock_row(db, UsageConflict, fact_id)
        if conflict_row is None or conflict_row.org_id != person.org_id:
            raise not_found("待核查记录不存在。")
        if not _conflict_in_scope(
            db, conflict_row, assignment=assignment, scope=scope
        ):
            raise forbidden("该冲突记录不在当前任职范围内。", "OUT_OF_SCOPE")
        if conflict_row.status != "pending_review":
            raise conflict(
                "USAGE_CONFLICT_RESOLVED", "该冲突记录已不在待核查状态。"
            )
        reason = (payload.reason or "").strip()
        if payload.action == "reject" and not reason:
            raise invalid(
                "拒绝核查记录时必须填写原因。",
                [{"path": "reason", "message": "请填写原因"}],
            )
        now = now_utc()
        conflict_row.status = (
            "accepted" if payload.action == "accept" else "rejected"
        )
        conflict_row.resolved_by = person.id
        conflict_row.resolved_at = now
        conflict_row.resolution_reason = reason or None
        snapshot = dict(conflict_row.payload or {})
        duplicate_fact_id = snapshot.get("duplicate_fact_id")
        duplicate_fact: UsageFact | None = None
        duplicate_before: str | None = None
        if duplicate_fact_id:
            duplicate_fact = lock_row(db, UsageFact, str(duplicate_fact_id))
            if (
                duplicate_fact is None
                or duplicate_fact.org_id != conflict_row.org_id
            ):
                raise conflict(
                    "USAGE_TARGET_MISSING",
                    "历史冲突指向的重复事实不存在，不能完成核查。",
                )
            if duplicate_fact.status not in {"pending_review", "rejected"}:
                raise conflict(
                    "USAGE_FACT_RESOLVED",
                    "历史冲突指向的重复事实已处理，请刷新后核对。",
                )
            duplicate_before = duplicate_fact.status
            duplicate_fact.status = "rejected"
            duplicate_payload = dict(duplicate_fact.payload or {})
            duplicate_payload["legacy_resolution"] = {
                "conflict_id": conflict_row.id,
                "canonical_fact_id": conflict_row.existing_fact_id,
                "decision": payload.action,
                "resolved_by": person.id,
                "resolved_at": iso(now, settings.time_zone),
                "reason": reason or None,
            }
            duplicate_fact.payload = duplicate_payload
        snapshot["resolution"] = {
            "action": payload.action,
            "decision": (
                "existing_fact_canonical"
                if payload.action == "accept"
                else "dismissed"
            ),
            "reason": reason or None,
            "resolved_by": person.id,
            "resolved_at": iso(now, settings.time_zone),
            "assignment_id": assignment.id,
            "existing_fact_id": conflict_row.existing_fact_id,
        }
        if duplicate_fact is not None:
            snapshot["legacy_resolution"] = {
                "duplicate_fact_id": duplicate_fact.id,
                "status": "rejected",
                "canonical_fact_id": conflict_row.existing_fact_id,
            }
        conflict_row.payload = snapshot
        if duplicate_fact is not None and duplicate_before == "pending_review":
            audit.record(
                db,
                actor=person,
                assignment=assignment,
                action="usage.legacy_duplicate_rejected",
                object_type="usage_fact",
                object_id=duplicate_fact.id,
                object_snapshot={
                    "tool_id": duplicate_fact.tool_id,
                    "execution_id": snapshot.get("original_execution_id"),
                    "canonical_fact_id": conflict_row.existing_fact_id,
                    "conflict_id": conflict_row.id,
                },
                before={"status": "pending_review"},
                after={
                    "status": "rejected",
                    "scored": False,
                    "canonical_fact_id": conflict_row.existing_fact_id,
                },
                reason=reason or None,
                request_id=request.state.request_id,
            )
        audit.record(
            db,
            actor=person,
            assignment=assignment,
            action=f"usage.conflict_{payload.action}ed",
            object_type="usage_conflict",
            object_id=conflict_row.id,
            object_snapshot={
                "tool_id": conflict_row.tool_id,
                "execution_id": conflict_row.execution_id,
                "conflict_kind": conflict_row.conflict_kind,
                "existing_fact_id": conflict_row.existing_fact_id,
            },
            before={"status": "pending_review"},
            after={
                "status": conflict_row.status,
                "scored": False,
                "existing_fact_id": conflict_row.existing_fact_id,
                "duplicate_fact_id": (
                    duplicate_fact.id if duplicate_fact is not None else None
                ),
                "duplicate_fact_status": (
                    duplicate_fact.status if duplicate_fact is not None else None
                ),
            },
            reason=reason or None,
            request_id=request.state.request_id,
        )
        db.commit()
        return {
            **_conflict_payload(conflict_row, settings.time_zone),
            "scored": False,
            "duplicate_fact_id": (
                duplicate_fact.id if duplicate_fact is not None else None
            ),
            "duplicate_fact_status": (
                duplicate_fact.status if duplicate_fact is not None else None
            ),
            "resolved_at": iso(now, settings.time_zone),
            "resolved_by": person.id,
        }
    if fact.org_id != person.org_id:
        raise not_found("使用事实不存在。")
    if assignment.scope_kind != "ROOT":
        if not _fact_in_scope(fact, assignment=assignment, scope=scope):
            raise forbidden("该使用事实不在当前任职范围内。", "OUT_OF_SCOPE")
    if fact.status != "pending_review":
        raise conflict("USAGE_FACT_RESOLVED", "该使用事实已不在待核查状态。")
    pending_legacy = next(
        (
            row
            for row in db.scalars(
                select(UsageConflict).where(
                    UsageConflict.org_id == person.org_id,
                    UsageConflict.status == "pending_review",
                )
            ).all()
            if (row.payload or {}).get("duplicate_fact_id") == fact.id
        ),
        None,
    )
    if pending_legacy is not None:
        raise conflict(
            "USAGE_CONFLICT_PENDING",
            "该历史重复事实需通过对应执行冲突记录统一核查。",
            details={"conflict_id": pending_legacy.id},
        )
    reason = (payload.reason or "").strip()
    now = now_utc()
    scored = False
    if payload.action == "reject":
        if not reason:
            raise invalid(
                "拒绝核查记录时必须填写原因。",
                [{"path": "reason", "message": "请填写原因"}],
            )
        fact.status = "rejected"
    else:
        tool = db.get(Tool, fact.tool_id)
        if tool is None or tool.org_id != person.org_id:
            raise conflict("USAGE_TARGET_MISSING", "关联工具不存在，不能接受该记录。")
        version = db.get(ToolVersion, fact.version_id) if fact.version_id else None
        if version is not None and (version.tool_id != tool.id or version.state != "APPROVED"):
            raise conflict("USAGE_TARGET_MISSING", "关联版本不存在或未批准。")
        consumer_dept_id = fact.consumer_dept_id
        if fact.person_id:
            subject = db.get(Person, fact.person_id)
            if subject is None or subject.org_id != fact.org_id:
                raise conflict("UNVERIFIED_IDENTITY", "无法验证使用者的组织身份。")
            membership = access.active_membership(
                db, subject.id, fact.occurred_at, fact.org_id
            )
            if membership is None:
                raise conflict(
                    "UNVERIFIED_IDENTITY",
                    "无法确认使用者在事件时点的有效主属，不能直接计入使用。",
                )
            consumer_dept_id = membership.department_id
        if fact.type == "USE_SUCCEEDED" and consumer_dept_id is not None:
            if not access.department_visible_under(
                db,
                tool.audience_mode,
                tool.owner_dept_id,
                list(tool.audience_department_ids or []),
                consumer_dept_id,
            ):
                raise conflict("OUT_OF_AUDIENCE", "事件时点的使用者不在工具共享范围内。")
            if version is not None and not access.department_visible_under(
                db,
                version.audience_mode,
                tool.owner_dept_id,
                list(version.audience_department_ids or []),
                consumer_dept_id,
            ):
                raise conflict("OUT_OF_AUDIENCE", "事件时点的使用者不在版本共享范围内。")
        provider_dept_id = score.owner_at(db, tool, fact.occurred_at)
        fact.provider_dept_id = provider_dept_id
        fact.consumer_dept_id = consumer_dept_id
        fact.provider_path_ids = metrics_scope.department_path(db, provider_dept_id)
        fact.consumer_path_ids = metrics_scope.department_path(db, consumer_dept_id)
        fact.status = "accepted"
        if (
            fact.type == "USE_SUCCEEDED"
            and fact.person_id
            and not score.is_author_or_maintainer(db, tool, fact.person_id, fact.occurred_at)
        ):
            score.award(
                db,
                tool=tool,
                reason="FIRST_USE",
                cause_id=f"first_use:{tool.id}:{fact.person_id}",
                occurred_at=fact.occurred_at,
            )
            scored = True
    audit.record(
        db,
        actor=person,
        assignment=assignment,
        action=f"usage.fact_{payload.action}ed",
        object_type="usage_fact",
        object_id=fact.id,
        object_snapshot={
            "tool_id": fact.tool_id,
            "version_id": fact.version_id,
            "person_id": fact.person_id,
            "type": fact.type,
        },
        before={"status": "pending_review"},
        after={"status": fact.status, "scored": scored},
        reason=reason or None,
        request_id=request.state.request_id,
    )
    db.commit()
    return {
        **_exception_payload(fact, settings.time_zone),
        "scored": scored,
        "resolved_at": iso(now, settings.time_zone),
        "resolved_by": person.id,
    }


@router.get("/score-rules/{version}")
def get_score_rule(
    version: str,
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    if version != SCORE_RULE_V1["version"]:
        raise not_found("该积分规则版本不存在。")
    return {
        "version": SCORE_RULE_V1["version"],
        "effective_from": SCORE_RULE_V1["effective_from"],
        "items": SCORE_RULE_V1["items"],
        "text": SCORE_RULE_V1["text"],
        "time_zone": settings.time_zone,
    }


@router.get("/meta")
def get_meta(
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    return {
        "kinds": list(KINDS),
        "audience_modes": list(AUDIENCE_MODES),
        "manifest_fields": {key: list(value) for key, value in KIND_MANIFEST_FIELDS.items()},
        "manifest_labels": KIND_MANIFEST_LABELS,
        "templates": {
            key: {
                "capability": TEMPLATE_CAPABILITY[key],
                "components": list(TEMPLATE_COMPONENTS[key]),
            }
            for key in TEMPLATE_COMPONENTS
        },
        "permissions": list(KNOWN_PERMISSIONS),
        "limits": {
            "tool_name_max": 60,
            "tool_summary_max": 200,
            "tool_instructions_max": 5000,
            "tags_max": 5,
            "tag_length_max": 20,
            "role_name_max": 40,
            "domain_name_max": 16,
            "department_name_max": 40,
        },
        "upload_policy": {
            "max_bytes": settings.max_upload_bytes,
            "extensions": list(settings.allowed_extensions),
            "policy_revision": UPLOAD_POLICY_REVISION,
        },
        "score_rule_version": settings.score_rule_version,
        "low_sample_threshold": settings.low_sample_threshold,
        "download_ttl_seconds": settings.download_ttl_seconds,
        "preview_ttl_seconds": settings.preview_ttl_seconds,
        "time_zone": settings.time_zone,
        "server_time": iso(now_utc(), settings.time_zone),
    }
