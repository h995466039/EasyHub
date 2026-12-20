"""Business-readable version differences shared by preview and review."""

from __future__ import annotations

from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import KIND_MANIFEST_LABELS
from ..models import Artifact, Department, Domain, Tool, ToolVersion
from . import access
from .artifacts import check_summary


KIND_LABELS = {
    "SKILL": "技能（SKILL）",
    "MCP": "MCP 服务",
    "UTILITY": "小工具",
    "SCRIPT": "脚本",
}

AUDIENCE_MODE_LABELS = {
    "OWNER_ONLY": "本部门直接共享",
    "OWNER_TREE": "本部门及下级",
    "SELECTED": "指定部门",
    "ORG": "全组织",
}


def _snapshot(version: ToolVersion, tool: Tool) -> dict:
    def pick(field: str, default=None):
        value = getattr(version, field, None)
        return getattr(tool, field) if value is None else value

    return {
        "kind": pick("kind") or tool.kind,
        "name": pick("name") or "",
        "summary": pick("summary") or "",
        "instructions": pick("instructions") or "",
        "domain_id": version.domain_id if version.domain_id is not None else tool.domain_id,
        "tags": list(version.tags) if version.tags is not None else list(tool.tags or []),
        "icon_key": pick("icon_key") or "",
    }


def _source(
    db: OrmSession, tool: Tool, version: ToolVersion, settings: Settings | None
) -> dict | None:
    if not version.source_type:
        return None
    if version.source_type == "URL":
        return {"type": "URL", "https_url": version.https_url}
    artifact = db.get(Artifact, version.artifact_id) if version.artifact_id else None
    if artifact is None:
        return {"type": "FILE", "file": None}
    checks = check_summary(artifact, settings)
    return {
        "type": "FILE",
        "filename": artifact.filename,
        "size_bytes": artifact.size_bytes,
        "sha256": artifact.sha256,
        "check_level": artifact.check_level or "BASIC",
        "check_state": artifact.check_state,
        "policy_revision": artifact.policy_revision,
        "check_summary": {
            "level": checks.get("level"),
            "state": checks.get("state"),
            "policy_revision": checks.get("policy_revision"),
            "reason": checks.get("reason"),
        },
    }


def _audience(
    db: OrmSession, tool: Tool, version: ToolVersion
) -> dict:
    owner_id = access.version_audience_owner(db, tool, version)
    summary = access.audience_summary(
        db,
        version.audience_mode,
        owner_id,
        list(version.audience_department_ids or []),
        revision=version.audience_revision or 1,
    )
    return {
        "mode": summary["mode"],
        "policy_version": summary["policy_version"],
        "direct_label": summary["direct_label"],
        "inherited_label": summary["inherited_label"],
        "reader_count": len(summary["direct_departments"])
        + len(summary["inherited_departments"]),
    }


def _human_size(value) -> str:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        return ""
    if value >= 1024 * 1024:
        human = f"{value / (1024 * 1024):.1f} MB"
    elif value >= 1024:
        human = f"{value / 1024:.1f} KB"
    else:
        human = f"{value} 字节"
    return f"{value} 字节（{human}）" if human != f"{value} 字节" else human


def _check_label(source: dict, artifact: dict | None = None) -> str:
    artifact = artifact or {}
    nested = source.get("check_summary")
    nested = nested if isinstance(nested, dict) else artifact.get("check_summary")
    nested = nested if isinstance(nested, dict) else {}
    state = nested.get("state") or source.get("check_state") or artifact.get("check_state")
    level = nested.get("level") or source.get("check_level") or artifact.get("check_level") or "BASIC"
    if state == "PASSED":
        return "内容检查通过" if level == "CONTENT" else "基础格式检查通过，未做内容扫描"
    if state == "PENDING":
        return "检查中"
    if state == "FAILED":
        return "检查未通过"
    if state == "TIMEOUT":
        return "检查超时"
    if state == "NOT_CONNECTED":
        return "尚未接入内容检查"
    return "待检查"


def _source_label(source) -> str:
    if not source:
        return "未设置来源"
    if not isinstance(source, dict):
        return _scalar_label(source) or "未设置来源"
    artifact = source.get("artifact")
    artifact = artifact if isinstance(artifact, dict) else {}
    source_type = str(source.get("type") or "").upper()
    url = source.get("https_url") or source.get("url")
    filename = source.get("filename") or artifact.get("filename")
    artifact_id = source.get("artifact_id") or artifact.get("id")
    if source_type == "URL" or (not source_type and url):
        return f"外链：{url}" if url else "外链：未填写链接"
    if source_type == "FILE" or source_type == "" and (filename or artifact_id):
        if not filename:
            return "文件：附件缺失或待上传（待检查）" if not artifact_id else "文件：未命名附件"
        details: list[str] = []
        size_bytes = source.get("size_bytes")
        if size_bytes is None:
            size_bytes = artifact.get("size_bytes")
        size = _human_size(size_bytes)
        if size:
            details.append(size)
        details.append(_check_label(source, artifact))
        sha256 = str(source.get("sha256") or artifact.get("sha256") or "")
        if sha256:
            details.append(f"SHA-256 {sha256[:12]}…" if len(sha256) > 12 else f"SHA-256 {sha256}")
        return f"文件：{filename}（{'；'.join(details)}）"
    return "未设置来源"


def _audience_label(audience) -> str:
    if not audience:
        return "未设置共享范围"
    if not isinstance(audience, dict):
        return _scalar_label(audience) or "未设置共享范围"
    nested = audience.get("summary")
    data = nested if isinstance(nested, dict) else audience
    mode = str(data.get("mode") or audience.get("mode") or "")
    direct_label = data.get("direct_label") or audience.get("direct_label")
    inherited_label = data.get("inherited_label") or audience.get("inherited_label")
    if not direct_label:
        departments = (
            data.get("direct_departments")
            or audience.get("departments")
            or []
        )
        names = [
            str(item.get("name"))
            for item in departments
            if isinstance(item, dict) and item.get("name")
        ]
        if names and mode != "ORG":
            direct_label = "、".join(names)
        else:
            direct_label = AUDIENCE_MODE_LABELS.get(mode, mode or "共享范围")
    text = str(direct_label)
    if inherited_label:
        text += f"；{inherited_label}"
    reader_count = data.get("reader_count")
    if reader_count is None and isinstance(nested, dict):
        reader_count = audience.get("reader_count")
    if reader_count is None:
        direct_departments = data.get("direct_departments")
        inherited_departments = data.get("inherited_departments")
        if isinstance(direct_departments, list) or isinstance(inherited_departments, list):
            reader_count = len(direct_departments or []) + len(inherited_departments or [])
    if isinstance(reader_count, int) and not isinstance(reader_count, bool):
        text += f"（共 {reader_count} 个可见部门）"
    return text


def _scalar_label(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def _business_value(field: str, value) -> str:
    if field == "source":
        return _source_label(value)
    if field == "audience":
        return _audience_label(value)
    if value is None or value == "":
        if field == "tags":
            return "无"
        if field == "icon_key":
            return "未设置"
        if field == "domain_id":
            return "未分类"
        return "未填写"
    if field == "tags":
        if not isinstance(value, (list, tuple, set)):
            return _scalar_label(value) or "无"
        items = [_scalar_label(item) for item in value]
        return "、".join(item for item in items if item) or "无"
    if field == "kind":
        return KIND_LABELS.get(str(value), str(value))
    if isinstance(value, (list, tuple, set)):
        items = [_scalar_label(item) for item in value]
        return "、".join(item for item in items if item) or "无"
    if isinstance(value, dict):
        for key in ("label", "display_name", "name"):
            if value.get(key):
                return str(value[key])
        values = [_scalar_label(item) for item in value.values()]
        return "、".join(item for item in values if item) or "业务信息已更新"
    return _scalar_label(value)


def _change(field: str, label: str, before, after) -> dict:
    return {
        "field": field,
        "label": label,
        "before": before,
        "after": after,
        "before_label": _business_value(field, before),
        "after_label": _business_value(field, after),
    }


def version_changes(
    db: OrmSession,
    tool: Tool,
    version: ToolVersion,
    settings: Settings | None = None,
) -> list[dict]:
    """Return stable, business-facing differences from the currently listed version."""
    current = db.get(ToolVersion, tool.current_version_id) if tool.current_version_id else None
    if current is None or current.id == version.id:
        return []
    before = _snapshot(current, tool)
    after = _snapshot(version, tool)
    changes: list[dict] = []
    for field, label in (
        ("kind", "类型声明"),
        ("name", "名称"),
        ("summary", "用途"),
        ("instructions", "说明"),
        ("tags", "标签"),
    ):
        left, right = before.get(field), after.get(field)
        if field == "tags":
            left, right = sorted(left or []), sorted(right or [])
        if left != right:
            changes.append(_change(field, label, left, right))
    if before.get("domain_id") != after.get("domain_id"):
        def domain_name(domain_id):
            domain = db.get(Domain, domain_id) if domain_id else None
            return domain.display_name if domain is not None else "未分类"

        changes.append(
            _change(
                "domain_id",
                "领域",
                domain_name(before.get("domain_id")),
                domain_name(after.get("domain_id")),
            )
        )
    if before.get("icon_key") != after.get("icon_key"):
        changes.append(
            _change(
                "icon_key",
                "图标",
                before.get("icon_key"),
                after.get("icon_key"),
            )
        )
    if (current.change_note or "") != (version.change_note or ""):
        changes.append(
            _change(
                "change_note",
                "更新内容",
                current.change_note or "",
                version.change_note or "",
            )
        )
    old_source = _source(db, tool, current, settings)
    new_source = _source(db, tool, version, settings)
    if old_source != new_source:
        changes.append(
            _change(
                "source",
                "文件或外链来源及检查状态",
                old_source,
                new_source,
            )
        )
    old_manifest = dict(current.manifest or {})
    new_manifest = dict(version.manifest or {})
    labels: dict[str, str] = {}
    for kind_labels in KIND_MANIFEST_LABELS.values():
        labels.update(kind_labels)
    for key in dict.fromkeys(
        list(old_manifest) + list(new_manifest) + list(KIND_MANIFEST_LABELS.get(after["kind"], {}))
    ):
        left = old_manifest.get(key)
        right = new_manifest.get(key)
        if left != right:
            changes.append(
                _change(
                    f"manifest.{key}",
                    labels.get(key, "接入要求"),
                    left,
                    right,
                )
            )
    old_audience = _audience(db, tool, current)
    new_audience = _audience(db, tool, version)
    if old_audience != new_audience:
        changes.append(
            _change(
                "audience",
                "共享范围",
                old_audience,
                new_audience,
            )
        )
    return changes
