"""Approved application ingress and metadata endpoints."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import or_, select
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
from ..models import Application, ApplicationGrant, Person, Tool, ToolVersion, UsageFact
from ..schemas import UsageEvent, UsageExceptionResolve
from ..security import application_from_key
from ..services import access, audit, pagination, score
from ..services.locking import lock_row
from ..services.validation import parse_time
from ..timeutil import iso, now_utc

router = APIRouter(tags=["usage"])


def _application(request: Request, db: OrmSession) -> Application:
    key = request.headers.get("X-App-Key")
    if not key:
        authorization = request.headers.get("Authorization", "")
        if authorization.lower().startswith("bearer "):
            key = authorization[7:].strip()
    application = application_from_key(db, key)
    if application is None:
        raise ApiError(401, "APP_UNAUTHENTICATED", "应用密钥无效或应用已停用。")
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
    if not any(
        "usage.write" in (grant.scopes or []) for grant in grants
    ):
        raise forbidden("该应用尚未获得有效的使用事件回传授权。", "SCOPE_DENIED")
    return application


@router.post("/usage-events")
def post_usage_event(
    payload: UsageEvent,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    application = _application(request, db)
    present = (application.scopes or [])
    if "usage.write" not in present:
        raise forbidden("该应用未获准回传使用事件。", "SCOPE_DENIED")

    existing = db.scalars(
        select(UsageFact).where(
            UsageFact.org_id == application.org_id,
            UsageFact.app_id == application.id,
            UsageFact.event_id == payload.event_id,
        )
    ).first()
    occurred_at = parse_time(
        payload.occurred_at, settings.time_zone, "occurred_at", "事件时间"
    )
    if occurred_at is None:
        raise invalid("occurred_at 必须为 RFC 3339 时间。")
    delegated_header = request.headers.get("X-Delegated-Person")
    if payload.person_id and delegated_header and payload.person_id != delegated_header:
        raise invalid("委托用户与事件使用者不一致。", [{"path": "person_id", "message": "请使用委托上下文中的使用者"}])
    effective_person_id = payload.person_id or delegated_header
    fingerprint = {
        "tool_id": payload.tool_id,
        "version_id": payload.version_id,
        "type": payload.type,
        "occurred_at": occurred_at.isoformat(),
        "person_id": effective_person_id,
        "execution_id": payload.execution_id,
    }
    if existing is not None:
        if (existing.payload or {}).get("fingerprint") != fingerprint:
            raise conflict(
                "EVENT_CONFLICT",
                "同一 event_id 携带了不同的业务内容。",
                details={"fact_id": existing.id},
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
    unverified_identity = False
    if effective_person_id:
        person = db.get(Person, effective_person_id)
        if person is None or person.org_id != application.org_id:
            raise invalid("使用者不存在。")
        if person.status != "ACTIVE":
            unverified_identity = True
            consumer_dept_id = None
        else:
            membership = access.active_membership(db, person.id, occurred_at, application.org_id)
            if membership is None:
                # Cannot prove the historical primary department; hold for
                # review instead of backfilling current values or scoring.
                unverified_identity = True
                consumer_dept_id = None
            else:
                consumer_dept_id = membership.department_id
    else:
        consumer_dept_id = application.department_id
    if payload.type == "USE_SUCCEEDED" and not effective_person_id:
        raise invalid("人工有效使用必须关联可验证的使用者。")

    if consumer_dept_id is not None and not access.department_visible_under(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        consumer_dept_id,
    ):
        raise forbidden("该工具不在使用者的授权范围内。", "OUT_OF_AUDIENCE")
    if consumer_dept_id is not None and version is not None and not access.department_visible_under(
        db,
        version.audience_mode,
        tool.owner_dept_id,
        list(version.audience_department_ids or []),
        consumer_dept_id,
    ):
        raise forbidden("该版本不在使用者的授权范围内。", "OUT_OF_AUDIENCE")

    if payload.execution_id:
        cross = db.scalars(
            select(UsageFact).where(
                UsageFact.org_id == application.org_id,
                UsageFact.tool_id == tool.id,
                UsageFact.execution_id == payload.execution_id,
                UsageFact.type == payload.type,
            )
        ).first()
        if cross is not None:
            same = (
                cross.person_id == effective_person_id
                and cross.version_id == (version.id if version else None)
                and cross.status == "accepted"
            )
            if same:
                response.status_code = 200
                return {
                    "event_id": payload.event_id,
                    "fact_id": cross.id,
                    "status": cross.status,
                    "duplicate": True,
                }
            raise conflict(
                "EXECUTION_CONFLICT",
                "同一 execution_id 已关联不同的人员、版本或结果，已转入待核查。",
                details={"fact_id": cross.id},
            )

    now = now_utc()
    future = occurred_at > now + timedelta(minutes=5)
    delayed = occurred_at < now - timedelta(days=7) or future or unverified_identity
    fact = UsageFact(
        org_id=application.org_id,
        event_id=payload.event_id,
        execution_id=payload.execution_id,
        type=payload.type,
        tool_id=tool.id,
        version_id=version.id if version else None,
        person_id=effective_person_id,
        app_id=application.id,
        channel="REST",
        occurred_at=occurred_at,
        provider_dept_id=score.owner_at(db, tool, occurred_at),
        consumer_dept_id=consumer_dept_id,
        status="pending_review" if delayed else "accepted",
        payload={"fingerprint": fingerprint},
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
                UsageFact.org_id == application.org_id,
                UsageFact.app_id == application.id,
                UsageFact.event_id == payload.event_id,
            )
        ).first()
        if existing is not None:
            if (existing.payload or {}).get("fingerprint") != fingerprint:
                raise conflict(
                    "EVENT_CONFLICT",
                    "同一 event_id 携带了不同的业务内容。",
                    details={"fact_id": existing.id},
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
                UsageFact.org_id == application.org_id,
                UsageFact.tool_id == tool.id,
                UsageFact.execution_id == payload.execution_id,
                UsageFact.type == payload.type,
            )
        ).first()
        if cross is not None:
            same = (
                cross.person_id == effective_person_id
                and cross.version_id == (version.id if version else None)
            )
            if not same:
                raise conflict(
                    "EXECUTION_CONFLICT",
                    "同一 execution_id 已关联不同的人员、版本或结果，已转入待核查。",
                    details={"fact_id": cross.id},
                )
            response.status_code = 202 if cross.status == "pending_review" else 200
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
    stmt = select(UsageFact).where(UsageFact.org_id == person.org_id)
    if state and state.lower() != "all":
        stmt = stmt.where(UsageFact.status == state.lower())
    scope = access.assignment_scope_departments(db, assignment)
    if assignment.scope_kind != "ROOT":
        if not scope:
            return {"items": [], "next_cursor": None, "total": 0}
        stmt = stmt.where(
            or_(
                UsageFact.provider_dept_id.in_(scope),
                UsageFact.consumer_dept_id.in_(scope),
                UsageFact.consumer_dept_id.is_(None),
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
    return {
        "items": [_exception_payload(row, settings.time_zone) for row in window],
        "next_cursor": next_cursor,
        "total": len(rows),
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
    if fact is None or fact.org_id != person.org_id:
        raise not_found("使用事实不存在。")
    scope = access.assignment_scope_departments(db, assignment)
    if assignment.scope_kind != "ROOT":
        involved = {fact.provider_dept_id, fact.consumer_dept_id} & scope
        if not involved and fact.consumer_dept_id is not None:
            raise forbidden("该使用事实不在当前任职范围内。", "OUT_OF_SCOPE")
    if fact.status != "pending_review":
        raise conflict("USAGE_FACT_RESOLVED", "该使用事实已不在待核查状态。")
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
