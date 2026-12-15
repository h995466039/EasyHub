"""person username and password credentials

Revision ID: c3d9a1f2b8e4
Revises: f0d4867e2fd6
Create Date: 2026-12-16 09:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = 'c3d9a1f2b8e4'
down_revision: str | Sequence[str] | None = 'f0d4867e2fd6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('persons', sa.Column('username', sa.String(length=64), nullable=True))
    op.add_column('persons', sa.Column('password_hash', sa.String(length=255), nullable=True))
    op.create_index('uq_person_username', 'persons', ['org_id', 'username'], unique=True)


def downgrade() -> None:
    op.drop_index('uq_person_username', table_name='persons')
    op.drop_column('persons', 'password_hash')
    op.drop_column('persons', 'username')
