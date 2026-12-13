"""Session cookies and application API keys."""

from __future__ import annotations

import hashlib
import hmac
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from .config import Settings
from .ids import new_token
from .models import Application, Person, Session
from .timeutil import now_utc


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(db: OrmSession, person_id: str, settings: Settings) -> str:
    token = new_token()
    db.add(
        Session(
            id=hash_token(token),
            person_id=person_id,
            expires_at=now_utc() + timedelta(hours=settings.session_ttl_hours),
        )
    )
    db.commit()
    return token


def resolve_session(db: OrmSession, token: str | None, settings: Settings) -> Person | None:
    if not token:
        return None
    row = db.get(Session, hash_token(token))
    if row is None:
        return None
    if row.expires_at <= now_utc():
        db.delete(row)
        db.commit()
        return None
    return db.get(Person, row.person_id)


def destroy_session(db: OrmSession, token: str | None) -> None:
    if not token:
        return
    row = db.get(Session, hash_token(token))
    if row is not None:
        db.delete(row)
        db.commit()


def application_from_key(db: OrmSession, key: str | None) -> Application | None:
    if not key:
        return None
    digest = hash_token(key)
    rows = db.scalars(select(Application).where(Application.status == "ACTIVE")).all()
    for app in rows:
        if hmac.compare_digest(app.api_key_hash, digest):
            return app
    return None


def new_application_key() -> str:
    return "eh_" + new_token()
