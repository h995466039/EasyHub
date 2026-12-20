"""Verifiable user delegation credentials for approved applications."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..errors import ApiError, forbidden
from ..ids import new_token
from ..models import (
    Application,
    ApplicationDelegation,
    ApplicationGrant,
    Department,
    Person,
)
from ..security import hash_token
from ..timeutil import now_utc
from . import access


@dataclass(frozen=True)
class DelegationContext:
    person: Person
    department: Department
    grants: list[ApplicationGrant]
    delegation_id: str | None
    legacy: bool = False


def has_credentials(headers) -> bool:
    return bool(
        (headers.get("X-Delegation-Token") or "").strip()
        or (headers.get("X-Delegated-Person") or "").strip()
    )


def _expiry(
    moment: datetime,
    app: Application,
    grant: ApplicationGrant,
    settings: Settings,
) -> datetime:
    limits = [moment + timedelta(seconds=settings.delegation_token_ttl_seconds)]
    if app.valid_to is not None:
        limits.append(app.valid_to)
    if grant.valid_to is not None:
        limits.append(grant.valid_to)
    return min(limits)


def _active_person_department(
    db: OrmSession,
    app: Application,
    person_id: str,
) -> tuple[Person, Department]:
    person = db.get(Person, person_id)
    if person is None or person.org_id != app.org_id or person.status != "ACTIVE":
        raise forbidden("委托使用者不存在或已停用。", "DELEGATE_INACTIVE")
    membership = access.active_membership(db, person.id, None, app.org_id)
    if membership is None:
        raise forbidden("委托使用者没有有效主属。", "DELEGATE_INACTIVE")
    department = db.get(Department, membership.department_id)
    if department is None or department.status != "ACTIVE":
        raise forbidden("委托使用者所属部门已停用。", "DELEGATE_INACTIVE")
    return person, department


def issue_token(
    db: OrmSession,
    *,
    app: Application,
    person: Person,
    grant: ApplicationGrant,
    settings: Settings,
) -> tuple[str, ApplicationDelegation]:
    moment = now_utc()
    if app.status != "ACTIVE":
        raise forbidden("应用当前未生效，不能签发委托凭证。", "APP_NOT_ACTIVE")
    if app.valid_to is not None and app.valid_to <= moment:
        raise forbidden("应用授权已过期。", "APP_EXPIRED")
    if (
        grant.app_id != app.id
        or grant.org_id != app.org_id
        or grant.status != "ACTIVE"
        or (grant.valid_to is not None and grant.valid_to <= moment)
    ):
        raise forbidden("当前授权已失效，不能签发委托凭证。", "GRANT_INACTIVE")
    if (grant.delegation_mode or "NONE") != "USER":
        raise forbidden("当前授权未开启个人委托。", "DELEGATION_NOT_ALLOWED")
    active_person, department = _active_person_department(db, app, person.id)
    audience = access.audience_departments(
        db,
        grant.audience_mode,
        app.department_id,
        list(grant.audience_department_ids or []),
    )
    if department.id not in audience:
        raise forbidden(
            "当前任职部门不在这份授权的受众范围内。",
            "OUT_OF_AUDIENCE",
        )
    # Bearer credentials must have enough entropy to resist offline guessing;
    # only the SHA-256 digest is persisted.
    token = "ehd_" + new_token()
    row = ApplicationDelegation(
        org_id=app.org_id,
        app_id=app.id,
        person_id=active_person.id,
        grant_id=grant.id,
        token_hash=hash_token(token),
        expires_at=_expiry(moment, app, grant, settings),
    )
    db.add(row)
    db.flush()
    return token, row


def _grants_for_department(
    db: OrmSession,
    app: Application,
    grants: list[ApplicationGrant],
    department_id: str,
    *,
    required_scope: str | None,
) -> list[ApplicationGrant]:
    eligible = [
        grant
        for grant in grants
        if (grant.delegation_mode or "NONE") == "USER"
        and department_id
        in access.audience_departments(
            db,
            grant.audience_mode,
            app.department_id,
            list(grant.audience_department_ids or []),
        )
    ]
    if required_scope is not None:
        eligible = [
            grant
            for grant in eligible
            if required_scope in (grant.scopes or [])
        ]
    return eligible


def resolve(
    db: OrmSession,
    *,
    headers,
    app: Application,
    grants: list[ApplicationGrant],
    settings: Settings,
    required_scope: str | None = None,
) -> DelegationContext | None:
    token = (headers.get("X-Delegation-Token") or "").strip()
    legacy_person_id = (headers.get("X-Delegated-Person") or "").strip() or None
    if not token and not legacy_person_id:
        return None
    if token:
        row = db.scalars(
            select(ApplicationDelegation).where(
                ApplicationDelegation.org_id == app.org_id,
                ApplicationDelegation.app_id == app.id,
                ApplicationDelegation.token_hash == hash_token(token),
            )
        ).first()
        if row is None:
            raise forbidden("委托凭证无效。", "DELEGATION_INVALID")
        if legacy_person_id and legacy_person_id != row.person_id:
            raise forbidden("委托凭证中的使用者与请求不一致。", "DELEGATE_MISMATCH")
        moment = now_utc()
        if row.revoked_at is not None or row.expires_at <= moment:
            raise forbidden("委托凭证已过期或被撤销。", "DELEGATION_EXPIRED")
        person, department = _active_person_department(db, app, row.person_id)
        grant = next(
            (
                item
                for item in grants
                if item.id == row.grant_id
                and (item.delegation_mode or "NONE") == "USER"
                and item.status == "ACTIVE"
                and (item.valid_to is None or item.valid_to > moment)
            ),
            None,
        )
        if grant is None:
            raise forbidden("委托凭证绑定的授权已失效。", "DELEGATION_GRANT_INVALID")
        if required_scope is not None and required_scope not in (grant.scopes or []):
            raise forbidden(
                "委托凭证绑定的授权不包含此操作。",
                "OUT_OF_AUDIENCE",
            )
        audience = access.audience_departments(
            db,
            grant.audience_mode,
            app.department_id,
            list(grant.audience_department_ids or []),
        )
        if department.id not in audience:
            raise forbidden(
                "委托使用者不在授权受众范围内。",
                "OUT_OF_AUDIENCE",
            )
        return DelegationContext(
            person=person,
            department=department,
            grants=[grant],
            delegation_id=row.id,
        )

    if not settings.dev_mode:
        raise forbidden(
            "正式环境必须使用用户签发的 X-Delegation-Token。",
            "DELEGATION_TOKEN_REQUIRED",
        )
    person, department = _active_person_department(db, app, legacy_person_id or "")
    eligible = _grants_for_department(
        db,
        app,
        grants,
        department.id,
        required_scope=required_scope,
    )
    if not eligible:
        raise forbidden(
            "委托使用者不在应用授权范围或未启用委托。",
            "OUT_OF_AUDIENCE",
        )
    return DelegationContext(
        person=person,
        department=department,
        grants=eligible,
        delegation_id=None,
        legacy=True,
    )


def verified_person_id(
    db: OrmSession,
    *,
    app: Application,
    headers,
    settings: Settings,
) -> str | None:
    """Return the verified person id for request logs, never a raw claim."""
    token = (headers.get("X-Delegation-Token") or "").strip()
    if token:
        row = db.scalars(
            select(ApplicationDelegation).where(
                ApplicationDelegation.org_id == app.org_id,
                ApplicationDelegation.app_id == app.id,
                ApplicationDelegation.token_hash == hash_token(token),
            )
        ).first()
        if row is None or row.revoked_at is not None or row.expires_at <= now_utc():
            return None
        person = db.get(Person, row.person_id)
        if person is None or person.org_id != app.org_id or person.status != "ACTIVE":
            return None
        return person.id
    legacy_person_id = (headers.get("X-Delegated-Person") or "").strip() or None
    if not legacy_person_id or not settings.dev_mode:
        return None
    person = db.get(Person, legacy_person_id)
    if person is None or person.org_id != app.org_id or person.status != "ACTIVE":
        return None
    return person.id


def validate_stored_delegation(
    db: OrmSession,
    *,
    app: Application,
    person_id: str,
    delegation_id: str,
    required_scope: str,
) -> tuple[Person, Department, ApplicationGrant]:
    row = db.get(ApplicationDelegation, delegation_id)
    if row is None or row.app_id != app.id or row.org_id != app.org_id:
        raise forbidden("委托凭证不存在。", "DELEGATION_INVALID")
    moment = now_utc()
    if row.revoked_at is not None or row.expires_at <= moment:
        raise forbidden("委托凭证已过期或被撤销。", "DELEGATION_EXPIRED")
    if row.person_id != person_id:
        raise forbidden("委托使用者与下载引用不一致。", "DELEGATE_MISMATCH")
    person, department = _active_person_department(db, app, row.person_id)
    grant = db.get(ApplicationGrant, row.grant_id)
    if (
        grant is None
        or grant.app_id != app.id
        or grant.org_id != app.org_id
        or grant.status != "ACTIVE"
        or (grant.valid_to is not None and grant.valid_to <= moment)
        or (grant.delegation_mode or "NONE") != "USER"
        or required_scope not in (grant.scopes or [])
    ):
        raise forbidden("委托凭证绑定的授权已失效。", "DELEGATION_GRANT_INVALID")
    audience = access.audience_departments(
        db,
        grant.audience_mode,
        app.department_id,
        list(grant.audience_department_ids or []),
    )
    if department.id not in audience:
        raise forbidden("委托使用者不在授权受众范围内。", "OUT_OF_AUDIENCE")
    return person, department, grant
