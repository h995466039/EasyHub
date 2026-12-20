"""Minimal Easy Hub MCP Server (Streamable HTTP, JSON-RPC 2.0).

This endpoint exposes the same catalog queries as REST with the same
authorization checks. It never executes employee-published MCP resources and
never opens publishing, approvals or reviews.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_db, get_optional_person, get_settings
from ..errors import ApiError, not_found
from ..models import Person, Tool, ToolVersion
from ..schemas import VersionRef
from ..serializers import tool_detail, version_payload
from ..services import access, catalog, orgtree, pagination
from .downloads import create_download
from .rankings import get_rankings

router = APIRouter(tags=["mcp"])

PROTOCOL_VERSION = "2025-03-26"

TOOL_SCHEMAS: dict[str, dict] = {
    "search_tools": {
        "description": "检索当前身份获准访问的工具。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string"},
                "kind": {"type": "string", "enum": ["SKILL", "MCP", "UTILITY", "SCRIPT"]},
                "cursor": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            "additionalProperties": False,
        },
    },
    "get_tool_detail": {
        "description": "查看单个工具说明、环境、维护方和可用动作。",
        "inputSchema": {
            "type": "object",
            "properties": {"tool_id": {"type": "string"}},
            "required": ["tool_id"],
            "additionalProperties": False,
        },
    },
    "list_tool_versions": {
        "description": "列出工具已批准且可见的版本。",
        "inputSchema": {
            "type": "object",
            "properties": {"tool_id": {"type": "string"}},
            "required": ["tool_id"],
            "additionalProperties": False,
        },
    },
    "get_download_link": {
        "description": "申请短时受保护下载引用，不返回存储地址。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tool_id": {"type": "string"},
                "version_id": {"type": "string"},
            },
            "required": ["tool_id", "version_id"],
            "additionalProperties": False,
        },
    },
    "list_departments": {
        "description": "列出获准的组织目录，不包含员工名册。",
        "inputSchema": {
            "type": "object",
            "properties": {"parent_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    "get_rankings": {
        "description": "按实体与指标查询榜单，口径与 REST 一致。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entity": {"type": "string", "enum": ["tool", "person", "department"]},
                "metric": {"type": "string"},
                "from": {"type": "string"},
                "to": {"type": "string"},
            },
            "required": ["entity", "metric"],
            "additionalProperties": False,
        },
    },
    "get_statistics": {
        "description": "查询指标口径、分子分母与数据质量。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "metric": {"type": "string"},
                "direction": {"type": "string", "enum": ["provider", "consumer"]},
                "from": {"type": "string"},
                "to": {"type": "string"},
            },
            "required": ["metric"],
            "additionalProperties": False,
        },
    },
}


def _result(payload: dict, *, is_error: bool = False) -> dict:
    result = {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, ensure_ascii=False),
            }
        ],
        "structuredContent": payload,
    }
    if is_error:
        result["isError"] = True
    return result


def _error(message: str, code: str = "MCP_ERROR") -> dict:
    return _result({"code": code, "message": message}, is_error=True)


def _tool_for(db: OrmSession, person: Person, tool_id: str) -> Tool:
    tool = db.get(Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    department = access.primary_department(db, person)
    if not access.tool_visible(db, tool, person, department):
        raise not_found()
    return tool


def _call(
    name: str,
    arguments: dict,
    db: OrmSession,
    person: Person,
    settings: Settings,
    request: Request,
) -> dict:
    if name in {"search_tools", "get_tool_detail", "list_tool_versions"}:
        if not access.permission_assignments(db, person, "tools.read"):
            raise ApiError(403, "FORBIDDEN", "当前身份没有工具读取权限。")
    if name == "search_tools":
        department = access.primary_department(db, person)
        tools = catalog.visible_listed(db, person, department)
        if arguments.get("kind"):
            tools = [tool for tool in tools if tool.kind == arguments["kind"]]
        if arguments.get("q"):
            from ..services.validation import normalize_key

            terms = [normalize_key(part) for part in arguments["q"].split() if part.strip()]
            tools = [
                tool
                for tool in tools
                if all(
                    term
                    in " ".join([tool.name, tool.summary, " ".join(tool.tags or [])]).casefold()
                    for term in terms
                )
            ]
        tools.sort(key=lambda tool: tool.id)
        fp = pagination.fingerprint(kind="mcp.search", person=person.id, q=arguments.get("q"), kind_filter=arguments.get("kind"))
        window, next_cursor = pagination.paginate(
            tools, arguments.get("cursor"), fp, arguments.get("limit")
        )
        return {
            "items": [
                {
                    "id": tool.id,
                    "name": tool.name,
                    "kind": tool.kind,
                    "summary": tool.summary,
                    "tags": list(tool.tags or []),
                    "updated_at": __import__("app.timeutil", fromlist=["iso"]).iso(
                        tool.updated_at, settings.time_zone
                    ),
                }
                for tool in window
            ],
            "next_cursor": next_cursor,
        }
    if name == "get_tool_detail":
        tool = _tool_for(db, person, arguments["tool_id"])
        return tool_detail(db, tool, person, settings.time_zone)
    if name == "list_tool_versions":
        tool = _tool_for(db, person, arguments["tool_id"])
        department = access.primary_department(db, person)
        versions = [
            version
            for version in db.scalars(
                select(ToolVersion).where(
                    ToolVersion.tool_id == tool.id, ToolVersion.state == "APPROVED"
                )
            ).all()
            if access.version_visible(db, tool, version, person, department)
        ]
        return {
            "items": [
                version_payload(db, tool, version, person, settings.time_zone)
                for version in versions
            ],
            "next_cursor": None,
        }
    if name == "get_download_link":
        tool = _tool_for(db, person, arguments["tool_id"])
        from types import SimpleNamespace

        payload = create_download(
            tool.id,
            VersionRef(version_id=arguments["version_id"]),
            request=SimpleNamespace(headers={}),
            db=db,
            person=person,
            settings=settings,
        )
        return payload
    if name == "list_departments":
        assignment = access.require_any_permission(
            db,
            person,
            ("departments.read", "directory.read"),
            assignment_id=request.headers.get("X-Assignment-Id"),
        )
        departments = orgtree.all_departments(db, person.org_id)
        allowed = access.assignment_scope_departments(db, assignment, departments)
        departments = [
            row
            for row in departments
            if row.status == "ACTIVE" and row.id in allowed
        ]
        if arguments.get("parent_id"):
            departments = [
                row for row in departments if row.parent_id == arguments["parent_id"]
            ]
        return {
            "items": [
                {
                    "id": row.id,
                    "name": row.name,
                    "parent_id": row.parent_id,
                    "path_ids": list(row.path_ids or []),
                }
                for row in departments
            ]
        }
    if name == "get_rankings":
        return get_rankings(
            request=request,
            entity=arguments.get("entity", "tool"),
            metric=arguments.get("metric", "contribution"),
            from_=arguments.get("from"),
            to=arguments.get("to"),
            department_id=None,
            domain_id=None,
            period_mode=(
                "period"
                if (arguments.get("from") or arguments.get("to"))
                else "current"
            ),
            cursor=None,
            limit=20,
            db=db,
            person=person,
            settings=settings,
        )
    if name == "get_statistics":
        from .statistics import _measure
        from ..constants import METRIC_DEFINITIONS
        from ..timeutil import iso, now_utc, period_bounds

        if arguments.get("metric") not in METRIC_DEFINITIONS:
            raise ApiError(422, "VALIDATION_ERROR", "未知指标。")
        assignment = next(
            (
                row
                for row in access.permission_assignments(db, person, "statistics.read")
            ),
            None,
        )
        if assignment is None:
            raise ApiError(403, "FORBIDDEN", "当前身份无权查询统计。")
        start, end = period_bounds(arguments.get("from"), arguments.get("to"), settings.time_zone, default_days=7)
        scope_ids = access.assignment_scope_departments(db, assignment)
        measured = _measure(
            db,
            org_id=person.org_id,
            scope_ids=scope_ids,
            direction=arguments.get("direction", "provider"),
            start=start,
            end=end,
            metric=arguments["metric"],
            tool_ids=None,
            settings=settings,
        )
        definition = METRIC_DEFINITIONS[arguments["metric"]]
        return {
            "metric": arguments["metric"],
            "label": definition["label"],
            "definition": definition["definition"],
            "source": definition["source"],
            "deduplication": definition["deduplication"],
            "from": iso(start, settings.time_zone),
            "to": iso(end, settings.time_zone),
            "time_zone": settings.time_zone,
            "as_of": iso(now_utc(), settings.time_zone),
            "direction": arguments.get("direction", "provider"),
            "rule_version": "v1",
            **measured,
        }
    raise ApiError(404, "MCP_UNKNOWN_TOOL", "未知的 MCP 工具。")


def _business_error(response: Response, request_id, message: str, code: str) -> JSONResponse:
    response.headers["X-MCP-Business-Error"] = "1"
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": _error(message, code),
        },
        headers={"X-MCP-Business-Error": "1"},
    )


def _protocol_error(response: Response, request_id, code: int, message: str) -> JSONResponse:
    response.headers["X-MCP-Business-Error"] = "1"
    return JSONResponse(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}},
        headers={"X-MCP-Business-Error": "1"},
    )


@router.post("/mcp")
def mcp_endpoint(
    payload: dict,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    method = payload.get("method")
    request_id = payload.get("id")
    params = payload.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "easy-hub", "version": "1.0.0"},
            },
        }
    if method in {"notifications/initialized", "notifications/cancelled"}:
        return Response(status_code=202)
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method == "tools/list":
        if person is None:
            return _business_error(
                response, request_id, "请先通过企业身份登录。", "UNAUTHENTICATED"
            )
        capabilities = set(access.permission_keys_for(db, person))
        required = {
            "search_tools": "tools.read",
            "get_tool_detail": "tools.read",
            "list_tool_versions": "tools.read",
            "get_download_link": "tools.download",
            "list_departments": "departments.read",
            "get_rankings": "rankings.read",
            "get_statistics": "statistics.read",
        }
        visible_tools = []
        for name, meta in TOOL_SCHEMAS.items():
            permission = required.get(name)
            if permission == "departments.read":
                allowed = bool(capabilities & {"departments.read", "directory.read"})
            elif permission:
                allowed = permission in capabilities
            else:
                allowed = True
            if not allowed:
                continue
            visible_tools.append(
                {"name": name, "description": meta["description"], "inputSchema": meta["inputSchema"]}
            )
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {"tools": visible_tools},
        }
    if method != "tools/call":
        return _protocol_error(response, request_id, -32601, "Method not found")
    if person is None:
        return _business_error(
            response, request_id, "请先通过企业身份登录。", "UNAUTHENTICATED"
        )
    name = params.get("name")
    arguments = params.get("arguments") or {}
    schema = TOOL_SCHEMAS.get(name or "")
    if schema is None:
        return _business_error(
            response, request_id, "未知的 MCP 工具。", "MCP_UNKNOWN_TOOL"
        )
    allowed = set(schema["inputSchema"].get("properties", {}))
    unknown = set(arguments) - allowed
    if unknown:
        return _business_error(
            response,
            request_id,
            f"不支持的参数：{', '.join(sorted(unknown))}",
            "INVALID_ARGUMENTS",
        )
    missing = [
        key
        for key in schema["inputSchema"].get("required", [])
        if key not in arguments
    ]
    if missing:
        return _business_error(
            response,
            request_id,
            f"缺少参数：{', '.join(missing)}",
            "INVALID_ARGUMENTS",
        )
    try:
        data = _call(name, arguments, db, person, settings, request)
    except ApiError as exc:
        return _business_error(response, request_id, exc.message, exc.code)
    return {"jsonrpc": "2.0", "id": request_id, "result": _result(data)}
