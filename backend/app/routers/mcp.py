"""Minimal Easy Hub MCP Server (Streamable HTTP, JSON-RPC 2.0).

This endpoint exposes the same catalog queries as REST with the same
authorization checks. It never executes employee-published MCP resources and
never opens publishing, approvals or reviews.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..constants import METRIC_DEFINITIONS
from ..deps import get_db, get_optional_person, get_settings
from ..errors import ApiError, not_found
from ..models import Application, Department, Person, Tool, ToolVersion
from ..security import application_from_key, application_key_from_headers
from ..schemas import ApplicationDownload, VersionRef
from ..serializers import tool_detail, version_payload
from ..services import access, catalog, delegation, orgtree, pagination
from ..services.catalog_query import query_tools
from ..services.validation import semver_key
from ..timeutil import iso, now_utc
from .applications import (
    _active_grants,
    _app_consumer,
    _app_consumer_allows,
    _app_tool_visible,
    _grant_departments,
    app_create_download,
    app_list_tools,
    app_tool_detail,
    app_tool_versions,
)
from .downloads import create_download
from .rankings import get_rankings
from .statistics import get_statistics

router = APIRouter(tags=["mcp"])

PROTOCOL_VERSION = "2025-03-26"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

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
                "owner_dept_id": {"type": "string"},
                "domain_id": {"type": "string"},
                "author_id": {"type": "string"},
                "tag": {"type": "string"},
                "min_rating": {"type": "number", "minimum": 0, "maximum": 5},
                "limited_only": {"type": "boolean"},
                "sort": {"type": "string", "enum": ["score", "downloads", "rating", "favorites", "updated_at"]},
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
                "period_mode": {
                    "type": "string",
                    "enum": [
                        "current",
                        "period",
                        "natural_week",
                        "natural_month",
                        "natural_quarter",
                        "natural_year",
                        "custom",
                    ],
                },
                "direction": {
                    "type": "string",
                    "enum": ["provider", "consumer"],
                },
                "department_id": {"type": "string"},
                "domain_id": {"type": "string"},
                "cursor": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100},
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
                "period_mode": {
                    "type": "string",
                    "enum": [
                        "period",
                        "natural_week",
                        "natural_month",
                        "natural_quarter",
                        "natural_year",
                        "custom",
                    ],
                },
                "group_by": {
                    "type": "string",
                    "enum": ["department", "domain", "tool", "day", "flow"],
                },
                "department_id": {"type": "string"},
                "tool_id": {"type": "string"},
                "version_id": {"type": "string"},
                "domain_id": {"type": "string"},
                "flow_only": {"type": "boolean"},
            },
            "required": ["metric"],
            "additionalProperties": False,
        },
    },
}

TOOL_PERMISSIONS = {
    "search_tools": "tools.read",
    "get_tool_detail": "tools.read",
    "list_tool_versions": "tools.read",
    "get_download_link": "tools.download",
    "list_departments": "departments.read",
    "get_rankings": "rankings.read",
    "get_statistics": "statistics.read",
}

DIRECTORY_CAPABILITIES = {"departments.read", "directory.read"}


def _capability_allows_tool(name: str, capabilities: set[str]) -> bool:
    required = TOOL_PERMISSIONS.get(name)
    if required == "departments.read":
        return bool(capabilities & DIRECTORY_CAPABILITIES)
    return required in capabilities if required is not None else False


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


def _error(request_id: str, message: str, code: str = "MCP_ERROR") -> dict:
    return _result(
        {"code": code, "message": message, "request_id": request_id},
        is_error=True,
    )


def _require_app_enabled(app: Application) -> None:
    if app.status == "REVOKED":
        raise ApiError(403, "APP_DISABLED", "应用已撤销。")
    if app.status == "PAUSED":
        raise ApiError(403, "APP_DISABLED", "应用已暂停。")
    if app.status != "ACTIVE":
        raise ApiError(403, "APPLICATION_NOT_APPROVED", "应用尚未获得独立批准。")
    if app.valid_to is not None and app.valid_to <= now_utc():
        raise ApiError(403, "APP_EXPIRED", "应用授权已过期。")


def _app_capabilities(
    db: OrmSession,
    request: Request,
    app: Application,
    settings: Settings,
) -> set[str]:
    grants = _active_grants(db, app)
    declared = set(app.scopes or [])
    resolved = delegation.resolve(
        db,
        headers=request.headers,
        app=app,
        grants=grants,
        settings=settings,
        required_scope=None,
    )
    if resolved is not None:
        effective = resolved.grants
    else:
        effective = [
            grant
            for grant in grants
            if app.department_id in _grant_departments(db, app, grant)
        ]
    return {
        scope
        for grant in effective
        for scope in (grant.scopes or [])
        if scope in declared
    }


def _tool_for(
    db: OrmSession,
    person: Person,
    tool_id: str,
    app: Application | None = None,
    *,
    scope: str = "tools.read",
    consumer_department_id: str | None = None,
) -> Tool:
    tool = db.get(Tool, tool_id)
    if tool is None or tool.org_id != person.org_id:
        raise not_found()
    department = access.primary_department(db, person)
    if app is not None:
        if not _app_tool_visible(
            db,
            app,
            tool,
            _active_grants(db, app),
            scope=scope,
            consumer_department_id=consumer_department_id,
        ):
            raise not_found()
    elif not access.tool_visible(db, tool, person, department):
        raise not_found()
    return tool


def _call(
    name: str,
    arguments: dict,
    db: OrmSession,
    person: Person,
    settings: Settings,
    request: Request,
    app: Application | None = None,
) -> dict:
    if app is not None:
        _require_app_enabled(app)
        grants = _active_grants(db, app)
    else:
        grants = []

    def app_scope(
        scope: str,
    ) -> tuple[Person, Department, set[str], SimpleNamespace, list]:
        context = _app_consumer(
            db,
            request,
            app,  # type: ignore[arg-type]
            grants,
            settings,
            scope=scope,
        )
        if scope not in (app.scopes or []) or not _app_consumer_allows(
            db,
            app,  # type: ignore[arg-type]
            context.grants,
            context.person,
            context.department,
            scope,
            delegated=context.delegated,
        ):
            raise ApiError(
                403,
                "SCOPE_DENIED",
                "当前应用或委托主体没有该工具所需的授权。",
            )
        if context.delegated:
            scoped_ids = {context.department.id}
        else:
            scoped_ids: set[str] = set()
            for grant in context.grants:
                if scope not in (grant.scopes or []):
                    continue
                departments = access.audience_departments(
                    db,
                    grant.audience_mode,
                    app.department_id,  # type: ignore[union-attr]
                    list(grant.audience_department_ids or []),
                )
                if app.department_id in departments:  # type: ignore[union-attr]
                    scoped_ids.update(departments)
        identity = (
            f"app:{app.id}:{scope}:{context.person.id}:"
            f"{context.department.id}:{context.delegation_id or 'owner'}:"
            f"{','.join(sorted(scoped_ids))}"
        )
        assignment = SimpleNamespace(
            id=identity,
            org_id=app.org_id,  # type: ignore[union-attr]
            scope_kind="APPLICATION",
            scope_id=app.id,  # type: ignore[union-attr]
            include_descendants=False,
        )
        return (
            context.person,
            context.department,
            scoped_ids,
            assignment,
            context.grants,
        )

    if app is not None and name == "search_tools":
        return app_list_tools(
            app.id,
            request,
            db,
            settings,
            q=arguments.get("q"),
            kind=arguments.get("kind"),
            owner_dept_id=arguments.get("owner_dept_id"),
            domain_id=arguments.get("domain_id"),
            author_id=arguments.get("author_id"),
            tag=arguments.get("tag"),
            min_rating=arguments.get("min_rating"),
            limited_only=arguments.get("limited_only", False),
            sort=arguments.get("sort", "score"),
            cursor=arguments.get("cursor"),
            limit=arguments.get("limit"),
        )
    if app is not None and name == "get_tool_detail":
        return app_tool_detail(
            app.id,
            arguments["tool_id"],
            request,
            db,
            settings,
        )
    if app is not None and name == "list_tool_versions":
        return app_tool_versions(
            app.id,
            arguments["tool_id"],
            request,
            db,
            settings,
        )
    if app is not None and name == "get_download_link":
        return app_create_download(
            app.id,
            arguments["tool_id"],
            ApplicationDownload(version_id=arguments["version_id"]),
            request,
            db,
            settings,
        )

    if name in {"search_tools", "get_tool_detail", "list_tool_versions"} and app is None:
        if not access.permission_assignments(db, person, "tools.read"):
            raise ApiError(403, "FORBIDDEN", "当前身份没有工具读取权限。")
    if name == "search_tools":
        tools = catalog.visible_listed(db, person, access.primary_department(db, person))
        (window, next_cursor), total = query_tools(db, tools, person=person, q=arguments.get("q"), kind=arguments.get("kind"), owner_dept_id=arguments.get("owner_dept_id"), domain_id=arguments.get("domain_id"), author_id=arguments.get("author_id"), tag=arguments.get("tag"), min_rating=arguments.get("min_rating"), limited_only=arguments.get("limited_only", False), sort=arguments.get("sort", "score"), cursor=arguments.get("cursor"), limit=arguments.get("limit"), fingerprint_kind="mcp.search")
        return {
            "items": [
                {
                    "id": tool.id,
                    "name": tool.name,
                    "kind": tool.kind,
                    "summary": tool.summary,
                    "tags": list(tool.tags or []),
                    "updated_at": iso(tool.updated_at, settings.time_zone),
                }
                for tool in window
            ],
            "next_cursor": next_cursor,
            "total": total,
        }
    if name == "get_tool_detail":
        tool = _tool_for(db, person, arguments["tool_id"])
        return tool_detail(db, tool, person, settings.time_zone, settings=settings)
    if name == "list_tool_versions":
        tool = _tool_for(db, person, arguments["tool_id"])
        department = access.primary_department(db, person)
        versions = list(
            version
            for version in db.scalars(
                select(ToolVersion).where(
                    ToolVersion.tool_id == tool.id, ToolVersion.state == "APPROVED"
                )
            ).all()
            if access.version_visible(db, tool, version, person, department)
        )
        versions.sort(key=lambda version: semver_key(version.semver or "0.0.0"), reverse=True)
        return {
            "items": [
                version_payload(
                    db,
                    tool,
                    version,
                    person,
                    settings.time_zone,
                    settings=settings,
                )
                for version in versions
            ],
            "next_cursor": None,
            "total": len(versions),
        }
    if name == "get_download_link":
        tool = _tool_for(db, person, arguments["tool_id"])
        return create_download(
            tool.id,
            VersionRef(version_id=arguments["version_id"]),
            request,
            db,
            person,
            settings,
        )
    if name == "list_departments":
        if app is not None:
            consumer, department, scoped_ids, _assignment, _effective_grants = app_scope(
                "departments.read"
            )
            departments = [
                row
                for row in orgtree.all_departments(db, app.org_id)
                if row.status == "ACTIVE" and row.id in scoped_ids
            ]
            if arguments.get("parent_id"):
                departments = [
                    row
                    for row in departments
                    if row.parent_id == arguments["parent_id"]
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
                ],
                "next_cursor": None,
                "total": len(departments),
            }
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
            ],
            "next_cursor": None,
            "total": len(departments),
        }
    if name == "get_rankings":
        entity = arguments.get("entity", "tool")
        metric = arguments.get("metric", "contribution")
        period_mode = arguments.get("period_mode") or (
            "period" if (arguments.get("from") or arguments.get("to")) else "current"
        )
        if app is not None:
            (
                consumer,
                department,
                scoped_ids,
                assignment,
                effective_grants,
            ) = app_scope("rankings.read")
            tool_ids = {
                tool.id
                for tool in db.scalars(
                    select(Tool).where(
                        Tool.org_id == app.org_id,
                        Tool.status == "LISTED",
                    )
                ).all()
                if _app_tool_visible(
                    db,
                    app,
                    tool,
                    effective_grants,
                    scope="rankings.read",
                    consumer_department_id=department.id,
                )
            }
            prior = getattr(request.state, "mcp_scope_context", None)
            request.state.mcp_scope_context = {
                "resource": "rankings",
                "assignment": assignment,
                "scope_ids": scoped_ids,
                "label": f"{app.name} · 授权范围",
                "tool_ids": tool_ids,
            }
            try:
                return get_rankings(
                    request=request,
                    entity=entity,
                    metric=metric,
                    from_=arguments.get("from"),
                    to=arguments.get("to"),
                    department_id=arguments.get("department_id"),
                    domain_id=arguments.get("domain_id"),
                    direction=arguments.get("direction"),
                    period_mode=period_mode,
                    cursor=arguments.get("cursor"),
                    limit=arguments.get("limit", 20),
                    db=db,
                    person=consumer,
                    settings=settings,
                )
            finally:
                if prior is None:
                    delattr(request.state, "mcp_scope_context")
                else:
                    request.state.mcp_scope_context = prior
        assignment = access.require_permission(
            db,
            person,
            "rankings.read",
            assignment_id=request.headers.get("X-Assignment-Id"),
        )
        proxy = SimpleNamespace(
            headers={"X-Assignment-Id": assignment.id},
            app=request.app,
            state=SimpleNamespace(),
        )
        return get_rankings(
            request=proxy,  # type: ignore[arg-type]
            entity=entity,
            metric=metric,
            from_=arguments.get("from"),
            to=arguments.get("to"),
            department_id=arguments.get("department_id"),
            domain_id=arguments.get("domain_id"),
            direction=arguments.get("direction"),
            period_mode=period_mode,
            cursor=arguments.get("cursor"),
            limit=arguments.get("limit", 20),
            db=db,
            person=person,
            settings=settings,
        )
    if name == "get_statistics":
        if arguments.get("metric") not in METRIC_DEFINITIONS:
            raise ApiError(422, "VALIDATION_ERROR", "未知指标。")
        if app is not None:
            (
                consumer,
                department,
                scoped_ids,
                assignment,
                effective_grants,
            ) = app_scope("statistics.read")
            tool_ids = {
                tool.id
                for tool in db.scalars(
                    select(Tool).where(
                        Tool.org_id == app.org_id,
                        Tool.status == "LISTED",
                    )
                ).all()
                if _app_tool_visible(
                    db,
                    app,
                    tool,
                    effective_grants,
                    scope="statistics.read",
                    consumer_department_id=department.id,
                )
            }
            prior = getattr(request.state, "mcp_scope_context", None)
            request.state.mcp_scope_context = {
                "resource": "statistics",
                "assignment": assignment,
                "scope_ids": scoped_ids,
                "tool_ids": tool_ids,
                "label": f"{app.name} · 授权范围",
            }
            try:
                return get_statistics(
                    request=request,
                    metric=arguments["metric"],
                    from_=arguments.get("from"),
                    to=arguments.get("to"),
                    period_mode=arguments.get("period_mode", "period"),
                    direction=arguments.get("direction", "provider"),
                    group_by=arguments.get("group_by"),
                    department_id=arguments.get("department_id"),
                    tool_id=arguments.get("tool_id"),
                    version_id=arguments.get("version_id"),
                    domain_id=arguments.get("domain_id"),
                    flow_only=bool(arguments.get("flow_only", False)),
                    db=db,
                    person=consumer,
                    settings=settings,
                )
            finally:
                if prior is None:
                    delattr(request.state, "mcp_scope_context")
                else:
                    request.state.mcp_scope_context = prior
        assignment = access.require_permission(
            db,
            person,
            "statistics.read",
            assignment_id=request.headers.get("X-Assignment-Id"),
        )
        proxy = SimpleNamespace(
            headers={"X-Assignment-Id": assignment.id},
            app=request.app,
            state=SimpleNamespace(),
        )
        return get_statistics(
            request=proxy,  # type: ignore[arg-type]
            metric=arguments["metric"],
            from_=arguments.get("from"),
            to=arguments.get("to"),
            period_mode=arguments.get("period_mode", "period"),
            direction=arguments.get("direction", "provider"),
            group_by=arguments.get("group_by"),
            department_id=arguments.get("department_id"),
            tool_id=arguments.get("tool_id"),
            version_id=arguments.get("version_id"),
            domain_id=arguments.get("domain_id"),
            flow_only=bool(arguments.get("flow_only", False)),
            db=db,
            person=person,
            settings=settings,
        )
    raise ApiError(404, "MCP_UNKNOWN_TOOL", "未知的 MCP 工具。")


def _business_error(
    response: Response,
    request: Request,
    jsonrpc_id,
    message: str,
    code: str,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or "req_unknown"
    headers = {
        "X-MCP-Business-Error": "1",
        "X-Request-Id": request_id,
    }
    response.headers.update(headers)
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": jsonrpc_id,
            "result": _error(request_id, message, code),
        },
        headers=headers,
    )


def _protocol_error(
    response: Response,
    request: Request,
    jsonrpc_id,
    code: int,
    message: str,
    protocol_code: str = "MCP_PROTOCOL_ERROR",
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None) or "req_unknown"
    response.headers["X-Request-Id"] = request_id
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": jsonrpc_id,
            "error": {
                "code": code,
                "message": message,
                "data": {
                    "code": protocol_code,
                    "request_id": request_id,
                },
            },
        },
        headers={"X-Request-Id": request_id},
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
    raw_params = payload.get("params")
    raw_app_key = application_key_from_headers(request.headers)
    app = application_from_key(db, raw_app_key)
    if raw_app_key and app is None:
        return _business_error(
            response,
            request,
            request_id,
            "应用密钥无效或应用已停用。",
            "APP_UNAUTHENTICATED",
        )
    if app is not None:
        person = db.get(Person, app.owner_id)
        if person is None:
            return _business_error(
                response,
                request,
                request_id,
                "应用负责人不存在。",
                "APP_OWNER_MISSING",
            )
        try:
            _require_app_enabled(app)
        except ApiError as exc:
            return _business_error(
                response,
                request,
                request_id,
                exc.message,
                exc.code,
            )

    if method is not None and not isinstance(method, str):
        return _protocol_error(
            response,
            request,
            request_id,
            -32600,
            "method 必须为字符串。",
            "INVALID_REQUEST",
        )
    if raw_params is None:
        params = {}
    elif isinstance(raw_params, dict):
        params = raw_params
    else:
        return _protocol_error(
            response,
            request,
            request_id,
            -32602,
            "params 必须为对象。",
            "INVALID_PARAMS",
        )

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        negotiated_version = (
            requested_version
            if isinstance(requested_version, str)
            and requested_version in SUPPORTED_PROTOCOL_VERSIONS
            else PROTOCOL_VERSION
        )
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "protocolVersion": negotiated_version,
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
                response,
                request,
                request_id,
                "请先通过企业身份登录。",
                "UNAUTHENTICATED",
            )
        if app is not None:
            try:
                _require_app_enabled(app)
                capabilities = _app_capabilities(db, request, app, settings)
            except ApiError as exc:
                return _business_error(
                    response,
                    request,
                    request_id,
                    exc.message,
                    exc.code,
                )
        else:
            capabilities = set(access.permission_keys_for(db, person))
        visible_tools = []
        for name, meta in TOOL_SCHEMAS.items():
            if not _capability_allows_tool(name, capabilities):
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
        return _protocol_error(
            response,
            request,
            request_id,
            -32601,
            "Method not found",
            "METHOD_NOT_FOUND",
        )
    if person is None:
        return _business_error(
            response,
            request,
            request_id,
            "请先通过企业身份登录。",
            "UNAUTHENTICATED",
        )
    name = params.get("name")
    if not isinstance(name, str) or not name:
        return _protocol_error(
            response,
            request,
            request_id,
            -32602,
            "工具名称必须为非空字符串。",
            "INVALID_PARAMS",
        )
    raw_arguments = params.get("arguments")
    if raw_arguments is None:
        arguments = {}
    elif not isinstance(raw_arguments, dict):
        return _business_error(
            response,
            request,
            request_id,
            "arguments 必须为对象。",
            "INVALID_ARGUMENTS",
        )
    else:
        arguments = raw_arguments
    schema = TOOL_SCHEMAS.get(name)
    if schema is None:
        return _business_error(
            response,
            request,
            request_id,
            "未知的 MCP 工具。",
            "MCP_UNKNOWN_TOOL",
        )
    if app is not None:
        try:
            capabilities = _app_capabilities(db, request, app, settings)
        except ApiError as exc:
            return _business_error(
                response,
                request,
                request_id,
                exc.message,
                exc.code,
            )
        if not _capability_allows_tool(name, capabilities):
            return _business_error(
                response,
                request,
                request_id,
                "当前应用或委托主体没有该 MCP 工具所需的授权。",
                "SCOPE_DENIED",
            )
    allowed = set(schema["inputSchema"].get("properties", {}))
    unknown = set(arguments) - allowed
    if unknown:
        return _business_error(
            response,
            request,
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
            request,
            request_id,
            f"缺少参数：{', '.join(missing)}",
            "INVALID_ARGUMENTS",
        )
    properties = schema["inputSchema"].get("properties", {})
    for key, value in arguments.items():
        rule = properties.get(key, {})
        expected = rule.get("type")
        valid_type = True
        if expected == "string":
            valid_type = isinstance(value, str)
        elif expected == "integer":
            valid_type = isinstance(value, int) and not isinstance(value, bool)
        elif expected == "number":
            valid_type = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif expected == "boolean":
            valid_type = isinstance(value, bool)
        if not valid_type:
            return _business_error(
                response,
                request,
                request_id,
                f"参数 {key} 类型不正确。",
                "INVALID_ARGUMENTS",
            )
        if "enum" in rule and value not in rule["enum"]:
            return _business_error(
                response,
                request,
                request_id,
                f"参数 {key} 不在允许的取值范围内。",
                "INVALID_ARGUMENTS",
            )
        if "minimum" in rule and value < rule["minimum"]:
            return _business_error(
                response,
                request,
                request_id,
                f"参数 {key} 小于允许的最小值。",
                "INVALID_ARGUMENTS",
            )
        if "maximum" in rule and value > rule["maximum"]:
            return _business_error(
                response,
                request,
                request_id,
                f"参数 {key} 大于允许的最大值。",
                "INVALID_ARGUMENTS",
            )
    try:
        data = _call(name, arguments, db, person, settings, request, app)
    except ApiError as exc:
        return _business_error(
            response,
            request,
            request_id,
            exc.message,
            exc.code,
        )
    return {"jsonrpc": "2.0", "id": request_id, "result": _result(data)}
