"""Shared FastAPI dependencies: DB session, settings, authentication."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.orm import Session as OrmSession

from .config import Settings
from .database import make_session_factory
from .errors import unauthenticated
from .models import Person
from .security import resolve_session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[OrmSession]:
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:  # pragma: no cover - app factory always sets this
        factory = make_session_factory(request.app.state.engine)
    db = factory()
    settings = getattr(request.app.state, "settings", None)
    if settings is not None:
        db.info["audience_inheritance_policy"] = getattr(
            settings, "audience_inheritance_policy", "strict"
        )
    try:
        yield db
    finally:
        db.close()


def _candidate_person(request: Request, db: OrmSession, settings: Settings) -> Person | None:
    token = request.cookies.get(settings.cookie_name)
    person = resolve_session(db, token, settings)
    if person is not None:
        return person
    # Local pilot convenience only. Disabled by EASYHUB_DEV_MODE=false.
    if settings.dev_mode:
        dev_person = request.headers.get("X-Dev-Person")
        if dev_person:
            return db.get(Person, dev_person)
    return None


def get_current_person(
    request: Request,
    db: OrmSession = Depends(get_db),
) -> Person:
    settings: Settings = request.app.state.settings
    person = _candidate_person(request, db, settings)
    if person is None:
        raise unauthenticated()
    return person


def get_optional_person(
    request: Request,
    db: OrmSession = Depends(get_db),
) -> Person | None:
    settings: Settings = request.app.state.settings
    return _candidate_person(request, db, settings)


def request_assignment_id(request: Request) -> str | None:
    return request.headers.get("X-Assignment-Id")


def require_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "req_unknown")


def validate_query_params(request: Request) -> None:
    """Reject query parameters that are not declared by the matched route."""
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return
    allowed = set()
    stack = [dependant]
    while stack:
        current = stack.pop()
        allowed.update(param.alias for param in current.query_params)
        stack.extend(current.dependencies)
    unknown = sorted(
        key for key in request.query_params.keys() if key not in allowed
    )
    if not unknown:
        return
    raise RequestValidationError(
        [
            {
                "type": "extra_forbidden",
                "loc": ("query", key),
                "msg": "不支持的查询参数。",
                "input": request.query_params.get(key),
            }
            for key in unknown
        ]
    )
