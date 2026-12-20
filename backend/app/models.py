"""Relational model for the Easy Hub pilot.

Timestamps are stored as naive UTC datetimes; the API converts them to the
organization time zone. Every mutable business row carries an integer
``revision`` used for ``ETag``/``If-Match``. Business rows carry ``org_id`` so
that cross-organization references are impossible by construction.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .ids import new_id
from .timeutil import now_utc


class Base(DeclarativeBase):
    pass


def _id(prefix: str):
    return lambda: new_id(prefix)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("org"))
    display_name: Mapped[str] = mapped_column(String(120))
    time_zone: Mapped[str] = mapped_column(String(64), default="Asia/Shanghai")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_department_code"),
        Index("ix_department_parent", "org_id", "parent_id"),
        Index("ix_department_status", "org_id", "parent_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("dep"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(40))
    normalized_name: Mapped[str] = mapped_column(String(80))
    parent_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    path_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")  # ACTIVE | INACTIVE
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class Person(Base):
    __tablename__ = "persons"
    __table_args__ = (
        Index("uq_person_username", "org_id", "username", unique=True),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("p"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    display_name: Mapped[str] = mapped_column(String(80))
    avatar_url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    # Stored status is the account state; UNASSIGNED is derived from memberships.
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    job_title: Mapped[str | None] = mapped_column(String(80), nullable=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Membership(Base):
    """Employment relation. A person has at most one effective primary row."""

    __tablename__ = "memberships"
    __table_args__ = (
        Index("ix_membership_person", "org_id", "person_id"),
        Index("ix_membership_department", "org_id", "department_id"),
        Index(
            "ix_membership_primary_valid",
            "org_id",
            "department_id",
            "is_primary",
            "valid_from",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("m"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    person_id: Mapped[str] = mapped_column(String(40))
    department_id: Mapped[str] = mapped_column(String(40))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("org_id", "code", name="uq_role_code"),
        UniqueConstraint("org_id", "management_name", name="uq_role_management_name"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("r"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    # display_name is the flexible business title shown to people (titles such
    # as 部长 may be shared); management_name is the unique governance name.
    display_name: Mapped[str] = mapped_column(String(40))
    management_name: Mapped[str] = mapped_column(String(80))
    normalized_name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")  # ACTIVE | DISABLED
    revision: Mapped[int] = mapped_column(Integer, default=1)
    permission_keys: Mapped[list] = mapped_column(JSON, default=list)
    template_keys: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class Assignment(Base):
    __tablename__ = "assignments"
    __table_args__ = (
        Index("ix_assignment_person", "org_id", "person_id"),
        Index("ix_assignment_scope", "org_id", "scope_kind", "scope_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("a"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    person_id: Mapped[str] = mapped_column(String(40))
    role_id: Mapped[str] = mapped_column(String(40))
    scope_kind: Mapped[str] = mapped_column(String(16))  # SELF | DEPARTMENT | ROOT
    scope_id: Mapped[str] = mapped_column(String(40))
    scope_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    include_descendants: Mapped[bool] = mapped_column(Boolean, default=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Domain(Base):
    __tablename__ = "domains"
    __table_args__ = (
        Index("ix_domain_status", "org_id", "status", "sort_order"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("domain"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    display_name: Mapped[str] = mapped_column(String(16))
    normalized_name: Mapped[str] = mapped_column(String(40))
    icon_key: Mapped[str] = mapped_column(String(40), default="layers")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class Tool(Base):
    __tablename__ = "tools"
    __table_args__ = (
        Index("ix_tool_owner", "org_id", "owner_dept_id"),
        Index("ix_tool_status", "org_id", "status"),
        Index("ix_tool_creator", "org_id", "creator_id"),
        Index("ix_tool_owner_status", "org_id", "owner_dept_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("t"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # SKILL | MCP | UTILITY | SCRIPT
    name: Mapped[str] = mapped_column(String(120), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text, default="")
    domain_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    icon_key: Mapped[str] = mapped_column(String(40), default="modules")
    creator_id: Mapped[str] = mapped_column(String(40))
    origin_dept_id: Mapped[str] = mapped_column(String(40))
    owner_dept_id: Mapped[str] = mapped_column(String(40))
    maintainer_id: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), default="DRAFT")  # DRAFT|LISTED|ARCHIVED|SUSPENDED
    current_version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    audience_mode: Mapped[str] = mapped_column(String(16), default="OWNER_ONLY")
    audience_department_ids: Mapped[list] = mapped_column(JSON, default=list)
    first_listed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class ToolVersion(Base):
    __tablename__ = "tool_versions"
    __table_args__ = (
        UniqueConstraint("tool_id", "semver", name="uq_version_semver"),
        Index("ix_version_tool", "tool_id", "state"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("v"))
    tool_id: Mapped[str] = mapped_column(String(40), index=True)
    semver: Mapped[str | None] = mapped_column(String(32), nullable=True)
    change_note: Mapped[str] = mapped_column(Text, default="")
    source_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # FILE | URL
    artifact_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    https_url: Mapped[str | None] = mapped_column(String(600), nullable=True)
    manifest: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[str] = mapped_column(String(16), default="DRAFT")
    draft_step: Mapped[str] = mapped_column(String(16), default="basic")
    audience_mode: Mapped[str] = mapped_column(String(16), default="OWNER_ONLY")
    audience_department_ids: Mapped[list] = mapped_column(JSON, default=list)
    submitted_by_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    returned_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Immutable declaration snapshot for this version. Draft edits only touch
    # these columns; Tool listed projection is switched on approval.
    kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    tags: Mapped[list | None] = mapped_column(JSON, nullable=True)
    icon_key: Mapped[str | None] = mapped_column(String(40), nullable=True)
    audience_revision: Mapped[int] = mapped_column(Integer, default=1)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("art"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64))
    object_ref: Mapped[str] = mapped_column(String(400))
    check_state: Mapped[str] = mapped_column(String(16), default="PENDING")
    # BASIC = extension/size/non-empty/sha256 only; CONTENT requires a real
    # scanner verdict. Never present BASIC as a content safety scan.
    check_level: Mapped[str] = mapped_column(String(16), default="BASIC")
    policy_revision: Mapped[int] = mapped_column(Integer, default=1)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    check_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_by_id: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class OwnershipHistory(Base):
    __tablename__ = "ownership_history"
    __table_args__ = (Index("ix_ownership_tool", "tool_id", "valid_from"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("oh"))
    tool_id: Mapped[str] = mapped_column(String(40))
    owner_dept_id: Mapped[str] = mapped_column(String(40))
    maintainer_id: Mapped[str] = mapped_column(String(40))
    valid_from: Mapped[datetime] = mapped_column(DateTime)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approval_scope", "org_id", "scope_id", "state"),
        Index("ix_approval_state", "org_id", "state", "scope_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("ap"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    subject_type: Mapped[str] = mapped_column(String(16), default="VERSION")  # VERSION | TRANSFER
    tool_id: Mapped[str] = mapped_column(String(40))
    version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    transfer_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    submitted_by_id: Mapped[str] = mapped_column(String(40))
    scope_kind: Mapped[str] = mapped_column(String(16))  # DEPARTMENT | ROOT
    scope_id: Mapped[str] = mapped_column(String(40))
    scope_label: Mapped[str] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(16), default="OPEN")  # UNASSIGNED|OPEN|APPROVED|RETURNED
    decided_by_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Transfer(Base):
    __tablename__ = "transfers"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("tr"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    tool_id: Mapped[str] = mapped_column(String(40))
    from_dept_id: Mapped[str] = mapped_column(String(40))
    to_dept_id: Mapped[str] = mapped_column(String(40))
    from_maintainer_id: Mapped[str] = mapped_column(String(40))
    to_maintainer_id: Mapped[str] = mapped_column(String(40))
    audience_mode: Mapped[str] = mapped_column(String(16))
    audience_department_ids: Mapped[list] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(24), default="PENDING_CONFIRM")
    returned_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    returned_by_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by_id: Mapped[str] = mapped_column(String(40))
    sender_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    receiver_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    effective_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    tool_revision_at_start: Mapped[int] = mapped_column(Integer, default=1)
    policy_version: Mapped[str] = mapped_column(String(32), default="D1-strict-v1")
    from_membership_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    to_membership_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    approval_scope: Mapped[dict] = mapped_column(JSON, default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Download(Base):
    __tablename__ = "downloads"
    __table_args__ = (
        Index("ix_download_person", "org_id", "person_id"),
        Index("ix_download_status", "org_id", "status", "expires_at"),
        Index("ix_download_app", "org_id", "app_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("dl"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    tool_id: Mapped[str] = mapped_column(String(40))
    version_id: Mapped[str] = mapped_column(String(40))
    artifact_id: Mapped[str] = mapped_column(String(40))
    person_id: Mapped[str] = mapped_column(String(40))
    app_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    delegation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    assignment_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING|COMPLETED|EXPIRED
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UsageFact(Base):
    """Append-only fact table. Facts are never rewritten in place."""

    __tablename__ = "usage_facts"
    __table_args__ = (
        UniqueConstraint("org_id", "app_id", "event_id", name="uq_fact_event"),
        Index(
            "ux_fact_execution_cross_source",
            "org_id",
            "tool_id",
            "execution_id",
            unique=True,
        ),
        Index("ix_fact_occurred", "org_id", "occurred_at"),
        Index("ix_fact_tool", "tool_id", "type"),
        Index("ix_fact_type_time", "org_id", "type", "occurred_at"),
        Index("ix_fact_provider_time", "org_id", "provider_dept_id", "occurred_at"),
        Index("ix_fact_consumer_time", "org_id", "consumer_dept_id", "occurred_at"),
        Index(
            "ix_fact_stats_cover",
            "org_id",
            "type",
            "status",
            "occurred_at",
            "provider_dept_id",
            "consumer_dept_id",
            "person_id",
            "tool_id",
            "version_id",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("f"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    event_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    execution_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    type: Mapped[str] = mapped_column(String(32))
    tool_id: Mapped[str] = mapped_column(String(40))
    version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    person_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    app_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    channel: Mapped[str] = mapped_column(String(16), default="WEB")
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    provider_dept_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    consumer_dept_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    provider_path_ids: Mapped[list] = mapped_column(JSON, default=list)
    consumer_path_ids: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="accepted")
    source_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class ScoreEntry(Base):
    __tablename__ = "score_entries"
    __table_args__ = (
        Index("ix_score_person", "org_id", "person_id", "occurred_at"),
        Index("ix_score_department", "org_id", "department_id", "occurred_at"),
        Index("ix_score_tool", "org_id", "tool_id", "occurred_at"),
        Index("ix_score_reason_time", "org_id", "reason", "occurred_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("sc"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    person_id: Mapped[str] = mapped_column(String(40))
    tool_id: Mapped[str] = mapped_column(String(40))
    department_id: Mapped[str] = mapped_column(String(40))
    department_path_ids: Mapped[list] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(String(32))  # FIRST_LISTED | FIRST_USE | FAVORITE | POSITIVE_REVIEW
    delta: Mapped[int] = mapped_column(Integer)
    rule_version: Mapped[str] = mapped_column(String(16), default="v1")
    cause_id: Mapped[str] = mapped_column(String(120))
    reversal_of: Mapped[str | None] = mapped_column(String(40), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class UsageConflict(Base):
    """Persisted cross-source execution conflict awaiting manual review."""

    __tablename__ = "usage_conflicts"
    __table_args__ = (
        Index("ix_usage_conflict_org", "org_id", "status", "created_at"),
        Index("ix_usage_conflict_execution", "org_id", "tool_id", "execution_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("uc"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    app_id: Mapped[str] = mapped_column(String(40))
    event_id: Mapped[str] = mapped_column(String(80))
    execution_id: Mapped[str] = mapped_column(String(120))
    tool_id: Mapped[str] = mapped_column(String(40))
    version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    person_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    type: Mapped[str] = mapped_column(String(32))
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    existing_fact_id: Mapped[str] = mapped_column(String(40))
    conflict_kind: Mapped[str] = mapped_column(String(32), default="EXECUTION_CONFLICT")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending_review")
    resolved_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class ScoreCause(Base):
    """One row per (tool, reason, cause) with a reopen/close lifecycle.

    The unique key is the concurrency guard for awards. Without it, two
    simultaneous favorites/reviews can both pass the read-before-write check
    and append duplicate ledger entries.
    """

    __tablename__ = "score_causes"
    __table_args__ = (
        UniqueConstraint("org_id", "tool_id", "reason", "cause_id", name="uq_score_cause"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("scc"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    tool_id: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(32))
    cause_id: Mapped[str] = mapped_column(String(120))
    state: Mapped[str] = mapped_column(String(16), default="OPEN")  # OPEN | REVERSED
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class Favorite(Base):
    __tablename__ = "favorites"
    __table_args__ = (
        UniqueConstraint("tool_id", "person_id", name="uq_favorite"),
        Index("ix_favorite_person_active", "org_id", "person_id", "active"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("fav"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    tool_id: Mapped[str] = mapped_column(String(40))
    person_id: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    saved_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("tool_id", "person_id", name="uq_review_person"),
        Index("ix_review_tool_state", "tool_id", "state"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("rv"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    tool_id: Mapped[str] = mapped_column(String(40))
    person_id: Mapped[str] = mapped_column(String(40))
    version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    score: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(16), default="ACTIVE")  # ACTIVE | RETREATED
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, onupdate=now_utc)


class ReviewRevision(Base):
    __tablename__ = "review_revisions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("rvh"))
    review_id: Mapped[str] = mapped_column(String(40), index=True)
    score: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(16))
    version_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    actor_id: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notification_person", "org_id", "person_id", "created_at"),
        Index("ix_notification_unread", "org_id", "person_id", "read_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("n"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    person_id: Mapped[str] = mapped_column(String(40))
    type: Mapped[str] = mapped_column(String(40))
    text: Mapped[str] = mapped_column(Text)
    target_type: Mapped[str] = mapped_column(String(24), default="tool")
    target_id: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Audit(Base):
    __tablename__ = "audits"
    __table_args__ = (
        Index("ix_audit_object", "org_id", "object_type", "object_id", "occurred_at"),
        Index("ix_audit_scope", "org_id", "scope_kind", "scope_id", "occurred_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("aud"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    actor_id: Mapped[str] = mapped_column(String(40))
    actor_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    assignment_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    scope_kind: Mapped[str] = mapped_column(String(16), default="ROOT")
    scope_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    action: Mapped[str] = mapped_column(String(60))
    object_type: Mapped[str] = mapped_column(String(40))
    object_id: Mapped[str] = mapped_column(String(40))
    object_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    before: Mapped[dict] = mapped_column(JSON, default=dict)
    after: Mapped[dict] = mapped_column(JSON, default=dict)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Preview(Base):
    __tablename__ = "previews"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("pv"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # submit | move | migration | transfer
    actor_id: Mapped[str] = mapped_column(String(40))
    object_type: Mapped[str] = mapped_column(String(24))
    object_id: Mapped[str] = mapped_column(String(40))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    person_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(400))
    body_hash: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="DONE")  # PENDING | DONE
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    content_type: Mapped[str] = mapped_column(String(100), default="application/json")
    response_body: Mapped[dict] = mapped_column(JSON, default=dict)
    response_headers: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    person_id: Mapped[str] = mapped_column(String(40), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Application(Base):
    __tablename__ = "applications"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_application_name"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("app"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    owner_id: Mapped[str] = mapped_column(String(40))
    department_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")  # ACTIVE | PAUSED | REVOKED
    api_key_hash: Mapped[str] = mapped_column(String(64))
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class ApplicationGrant(Base):
    __tablename__ = "application_grants"
    __table_args__ = (
        Index("ix_grant_app", "org_id", "app_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("ag"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    app_id: Mapped[str] = mapped_column(String(40))
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    audience_mode: Mapped[str] = mapped_column(String(16), default="OWNER_ONLY")
    audience_department_ids: Mapped[list] = mapped_column(JSON, default=list)
    delegation_mode: Mapped[str] = mapped_column(String(16), default="NONE")
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class ApplicationGrantRequest(Base):
    """A separately approved application scope/audience proposal."""

    __tablename__ = "application_grant_requests"
    __table_args__ = (
        Index("ix_grant_request_app", "org_id", "app_id", "created_at"),
        Index("ix_grant_request_state", "org_id", "state", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("agr"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    app_id: Mapped[str] = mapped_column(String(40))
    requester_id: Mapped[str] = mapped_column(String(40))
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    audience_mode: Mapped[str] = mapped_column(String(16), default="OWNER_ONLY")
    audience_department_ids: Mapped[list] = mapped_column(JSON, default=list)
    delegation_mode: Mapped[str] = mapped_column(String(16), default="NONE")
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    purpose: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(16), default="PENDING")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    supersedes_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    grant_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    decided_assignment_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class ApplicationDelegation(Base):
    __tablename__ = "application_delegations"
    __table_args__ = (
        Index("ix_app_delegation_app_person", "org_id", "app_id", "person_id"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("adeg"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    app_id: Mapped[str] = mapped_column(String(40), index=True)
    person_id: Mapped[str] = mapped_column(String(40), index=True)
    grant_id: Mapped[str] = mapped_column(String(40), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class AppRequestLog(Base):
    __tablename__ = "app_request_logs"
    __table_args__ = (
        Index("ix_app_log", "org_id", "app_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_id("arl"))
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"), index=True)
    app_id: Mapped[str] = mapped_column(String(40))
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(400))
    channel: Mapped[str] = mapped_column(String(16), default="REST")
    status_code: Mapped[int] = mapped_column(Integer)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    duration_ms: Mapped[int] = mapped_column(Integer)
    person_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
