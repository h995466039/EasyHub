"""Artifact check semantics shared by publishing, approval and download."""

from __future__ import annotations

from ..config import Settings
from ..models import Artifact
from ..timeutil import iso

CODE_LABELS = {
    "NOT_CONNECTED": "未接入内容检查",
    "PENDING": "检查中",
    "PASSED": "通过",
    "FAILED": "未通过",
    "TIMEOUT": "检查超时",
}


def required_check_level(settings: Settings | None) -> str:
    """Return the minimum artifact check level for the active environment."""
    configured = (
        settings.file_check_level if settings else "BASIC"
    ).strip().upper()
    if settings is not None and settings.production:
        # Defence in depth for callers that construct Settings without validate().
        return "CONTENT"
    if configured not in {"BASIC", "CONTENT"}:
        return "CONTENT"
    return configured


def check_summary(artifact: Artifact | None, settings: Settings | None = None) -> dict:
    level = required_check_level(settings)
    revision = settings.file_check_policy_revision if settings else 1
    if artifact is None:
        return {
            "level": level,
            "state": "NOT_CONNECTED",
            "checked_at": None,
            "policy_revision": revision,
            "reason": "尚无附件",
        }
    artifact_level = artifact.check_level or "BASIC"
    state = artifact.check_state or "PENDING"
    reason = artifact.check_reason
    if artifact_level == "BASIC" and state == "PASSED" and not reason:
        reason = "基础格式检查通过，未做内容扫描"
    return {
        "level": artifact_level,
        "state": state,
        "checked_at": iso(artifact.checked_at, "UTC") if artifact.checked_at else None,
        "policy_revision": artifact.policy_revision or revision,
        "reason": reason,
    }


def artifact_payload(artifact: Artifact, settings: Settings | None = None) -> dict:
    return {
        "id": artifact.id,
        "filename": artifact.filename,
        "size_bytes": artifact.size_bytes,
        "sha256": artifact.sha256,
        "check_state": artifact.check_state,
        "check_level": artifact.check_level or "BASIC",
        "policy_revision": artifact.policy_revision or 1,
        "check_reason": artifact.check_reason,
        "check_summary": check_summary(artifact, settings),
    }


def artifact_ready(artifact: Artifact | None, settings: Settings | None = None) -> bool:
    """Whether the current policy accepts this artifact for listing/download."""
    if artifact is None or artifact.check_state != "PASSED":
        return False
    required = required_check_level(settings)
    level = artifact.check_level or "BASIC"
    if required == "CONTENT":
        if level != "CONTENT":
            return False
        return settings is None or artifact.policy_revision == settings.file_check_policy_revision
    return level in {"BASIC", "CONTENT"}
