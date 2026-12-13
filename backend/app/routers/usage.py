"""Approved application ingress and metadata endpoints."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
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
from ..models import Application, Person, Tool, ToolVersion, UsageFact
from ..schemas import UsageEvent
from ..security import application_from_key
from ..services import access, score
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
    if "usage.write" not in (application.scopes or []):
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
    fingerprint = {
        "tool_id": payload.tool_id,
        "version_id": payload.version_id,
        "type": payload.type,
        "occurred_at": occurred_at.isoformat(),
        "person_id": payload.person_id,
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
    if payload.type == "USE_SUCCEEDED" and not payload.person_id:
        raise invalid("人工有效使用必须关联可验证的使用者。")
    version = None
    if payload.version_id:
        version = db.get(ToolVersion, payload.version_id)
        if version is None or version.tool_id != tool.id or version.state != "APPROVED":
            raise invalid("版本不存在或尚未批准。")
    elif tool.current_version_id:
        version = db.get(ToolVersion, tool.current_version_id)

    person: Person | None = None
    if payload.person_id:
        person = db.get(Person, payload.person_id)
        if person is None or person.org_id != application.org_id:
            raise invalid("使用者不存在。")
        if person.status != "ACTIVE":
            raise invalid("使用者账号不可用。")
        membership = access.active_membership(db, person.id, occurred_at, application.org_id)
        if membership is None:
            raise invalid("无法确认使用者在该事件时点的有效主属。")
        consumer_dept_id = membership.department_id
    else:
        consumer_dept_id = application.department_id

    if not access.department_visible_under(
        db,
        tool.audience_mode,
        tool.owner_dept_id,
        list(tool.audience_department_ids or []),
        consumer_dept_id,
    ):
        raise forbidden("该工具不在使用者的授权范围内。", "OUT_OF_AUDIENCE")
    if version is not None and not access.department_visible_under(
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
                cross.person_id == payload.person_id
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
    if occurred_at > now + timedelta(minutes=5):
        raise invalid("occurred_at 超出允许的时钟偏差。")
    delayed = occurred_at < now - timedelta(days=7)
    fact = UsageFact(
        org_id=application.org_id,
        event_id=payload.event_id,
        execution_id=payload.execution_id,
        type=payload.type,
        tool_id=tool.id,
        version_id=version.id if version else None,
        person_id=payload.person_id,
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
            and payload.person_id
            and not score.is_author_or_maintainer(db, tool, payload.person_id, occurred_at)
        ):
            score.award(
                db,
                tool=tool,
                reason="FIRST_USE",
                cause_id=f"first_use:{tool.id}:{payload.person_id}",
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
                cross.person_id == payload.person_id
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
