"""Session cookies and application API keys."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from .config import Settings
from .ids import new_token
from .models import Application, Person, Session
from .timeutil import now_utc


PASSWORD_ALGORITHM = 'pbkdf2' + '-' + 'sha256'
PASSWORD_ITERATIONS = 120_000


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash a local account password with PBKDF2-HMAC-SHA256 and a random salt."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        PASSWORD_ITERATIONS,
    ).hex()
    return f"{PASSWORD_ALGORITHM}${PASSWORD_ITERATIONS}${salt}${digest}"


def verify_password(password: str, encoded: str | None) -> bool:
    if not encoded or "$" not in encoded:
        return False
    try:
        algorithm, iterations_text, salt, expected = encoded.split("$", 3)
        if algorithm != PASSWORD_ALGORITHM:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt),
            int(iterations_text),
        ).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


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
    row = db.execute(
        select(Session, Person)
        .join(Person, Person.id == Session.person_id)
        .where(Session.id == hash_token(token))
    ).first()
    if row is None:
        return None
    session_row, person = row
    if session_row.expires_at <= now_utc():
        db.delete(session_row)
        db.commit()
        return None
    return person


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
    rows = db.scalars(select(Application)).all()
    for app in rows:
        if hmac.compare_digest(app.api_key_hash, digest):
            return app
    return None


def application_key_from_headers(headers) -> str | None:
    """Extract an application credential from either supported header form."""
    key = (headers.get("X-App-Key") or "").strip()
    if key:
        return key
    authorization = headers.get("Authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


def new_application_key() -> str:
    return "eh_" + new_token()
