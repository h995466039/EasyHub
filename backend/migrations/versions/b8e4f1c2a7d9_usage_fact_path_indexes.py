"""multi-valued event-time path indexes for scope aggregation.

Revision ID: b8e4f1c2a7d9
Revises: 3f6c2a9d8b14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b8e4f1c2a7d9"
down_revision: str | Sequence[str] | None = "3f6c2a9d8b14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = {
    "ix_fact_provider_paths": "provider_path_ids",
    "ix_fact_consumer_paths": "consumer_path_ids",
}


def _existing_indexes() -> set[str]:
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT DISTINCT index_name FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = 'usage_facts'"
        )
    )
    return {str(row[0]) for row in rows if row[0]}


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "mysql":
        return
    existing = _existing_indexes()
    for name, column in _INDEXES.items():
        if name in existing:
            continue
        op.execute(
            f"CREATE INDEX {name} ON usage_facts "
            f"((CAST({column} AS CHAR(40) ARRAY)))"
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "mysql":
        return
    existing = _existing_indexes()
    for name in _INDEXES:
        if name in existing:
            op.execute(f"DROP INDEX {name} ON usage_facts")
