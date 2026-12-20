"""application approval workflow and event-time organization paths.

Revision ID: 9e7a4c1d2f30
Revises: a7c2d9e4f1b0
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision: str = "9e7a4c1d2f30"
down_revision: str | Sequence[str] | None = "a7c2d9e4f1b0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value is not None else None


def _fact_snapshot(row) -> dict:
    return {
        "fact_id": row["id"],
        "event_id": row["event_id"],
        "execution_id": row["execution_id"],
        "type": row["type"],
        "tool_id": row["tool_id"],
        "version_id": row["version_id"],
        "person_id": row["person_id"],
        "app_id": row["app_id"],
        "occurred_at": _timestamp(row["occurred_at"]),
        "provider_dept_id": row["provider_dept_id"],
        "consumer_dept_id": row["consumer_dept_id"],
        "status": row["status"],
    }


def _usage_fact_table() -> sa.TableClause:
    return sa.table(
        "usage_facts",
        sa.column("id", sa.String),
        sa.column("org_id", sa.String),
        sa.column("event_id", sa.String),
        sa.column("execution_id", sa.String),
        sa.column("type", sa.String),
        sa.column("tool_id", sa.String),
        sa.column("version_id", sa.String),
        sa.column("person_id", sa.String),
        sa.column("app_id", sa.String),
        sa.column("occurred_at", sa.DateTime),
        sa.column("provider_dept_id", sa.String),
        sa.column("consumer_dept_id", sa.String),
        sa.column("status", sa.String),
        sa.column("created_at", sa.DateTime),
    )


def _usage_conflict_table() -> sa.TableClause:
    return sa.table(
        "usage_conflicts",
        sa.column("id", sa.String),
        sa.column("org_id", sa.String),
        sa.column("app_id", sa.String),
        sa.column("event_id", sa.String),
        sa.column("execution_id", sa.String),
        sa.column("tool_id", sa.String),
        sa.column("version_id", sa.String),
        sa.column("person_id", sa.String),
        sa.column("type", sa.String),
        sa.column("occurred_at", sa.DateTime),
        sa.column("existing_fact_id", sa.String),
        sa.column("conflict_kind", sa.String),
        sa.column("payload", sa.JSON),
        sa.column("status", sa.String),
        sa.column("resolved_by", sa.String),
        sa.column("resolved_at", sa.DateTime),
        sa.column("resolution_reason", sa.Text),
        sa.column("created_at", sa.DateTime),
    )


def _list_legacy_conflicts() -> None:
    """Record duplicate execution facts without deleting facts or score rows.

    Legacy uniqueness was ``(org, tool, execution_id, type)``, so the only
    historical duplicates can differ by type. The canonical human fact (if
    present) keeps its key; every extra fact is moved to pending review by
    clearing only its execution key. The original key and status are preserved
    in the conflict row so downgrade can restore the exact legacy state.
    """

    bind = op.get_bind()
    facts = _usage_fact_table()
    conflicts = _usage_conflict_table()
    rows = (
        bind.execute(
            sa.select(facts)
            .where(facts.c.execution_id.is_not(None), facts.c.execution_id != "")
            .order_by(
                facts.c.org_id,
                facts.c.tool_id,
                facts.c.execution_id,
                facts.c.created_at,
                facts.c.id,
            )
        )
        .mappings()
        .all()
    )
    groups: dict[tuple[str, str, str], list] = {}
    for row in rows:
        key = (row["org_id"], row["tool_id"], row["execution_id"])
        groups.setdefault(key, []).append(row)

    for key, group in groups.items():
        if len(group) < 2:
            continue
        ordered = sorted(
            group,
            key=lambda row: (
                0 if row["type"] == "USE_SUCCEEDED" else 1,
                row["created_at"] or datetime.max,
                row["id"],
            ),
        )
        canonical = ordered[0]
        for duplicate in ordered[1:]:
            conflict_id = "uc_" + hashlib.sha1(
                f"{key[0]}|{key[1]}|{key[2]}|{duplicate['id']}".encode("utf-8")
            ).hexdigest()[:32]
            exists = bind.execute(
                sa.select(conflicts.c.id).where(conflicts.c.id == conflict_id)
            ).first()
            if exists is None:
                bind.execute(
                    sa.insert(conflicts).values(
                        id=conflict_id,
                        org_id=key[0],
                        app_id=duplicate["app_id"] or canonical["app_id"] or "",
                        event_id=(
                            duplicate["event_id"]
                            or canonical["event_id"]
                            or f"legacy:{duplicate['id']}"
                        ),
                        execution_id=key[2],
                        tool_id=key[1],
                        version_id=duplicate["version_id"],
                        person_id=duplicate["person_id"],
                        type=duplicate["type"],
                        occurred_at=duplicate["occurred_at"],
                        existing_fact_id=canonical["id"],
                        conflict_kind="EXECUTION_CONFLICT",
                        payload={
                            "legacy": True,
                            "original_execution_id": key[2],
                            "original_status": duplicate["status"],
                            "duplicate_fact_id": duplicate["id"],
                            "canonical_fact_id": canonical["id"],
                            "group_fact_ids": [row["id"] for row in ordered],
                            "incoming": _fact_snapshot(duplicate),
                            "existing": _fact_snapshot(canonical),
                        },
                        status="pending_review",
                        resolved_by=None,
                        resolved_at=None,
                        resolution_reason=None,
                        created_at=duplicate["created_at"] or canonical["created_at"],
                    )
                )
            bind.execute(
                sa.update(facts)
                .where(facts.c.id == duplicate["id"])
                .values(execution_id=None, status="pending_review")
            )


def _drop_legacy_execution_uniqueness() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    target_columns = {"org_id", "tool_id", "execution_id", "type"}
    for constraint in inspector.get_unique_constraints("usage_facts"):
        if constraint.get("name") == "uq_fact_execution" or set(
            constraint.get("column_names") or []
        ) == target_columns:
            name = constraint.get("name")
            if not name:
                continue
            if bind.dialect.name == "sqlite":
                with op.batch_alter_table("usage_facts") as batch:
                    batch.drop_constraint(name, type_="unique")
            else:
                op.drop_constraint(name, "usage_facts", type_="unique")
            return
    for index in inspector.get_indexes("usage_facts"):
        if index.get("name") == "uq_fact_execution" or (
            index.get("unique")
            and set(index.get("column_names") or []) == target_columns
            and not str(index.get("name") or "").startswith("sqlite_autoindex")
        ):
            op.drop_index(index["name"], table_name="usage_facts")
            return


def _create_legacy_execution_uniqueness() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    target_columns = ["org_id", "tool_id", "execution_id", "type"]
    for constraint in inspector.get_unique_constraints("usage_facts"):
        if constraint.get("name") == "uq_fact_execution" or list(
            constraint.get("column_names") or []
        ) == target_columns:
            return
    for index in inspector.get_indexes("usage_facts"):
        if index.get("unique") and list(index.get("column_names") or []) == target_columns:
            return
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("usage_facts") as batch:
            batch.create_unique_constraint("uq_fact_execution", target_columns)
    else:
        op.create_unique_constraint("uq_fact_execution", "usage_facts", target_columns)


def _restore_legacy_duplicates() -> None:
    bind = op.get_bind()
    facts = _usage_fact_table()
    conflicts = _usage_conflict_table()
    rows = bind.execute(
        sa.select(conflicts.c.payload).where(
            conflicts.c.conflict_kind == "EXECUTION_CONFLICT"
        )
    ).scalars()
    for raw in rows:
        payload = json.loads(raw) if isinstance(raw, str) else (raw or {})
        if not payload.get("legacy"):
            continue
        fact_id = payload.get("duplicate_fact_id")
        original_execution_id = payload.get("original_execution_id")
        if not fact_id or original_execution_id is None:
            continue
        bind.execute(
            sa.update(facts)
            .where(facts.c.id == fact_id)
            .values(
                execution_id=original_execution_id,
                status=payload.get("original_status") or "accepted",
            )
        )


def upgrade() -> None:
    op.add_column("tool_versions", sa.Column("source_confirmed", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("usage_facts", sa.Column("provider_path_ids", sa.JSON(), nullable=True))
    op.add_column("usage_facts", sa.Column("consumer_path_ids", sa.JSON(), nullable=True))
    op.add_column("score_entries", sa.Column("department_path_ids", sa.JSON(), nullable=True))
    op.add_column("downloads", sa.Column("delegation_id", sa.String(length=40), nullable=True))
    op.execute("UPDATE usage_facts SET provider_path_ids = '[]' WHERE provider_path_ids IS NULL")
    op.execute("UPDATE usage_facts SET consumer_path_ids = '[]' WHERE consumer_path_ids IS NULL")
    op.execute("UPDATE score_entries SET department_path_ids = '[]' WHERE department_path_ids IS NULL")
    with op.batch_alter_table("usage_facts") as batch:
        batch.alter_column("provider_path_ids", existing_type=sa.JSON(), nullable=False)
        batch.alter_column("consumer_path_ids", existing_type=sa.JSON(), nullable=False)
    with op.batch_alter_table("score_entries") as batch:
        batch.alter_column("department_path_ids", existing_type=sa.JSON(), nullable=False)
    op.add_column("transfers", sa.Column("tool_revision_at_start", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("transfers", sa.Column("policy_version", sa.String(length=32), nullable=False, server_default="D1-strict-v1"))
    op.add_column("transfers", sa.Column("from_membership_id", sa.String(length=40), nullable=True))
    op.add_column("transfers", sa.Column("to_membership_id", sa.String(length=40), nullable=True))
    op.add_column("transfers", sa.Column("approval_scope", sa.JSON(), nullable=True))
    op.execute("UPDATE transfers SET approval_scope = '{}' WHERE approval_scope IS NULL")
    with op.batch_alter_table("transfers") as batch:
        batch.alter_column("approval_scope", existing_type=sa.JSON(), nullable=False)
    op.add_column(
        "application_grants",
        sa.Column("delegation_mode", sa.String(length=16), nullable=False, server_default="NONE"),
    )
    op.create_table(
        "application_grant_requests",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("app_id", sa.String(length=40), nullable=False),
        sa.Column("requester_id", sa.String(length=40), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("audience_mode", sa.String(length=16), nullable=False),
        sa.Column("audience_department_ids", sa.JSON(), nullable=False),
        sa.Column("delegation_mode", sa.String(length=16), nullable=False),
        sa.Column("valid_to", sa.DateTime(), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("supersedes_id", sa.String(length=40), nullable=True),
        sa.Column("grant_id", sa.String(length=40), nullable=True),
        sa.Column("decided_by", sa.String(length=40), nullable=True),
        sa.Column("decided_assignment_id", sa.String(length=40), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_application_grant_requests_org_id", "application_grant_requests", ["org_id"])
    op.create_index("ix_grant_request_app", "application_grant_requests", ["org_id", "app_id", "created_at"])
    op.create_index("ix_grant_request_state", "application_grant_requests", ["org_id", "state", "created_at"])
    op.create_table(
        "application_delegations",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("app_id", sa.String(length=40), nullable=False),
        sa.Column("person_id", sa.String(length=40), nullable=False),
        sa.Column("grant_id", sa.String(length=40), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_application_delegations_org_id", "application_delegations", ["org_id"])
    op.create_index("ix_application_delegations_app_id", "application_delegations", ["app_id"])
    op.create_index("ix_application_delegations_person_id", "application_delegations", ["person_id"])
    op.create_index("ix_application_delegations_grant_id", "application_delegations", ["grant_id"])
    op.create_index(
        "ix_app_delegation_app_person",
        "application_delegations",
        ["org_id", "app_id", "person_id"],
    )
    op.create_table(
        "usage_conflicts",
        sa.Column("id", sa.String(length=40), nullable=False),
        sa.Column("org_id", sa.String(length=40), nullable=False),
        sa.Column("app_id", sa.String(length=40), nullable=False),
        sa.Column("event_id", sa.String(length=80), nullable=False),
        sa.Column("execution_id", sa.String(length=120), nullable=False),
        sa.Column("tool_id", sa.String(length=40), nullable=False),
        sa.Column("version_id", sa.String(length=40), nullable=True),
        sa.Column("person_id", sa.String(length=40), nullable=True),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.Column("existing_fact_id", sa.String(length=40), nullable=False),
        sa.Column("conflict_kind", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("resolved_by", sa.String(length=40), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_usage_conflict_org", "usage_conflicts", ["org_id", "status", "created_at"])
    op.create_index("ix_usage_conflict_execution", "usage_conflicts", ["org_id", "tool_id", "execution_id"])
    _list_legacy_conflicts()
    _drop_legacy_execution_uniqueness()
    op.execute("UPDATE usage_facts SET execution_id = NULL WHERE execution_id = ''")
    duplicate_left = op.get_bind().execute(
        sa.text(
            "SELECT org_id, tool_id, execution_id, COUNT(*) AS total "
            "FROM usage_facts WHERE execution_id IS NOT NULL "
            "GROUP BY org_id, tool_id, execution_id HAVING COUNT(*) > 1"
        )
    ).first()
    if duplicate_left is not None:
        raise RuntimeError(
            "usage_facts still contains duplicate execution keys after conflict extraction"
        )
    op.create_index(
        "ux_fact_execution_cross_source",
        "usage_facts",
        ["org_id", "tool_id", "execution_id"],
        unique=True,
    )


def downgrade() -> None:
    bind = op.get_bind()
    existing_indexes = {row["name"] for row in sa.inspect(bind).get_indexes("usage_facts")}
    if "ux_fact_execution_cross_source" in existing_indexes:
        op.drop_index("ux_fact_execution_cross_source", table_name="usage_facts")
    _restore_legacy_duplicates()
    _create_legacy_execution_uniqueness()
    op.drop_table("usage_conflicts")
    op.drop_column("application_grants", "delegation_mode")
    op.drop_table("application_delegations")
    op.drop_table("application_grant_requests")
    op.drop_column("score_entries", "department_path_ids")
    op.drop_column("usage_facts", "consumer_path_ids")
    op.drop_column("usage_facts", "provider_path_ids")
    op.drop_column("tool_versions", "source_confirmed")
    op.drop_column("downloads", "delegation_id")
    op.drop_column("transfers", "approval_scope")
    op.drop_column("transfers", "to_membership_id")
    op.drop_column("transfers", "from_membership_id")
    op.drop_column("transfers", "policy_version")
    op.drop_column("transfers", "tool_revision_at_start")
