"""Database row-locking helpers for write paths.

SQLite ignores ``FOR UPDATE`` because its writes are serialized anyway;
PostgreSQL acquires the row lock so revision checks and state transitions are
not lost under concurrent requests.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession


def lock_row(db: OrmSession, model, row_id: str):
    return db.scalars(
        select(model).where(model.id == row_id).with_for_update()
    ).first()
