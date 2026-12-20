"""role management names, version snapshots and honest check metadata

Revision ID: a7c2d9e4f1b0
Revises: c3d9a1f2b8e4
Create Date: 2026-12-19 20:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c2d9e4f1b0"
down_revision: str | Sequence[str] | None = "c3d9a1f2b8e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("roles") as batch:
        batch.add_column(sa.Column("management_name", sa.String(length=80), nullable=True))
    op.execute("UPDATE roles SET management_name = code WHERE management_name IS NULL")
    with op.batch_alter_table("roles") as batch:
        batch.alter_column("management_name", existing_type=sa.String(length=80), nullable=False)
        batch.create_unique_constraint("uq_role_management_name", ["org_id", "management_name"])

    with op.batch_alter_table("tool_versions") as batch:
        batch.add_column(sa.Column("kind", sa.String(length=16), nullable=True))
        batch.add_column(sa.Column("name", sa.String(length=120), nullable=True))
        batch.add_column(sa.Column("summary", sa.Text(), nullable=True))
        batch.add_column(sa.Column("instructions", sa.Text(), nullable=True))
        batch.add_column(sa.Column("domain_id", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("tags", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("icon_key", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("audience_revision", sa.Integer(), nullable=False, server_default="1"))
    for column in ("kind", "name", "summary", "instructions", "domain_id", "tags", "icon_key"):
        op.execute(
            f"UPDATE tool_versions SET {column} = "
            f"(SELECT tools.{column} FROM tools WHERE tools.id = tool_versions.tool_id) "
            f"WHERE {column} IS NULL"
        )

    with op.batch_alter_table("artifacts") as batch:
        batch.add_column(sa.Column("check_level", sa.String(length=16), nullable=False, server_default="BASIC"))
        batch.add_column(sa.Column("policy_revision", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("checked_at", sa.DateTime(), nullable=True))

    with op.batch_alter_table("applications") as batch:
        batch.add_column(sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))

    with op.batch_alter_table("app_request_logs") as batch:
        batch.add_column(sa.Column("channel", sa.String(length=16), nullable=False, server_default="REST"))

    with op.batch_alter_table("transfers") as batch:
        batch.add_column(sa.Column("returned_reason", sa.Text(), nullable=True))
        batch.add_column(sa.Column("returned_by_id", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("returned_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("app_request_logs") as batch:
        batch.drop_column("channel")
    with op.batch_alter_table("applications") as batch:
        batch.drop_column("revision")
    with op.batch_alter_table("transfers") as batch:
        batch.drop_column("returned_at")
        batch.drop_column("returned_by_id")
        batch.drop_column("returned_reason")
    with op.batch_alter_table("artifacts") as batch:
        batch.drop_column("checked_at")
        batch.drop_column("policy_revision")
        batch.drop_column("check_level")
    with op.batch_alter_table("tool_versions") as batch:
        batch.drop_column("audience_revision")
        for column in ("icon_key", "tags", "domain_id", "instructions", "summary", "name", "kind"):
            batch.drop_column(column)
    with op.batch_alter_table("roles") as batch:
        batch.drop_constraint("uq_role_management_name", type_="unique")
        batch.drop_column("management_name")
