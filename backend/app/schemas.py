"""Request bodies. Unknown fields are rejected to keep the contract explicit."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class DevLogin(StrictModel):
    person_id: str
    access_code: str | None = None


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class RoleRename(StrictModel):
    display_name: str
    management_name: str | None = None


class RoleCreate(StrictModel):
    code: str
    display_name: str
    management_name: str | None = None
    permission_keys: list[str] = Field(default_factory=list)
    template_keys: list[str] = Field(default_factory=list)


class RoleClone(StrictModel):
    code: str
    display_name: str
    management_name: str | None = None


class RolePolicy(StrictModel):
    permission_keys: list[str]
    template_keys: list[str]


class DomainCreate(StrictModel):
    display_name: str
    icon_key: str = "layers"


class DomainPatch(StrictModel):
    display_name: str | None = None
    icon_key: str | None = None


class DomainOrder(StrictModel):
    ordered_ids: list[str]


class MigrationPreview(StrictModel):
    target_domain_id: str


class MigrateDelete(StrictModel):
    target_domain_id: str
    preview_id: str


class Source(StrictModel):
    type: Literal["FILE", "URL"]
    artifact_id: str | None = None
    https_url: str | None = None


class Audience(StrictModel):
    mode: Literal["OWNER_ONLY", "OWNER_TREE", "SELECTED", "ORG"]
    department_ids: list[str] = Field(default_factory=list)


class Manifest(StrictModel):
    environment: str | None = None
    data_access: str | None = None
    client: str | None = None
    input_example: str | None = None
    output_example: str | None = None
    transport: str | None = None
    authorization: str | None = None
    data_scope: str | None = None
    platform: str | None = None
    entrypoint: str | None = None
    runtime: str | None = None
    dependencies: str | None = None
    change_scope: str | None = None


class ToolCreate(StrictModel):
    kind: Literal["SKILL", "MCP", "UTILITY", "SCRIPT"]
    name: str | None = None
    summary: str | None = None
    instructions: str | None = None
    domain_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    icon_key: str | None = None
    source: Source | None = None
    manifest: Manifest | None = None
    audience: Audience | None = None
    semver: str | None = None
    change_note: str | None = None


class VersionCreate(StrictModel):
    semver: str
    change_note: str = ""
    name: str | None = None
    summary: str | None = None
    instructions: str | None = None
    domain_id: str | None = None
    tags: list[str] | None = None
    icon_key: str | None = None
    source: Source | None = None
    manifest: Manifest | None = None
    audience: Audience | None = None


class VersionPatch(StrictModel):
    name: str | None = None
    kind: Literal["SKILL", "MCP", "UTILITY", "SCRIPT"] | None = None
    summary: str | None = None
    instructions: str | None = None
    domain_id: str | None = None
    tags: list[str] | None = None
    icon_key: str | None = None
    semver: str | None = None
    change_note: str | None = None
    confirm_inherited_source: bool = False
    step: Literal["basic", "source", "audience"] | None = None
    source: Source | None = None
    manifest: Manifest | None = None
    audience: Audience | None = None


class SubmitRequest(StrictModel):
    preview_id: str | None = None
    confirm_ownership: bool = False


class VersionRef(StrictModel):
    version_id: str


class ApplicationCreate(StrictModel):
    name: str
    purpose: str = Field(min_length=1, max_length=2000)
    department_id: str | None = None

    @field_validator("purpose")
    @classmethod
    def _non_blank_purpose(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("purpose must not be blank")
        return value


class ApplicationGrantRequestCreate(StrictModel):
    scopes: list[str] = Field(default_factory=list)
    audience: Audience | None = None
    delegation_mode: Literal["NONE", "USER"] = "NONE"
    valid_to: str | None = None
    purpose: str = Field(min_length=1, max_length=2000)
    request_id: str | None = None
    supersedes_id: str | None = None
    renew_grant_id: str | None = None

    @field_validator("purpose")
    @classmethod
    def _non_blank_purpose(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("purpose must not be blank")
        return value


class ApplicationGrantDecision(StrictModel):
    request_id: str


class ApplicationGrantReturn(StrictModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason must not be blank")
        return value


class ApplicationGrantCreate(StrictModel):
    scopes: list[str] = Field(default_factory=list)
    audience: Audience | None = None
    valid_to: str | None = None
    request_id: str | None = None


class ApplicationDownload(StrictModel):
    version_id: str
    person_id: str | None = None


class ApplicationDelegationTokenCreate(StrictModel):
    grant_id: str


class DecisionRequest(StrictModel):
    decision: Literal["approve", "return"]
    reason: str | None = None


class ReasonRequest(StrictModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason must not be blank")
        return value


class ReviewUpsert(StrictModel):
    version_id: str
    score: int = Field(ge=1, le=5)
    text: str = Field(default="", max_length=500)


class TransferCreate(StrictModel):
    new_department_id: str
    new_maintainer_id: str
    audience: Audience | None = None
    reason: str = ""
    preview_id: str | None = None


class TransferConfirm(StrictModel):
    note: str = ""


class DepartmentCreate(StrictModel):
    parent_id: str
    name: str
    code: str


class DepartmentPatch(StrictModel):
    name: str | None = None


class MovePreview(StrictModel):
    new_parent_id: str


class MoveRequest(StrictModel):
    new_parent_id: str
    preview_id: str
    reason: str = ""


class MembershipCreate(StrictModel):
    person_id: str
    department_id: str
    valid_from: str | None = None


class MembershipTransferPreview(StrictModel):
    new_department_id: str
    effective_at: str


class TransferDecision(StrictModel):
    kind: Literal["ASSIGNMENT", "APPLICATION", "MAINTENANCE"]
    id: str
    action: Literal["RETAIN", "HANDOVER", "REVOKE"]
    recipient_id: str | None = None


class MembershipTransfer(StrictModel):
    preview_id: str
    new_department_id: str
    effective_at: str
    decisions: list[TransferDecision] = Field(default_factory=list)
    reason: str = ""


class AssignmentCreate(StrictModel):
    person_id: str
    role_id: str
    scope_kind: Literal["SELF", "DEPARTMENT", "ROOT"]
    scope_id: str
    include_descendants: bool = False
    valid_from: str | None = None
    valid_to: str | None = None


class UsageEvent(StrictModel):
    event_id: str
    execution_id: str | None = None
    tool_id: str
    version_id: str | None = None
    type: Literal["USE_SUCCEEDED", "AUTOMATION_RUN"]
    occurred_at: str
    person_id: str | None = None


class ReadAllRequest(StrictModel):
    through: str | None = None


class UsageExceptionResolve(StrictModel):
    action: Literal["accept", "reject"]
    reason: str | None = None
