"""Local session endpoints.

Provisioned accounts sign in with username/password via ``/auth/login``.
``/auth/dev-login`` is a pilot-only shortcut gated by ``EASYHUB_DEV_MODE``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_db, get_optional_person, get_settings
from ..errors import ApiError, forbidden, not_found
from ..models import Person
from ..schemas import DevLogin, LoginRequest
from ..security import create_session, destroy_session, verify_password
from ..serializers import brief_person
from ..services import access
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_session(
    db: OrmSession,
    person: Person,
    response: Response,
    settings: Settings,
) -> dict:
    token = create_session(db, person.id, settings)
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    department = access.primary_department(db, person)
    return {
        "person": brief_person(person),
        "status": access.person_status(db, person),
        "department": {"id": department.id, "name": department.name} if department else None,
        "views": access.views_for(db, person),
        "is_new": False,
    }


@router.post("/login")
def login(
    payload: LoginRequest,
    response: Response,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Username/password sign-in for pre-provisioned employee accounts.

    Accounts are created by HR/organization import (or the pilot seed); there is
    deliberately no self-service registration endpoint.
    """
    username = payload.username.strip().lower()
    person = db.scalar(select(Person).where(Person.username == username))
    if person is None or not verify_password(payload.password, person.password_hash):
        raise ApiError(401, "INVALID_CREDENTIALS", "账号或密码错误。")
    if person.status != "ACTIVE":
        raise forbidden("账号已停用。", "ACCOUNT_DISABLED")
    return _issue_session(db, person, response, settings)


@router.post("/dev-login")
def dev_login(
    payload: DevLogin,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if not settings.dev_mode:
        raise ApiError(404, "NOT_FOUND", "此入口仅在本地试点模式开放。")
    if settings.demo_login_code:
        import hmac

        supplied = payload.access_code or ""
        if not hmac.compare_digest(supplied, settings.demo_login_code):
            raise ApiError(401, "DEMO_CODE_REQUIRED", "演示访问码不正确。")
    person = db.get(Person, payload.person_id)
    if person is None:
        raise not_found("示例员工不存在。")
    if person.status != "ACTIVE":
        raise forbidden("账号已停用。", "ACCOUNT_DISABLED")
    return _issue_session(db, person, response, settings)


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    db: OrmSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    destroy_session(db, request.cookies.get(settings.cookie_name))
    response = Response(status_code=204)
    response.delete_cookie(settings.cookie_name, path="/")
    return response


@router.get("/session")
def session_info(
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    if person is None:
        return {"authenticated": False, "person": None, "status": None, "views": []}
    department = access.primary_department(db, person)
    return {
        "authenticated": True,
        "person": brief_person(person),
        "status": access.person_status(db, person),
        "department": {"id": department.id, "name": department.name} if department else None,
        "views": access.views_for(db, person),
        "actions": access.permission_keys_for(db, person),
        "contexts": access.assignment_contexts(db, person),
        "server_time": iso(now_utc(), settings.time_zone),
    }
