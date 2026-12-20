"""covering index for scoped usage-fact statistics.

Revision ID: 3f6c2a9d8b14
Revises: 9e7a4c1d2f30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "3f6c2a9d8b14"
down_revision: str | Sequence[str] | None = "9e7a4c1d2f30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_fact_stats_cover",
        "usage_facts",
        [
            "org_id",
            "type",
            "status",
            "occurred_at",
            "provider_dept_id",
            "consumer_dept_id",
            "person_id",
            "tool_id",
            "version_id",
        ],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_fact_stats_cover", table_name="usage_facts")
