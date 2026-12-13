"""Validation helpers for names, versions and URLs."""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

from ..errors import ApiError, invalid
from ..timeutil import parse_ts

CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
DEPARTMENT_CODE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,19}$")
SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def parse_time(
    value: str | None, tz: str, field: str, label: str = "时间"
):
    """Parse an RFC 3339 value and surface a contract 422 instead of a 500."""
    if value is None or value == "":
        return None
    try:
        return parse_ts(value, tz)
    except (ValueError, TypeError) as exc:
        raise invalid(
            f"{label}必须为 RFC 3339 时间。",
            [{"path": field, "message": "时间格式不正确"}],
        ) from exc


def normalize_key(value: str) -> str:
    """Comparison key: NFKC, collapsed spaces, case folded."""
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized.casefold()


def _clean(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def validate_display_name(raw: str, *, label: str, max_len: int = 40) -> str:
    value = _clean(raw)
    if not value or len(value) > max_len or CONTROL_RE.search(raw):
        raise ApiError(
            422,
            "INVALID_NAME",
            f"{label}需为 1 至 {max_len} 个 Unicode 字符，且不能包含控制字符。",
            [{"path": "display_name", "message": f"请输入 1 至 {max_len} 个字符"}],
        )
    return value


def validate_role_name(raw: str) -> str:
    value = _clean(raw)
    if not value or len(value) > 40 or CONTROL_RE.search(raw):
        raise ApiError(
            422,
            "INVALID_ROLE_NAME",
            "角色名称需为 1 至 40 个 Unicode 字符，且不能包含控制字符。",
            [{"path": "display_name", "message": "请输入 1 至 40 个字符"}],
        )
    return value


def validate_domain_name(raw: str) -> str:
    value = _clean(raw)
    if not value or len(value) > 16 or CONTROL_RE.search(raw):
        raise ApiError(
            422,
            "INVALID_DOMAIN_NAME",
            "领域名称需为 1 至 16 个 Unicode 字符，且不能包含控制字符。",
            [{"path": "display_name", "message": "请输入 1 至 16 个字符"}],
        )
    if normalize_key(value) == normalize_key("全部领域"):
        raise ApiError(422, "INVALID_DOMAIN_NAME", "「全部领域」是保留名称。")
    return value


def validate_department_name(raw: str) -> str:
    value = _clean(raw)
    if not value or len(value) > 40 or CONTROL_RE.search(raw):
        raise ApiError(
            422,
            "INVALID_DEPARTMENT_NAME",
            "部门名称需为 1 至 40 个 Unicode 字符，且不能包含控制字符。",
            [{"path": "name", "message": "请输入 1 至 40 个字符"}],
        )
    if normalize_key(value) in {normalize_key("全部领域"), normalize_key("全部团队")}:
        raise ApiError(422, "INVALID_DEPARTMENT_NAME", "该名称为保留名称。")
    return value


def validate_department_code(raw: str) -> str:
    value = raw.strip().upper()
    if not DEPARTMENT_CODE_RE.match(value):
        raise ApiError(
            422,
            "INVALID_DEPARTMENT_CODE",
            "部门编码须以字母开头，可含大写字母、数字、下划线和短横线，长度 2 至 20。",
            [{"path": "code", "message": "编码格式不正确"}],
        )
    return value


def validate_semver(raw: str) -> str:
    value = raw.strip()
    if not SEMVER_RE.match(value):
        raise ApiError(
            422,
            "INVALID_SEMVER",
            "版本号须为三段非负整数，且无前导零，例如 1.0.0。",
            [{"path": "semver", "message": "版本号格式不正确"}],
        )
    return value


def semver_key(value: str) -> tuple[int, int, int]:
    match = SEMVER_RE.match(value or "")
    if not match:
        return (0, 0, 0)
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def normalize_tags(tags: list[str] | None, *, max_tags: int = 5, max_len: int = 20) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in tags or []:
        value = _clean(raw)
        if not value:
            continue
        if CONTROL_RE.search(raw) or len(value) > max_len:
            raise invalid(f"标签需为 1 至 {max_len} 个字符，且不能包含控制字符。", [{"path": "tags", "message": "标签格式不正确"}])
        key = normalize_key(value)
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
        if len(result) > max_tags:
            raise invalid(f"最多 {max_tags} 个标签。", [{"path": "tags", "message": "标签过多"}])
    return result


def validate_https_url(raw: str) -> str:
    value = raw.strip()
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise invalid("外链必须是有效的 HTTPS 地址。", [{"path": "source.https_url", "message": "请填写 https:// 开头的地址"}])
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise invalid("外链不能包含账号或口令。", [{"path": "source.https_url", "message": "请移除地址中的账号口令"}])
    return value


def require_text(raw: str | None, field: str, *, label: str, max_len: int = 5000) -> str:
    value = (raw or "").strip()
    if not value:
        raise invalid(f"{label}不能为空。", [{"path": field, "message": f"请填写{label}"}])
    if len(value) > max_len:
        raise invalid(f"{label}不能超过 {max_len} 个字符。", [{"path": field, "message": "内容过长"}])
    return value


def optional_text(raw: str | None, field: str, *, label: str, max_len: int = 5000) -> str:
    value = (raw or "").strip()
    if len(value) > max_len:
        raise invalid(f"{label}不能超过 {max_len} 个字符。", [{"path": field, "message": "内容过长"}])
    return value
