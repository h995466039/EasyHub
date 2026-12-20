"""RA-AC-29 external MCP client verification over live HTTP.

The script creates and migrates an isolated MySQL database, starts its own
uvicorn process on 127.0.0.1:8034, drives MCP through the official Python SDK
(falling back to an independent httpx JSON-RPC client when the SDK is absent),
and writes a machine-readable verification report.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import httpx
import pymysql

try:
    from mcp import ClientSession
    from mcp.client.streamable_http import (
        create_mcp_http_client,
        streamable_http_client,
    )
    from mcp.client.session import LATEST_HANDSHAKE_VERSION

    MCP_SDK_AVAILABLE = True
    MCP_SDK_IMPORT_ERROR: str | None = None
except Exception as exc:
    ClientSession = None
    create_mcp_http_client = None
    streamable_http_client = None
    LATEST_HANDSHAKE_VERSION = None
    MCP_SDK_AVAILABLE = False
    MCP_SDK_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"


BACKEND = Path(__file__).resolve().parent.parent
REPORT_DEFAULT = BACKEND / "e2e" / "rectification" / "mcp_external_report.json"
STORAGE_DEFAULT = BACKEND / "var" / "mcp_external_storage"
EXPECTED_TOOLS = (
    "search_tools",
    "get_tool_detail",
    "list_tool_versions",
    "get_download_link",
    "list_departments",
    "get_rankings",
    "get_statistics",
)
APP_SCOPES = [
    "tools.read",
    "tools.download",
    "tools.open_link",
    "departments.read",
    "rankings.read",
    "statistics.read",
]


class VerificationError(RuntimeError):
    pass


class Recorder:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.checks: list[dict[str, Any]] = []

    def add(
        self,
        check_id: str,
        name: str,
        passed: bool,
        *,
        summary: dict[str, Any] | None = None,
        details: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        item: dict[str, Any] = {
            "id": check_id,
            "check": name,
            "result": "PASS" if passed else "FAIL",
            "key_response_summary": summary or {},
        }
        if details:
            item["details"] = details
        if error:
            item["error"] = error
        self.checks.append(item)
        print(f"{item['result']} {check_id} {name}")

    def passed(self) -> bool:
        return bool(self.checks) and all(
            item["result"] == "PASS" for item in self.checks
        )


@dataclass(frozen=True)
class SetupContext:
    app_id: str
    app_key: str
    grant_id: str
    grant_etag: str
    grant: dict[str, Any]
    new_token: str
    zhou_token: str
    token_responses: dict[str, dict[str, Any]]
    wang_denial: dict[str, Any]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def response_excerpt(response: httpx.Response, limit: int = 1200) -> str:
    text = response.text
    if len(text) > limit:
        text = text[:limit] + "...<truncated>"
    return f"HTTP {response.status_code} {response.request.method} {response.request.url.path}: {text}"


def ensure_status(
    response: httpx.Response, expected: int | tuple[int, ...], label: str
) -> httpx.Response:
    statuses = (expected,) if isinstance(expected, int) else expected
    if response.status_code not in statuses:
        raise VerificationError(
            f"{label} returned HTTP {response.status_code}: {response_excerpt(response)}"
        )
    return response


def idempotency_key(run_id: str, label: str) -> str:
    return f"mcp-{run_id}-{label}"[:120]


def build_db_url(args: argparse.Namespace, password: str) -> str:
    return (
        "mysql+pymysql://"
        f"{quote(args.mysql_user, safe='')}:{quote(password, safe='')}"
        f"@{args.mysql_host}:{args.mysql_port}/{args.database}?charset=utf8mb4"
    )


def validate_database_name(database: str) -> None:
    if not re.fullmatch(r"easyhub_mcp_verify(?:_[A-Za-z0-9_]{1,32})?", database):
        raise VerificationError(
            "Refusing to reset or target an unrelated database; "
            "the name must be easyhub_mcp_verify or start with "
            "easyhub_mcp_verify_."
        )


def reset_database(args: argparse.Namespace, password: str) -> dict[str, Any]:
    validate_database_name(args.database)
    if args.mysql_host not in {"127.0.0.1", "localhost", "::1"}:
        raise VerificationError("Refusing to reset a non-local MySQL database.")
    connection = pymysql.connect(
        host=args.mysql_host,
        port=args.mysql_port,
        user=args.mysql_user,
        password=password,
        charset="utf8mb4",
        autocommit=True,
        connect_timeout=10,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION()")
            version = cursor.fetchone()[0]
            cursor.execute(f"DROP DATABASE IF EXISTS `{args.database}`")
            cursor.execute(
                f"CREATE DATABASE `{args.database}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        return {"mysql_version": version, "dropped_and_recreated": True}
    finally:
        connection.close()


def inspect_database(args: argparse.Namespace, password: str) -> dict[str, Any]:
    connection = pymysql.connect(
        host=args.mysql_host,
        port=args.mysql_port,
        user=args.mysql_user,
        password=password,
        database=args.database,
        charset="utf8mb4",
        connect_timeout=10,
    )
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION()")
            mysql_version = cursor.fetchone()[0]
            cursor.execute("SELECT version_num FROM alembic_version ORDER BY version_num")
            revisions = [row[0] for row in cursor.fetchall()]
        return {
            "mysql_version": mysql_version,
            "migration_revisions": revisions,
        }
    finally:
        connection.close()


def server_environment(
    args: argparse.Namespace,
    *,
    db_url: str,
    run_id: str,
    storage_dir: Path,
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(BACKEND),
            "PYTHONIOENCODING": "utf-8",
            "EASYHUB_ENV": "development",
            "EASYHUB_DB_URL": db_url,
            "EASYHUB_STORAGE_DIR": str(storage_dir),
            "EASYHUB_DEV_MODE": "true",
            "EASYHUB_TIME_ZONE": "Asia/Shanghai",
            "EASYHUB_COOKIE_SECURE": "false",
            "EASYHUB_AUTO_CREATE": "false",
            "EASYHUB_SEED_ON_START": "true",
            "EASYHUB_REDIS_URL": args.redis_url,
            "EASYHUB_CACHE_NAMESPACE": f"easyhub_mcp_verify_{run_id}",
            "EASYHUB_CACHE_TTL_SECONDS": "15",
            "EASYHUB_RATE_LIMIT_ENABLED": "false",
            "EASYHUB_LOG_REQUESTS": "false",
        }
    )
    return env


def run_alembic(env: dict[str, str]) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=180,
    )
    if completed.returncode != 0:
        output = (completed.stdout + "\n" + completed.stderr)[-4000:]
        raise VerificationError(
            f"alembic upgrade head failed with exit code {completed.returncode}: {output}"
        )
    return {
        "exit_code": completed.returncode,
        "stdout_tail": completed.stdout[-1000:],
        "stderr_tail": completed.stderr[-1000:],
    }


def port_in_use(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((probe_host, port)) == 0


def stop_process(process: subprocess.Popen[bytes]) -> dict[str, Any]:
    already_exited = process.poll() is not None
    if not already_exited:
        process.terminate()
    try:
        returncode = process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        returncode = process.wait(timeout=10)
    return {
        "already_exited": already_exited,
        "exit_code": returncode,
    }


async def wait_for_ready(
    base_url: str, process: subprocess.Popen[bytes], timeout: float
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient(timeout=3.0) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise VerificationError(
                    f"uvicorn exited early with code {process.returncode}"
                )
            try:
                response = await client.get(f"{base_url}/api/v1/ready")
                if response.status_code == 200:
                    body = response.json()
                    if body.get("status") == "ready":
                        return body
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(0.4)
    raise VerificationError(f"uvicorn did not become ready within {timeout:.0f}s")


def sdk_metadata() -> dict[str, Any]:
    if not MCP_SDK_AVAILABLE:
        return {
            "available": False,
            "import_error": MCP_SDK_IMPORT_ERROR,
        }
    try:
        version = importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        version = "unknown"
    return {
        "available": True,
        "distribution": "mcp",
        "version": version,
        "latest_handshake_version": LATEST_HANDSHAKE_VERSION,
        "python": platform.python_version(),
    }


def normalize_model(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True, exclude_none=True)
    if isinstance(value, dict):
        return {key: normalize_model(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize_model(item) for item in value]
    return str(value)


def normalize_sdk_call_result(result: Any) -> dict[str, Any]:
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    texts: list[str] = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text is not None:
            texts.append(text)
    if structured is None and texts:
        try:
            structured = json.loads(texts[0])
        except ValueError:
            structured = None
    is_error = bool(
        getattr(result, "is_error", False)
        or getattr(result, "isError", False)
    )
    return {
        "is_error": is_error,
        "structured_content": normalize_model(structured),
        "text_content": texts,
    }


class OfficialSdkClient:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def initialize(self) -> dict[str, Any]:
        result = await self.session.initialize()
        return {
            "protocol_version": result.protocol_version,
            "server_info": normalize_model(result.server_info),
            "capabilities": normalize_model(result.capabilities),
        }

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self.session.list_tools()
        return [
            {
                "name": tool.name,
                "description": tool.description or "",
                "input_schema": normalize_model(tool.input_schema),
            }
            for tool in result.tools
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        result = await self.session.call_tool(name, arguments)
        return normalize_sdk_call_result(result)


class IndependentJsonRpcClient:
    def __init__(self, client: httpx.AsyncClient, headers: dict[str, str]) -> None:
        self.client = client
        self.headers = headers
        self.counter = 0

    async def _rpc(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.counter += 1
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self.counter,
            "method": method,
        }
        if params is not None:
            payload["params"] = params
        response = await self.client.post(
            "/mcp", headers=self.headers, json=payload
        )
        ensure_status(response, 200, f"JSON-RPC {method}")
        body = response.json()
        if "error" in body:
            raise VerificationError(
                f"JSON-RPC {method} returned protocol error: {body['error']}"
            )
        return body.get("result", {})

    async def initialize(self) -> dict[str, Any]:
        result = await self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {
                    "name": "easyhub-mcp-external-jsonrpc",
                    "version": "1.0.0",
                },
            },
        )
        init_notice = await self.client.post(
            "/mcp",
            headers=self.headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        require(
            init_notice.status_code in {200, 202},
            f"initialized notification returned HTTP {init_notice.status_code}",
        )
        return {
            "protocol_version": result.get("protocolVersion"),
            "server_info": result.get("serverInfo", {}),
            "capabilities": result.get("capabilities", {}),
        }

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._rpc("tools/list")
        return [
            {
                "name": item.get("name", ""),
                "description": item.get("description", ""),
                "input_schema": item.get("inputSchema", {}),
            }
            for item in result.get("tools", [])
        ]

    async def call_tool(
        self, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        result = await self._rpc(
            "tools/call", {"name": name, "arguments": arguments}
        )
        structured = result.get("structuredContent")
        texts = [
            item.get("text", "")
            for item in result.get("content", [])
            if isinstance(item, dict) and item.get("type") == "text"
        ]
        return {
            "is_error": bool(result.get("isError", False)),
            "structured_content": structured,
            "text_content": texts,
        }


@asynccontextmanager
async def open_mcp_client(
    base_url: str, headers: dict[str, str]
):
    if MCP_SDK_AVAILABLE:
        http_client = create_mcp_http_client(headers=headers)
        async with http_client:
            async with streamable_http_client(
                f"{base_url}/mcp", http_client=http_client
            ) as streams:
                read_stream, write_stream = streams[0], streams[1]
                async with ClientSession(read_stream, write_stream) as session:
                    yield OfficialSdkClient(session)
    else:
        async with httpx.AsyncClient(
            base_url=base_url, timeout=httpx.Timeout(30.0)
        ) as client:
            yield IndependentJsonRpcClient(client, headers)


async def dev_login(client: httpx.AsyncClient, person_id: str) -> dict[str, Any]:
    await client.post("/api/v1/auth/logout")
    response = await client.post(
        "/api/v1/auth/dev-login", json={"person_id": person_id}
    )
    ensure_status(response, 200, f"dev-login {person_id}")
    return response.json()


async def create_setup_context(
    base_url: str, run_id: str
) -> SetupContext:
    async with httpx.AsyncClient(
        base_url=base_url, timeout=httpx.Timeout(30.0)
    ) as management:
        login = await dev_login(management, "p_he")
        require(login["person"]["id"] == "p_he", "p_he login mismatch")
        created = await management.post(
            "/api/v1/applications",
            headers={"Idempotency-Key": idempotency_key(run_id, "app-create")},
            json={
                "name": f"RA-AC-29 External MCP {run_id}",
                "purpose": "独立 MCP 客户端与委托交集验证",
            },
        )
        ensure_status(created, 201, "create application")
        app_id = created.json()["id"]

        grant_request = await management.post(
            f"/api/v1/applications/{app_id}/grant-requests",
            headers={
                "Idempotency-Key": idempotency_key(run_id, "grant-request")
            },
            json={
                "scopes": APP_SCOPES,
                "audience": {
                    "mode": "SELECTED",
                    "department_ids": ["dep_ops"],
                },
                "delegation_mode": "USER",
                "purpose": "RA-AC-29 委托令牌与受众交集验证",
            },
        )
        ensure_status(grant_request, 201, "create grant request")
        request_body = grant_request.json()

        await dev_login(management, "p_shen")
        approved = await management.post(
            f"/api/v1/applications/{app_id}/grants",
            headers={
                "Idempotency-Key": idempotency_key(run_id, "grant-approve"),
                "X-Assignment-Id": "a_shen_admin",
                "If-Match": request_body["etag"],
            },
            json={"request_id": request_body["id"]},
        )
        ensure_status(approved, 201, "approve grant")
        grant = approved.json()
        require(grant["status"] == "ACTIVE", "approved grant is not ACTIVE")
        require(
            grant["audience_mode"] == "SELECTED"
            and grant["audience_department_ids"] == ["dep_ops"]
            and grant["delegation_mode"] == "USER",
            "approved grant audience/delegation mismatch",
        )

        await dev_login(management, "p_he")
        app_row = await management.get(f"/api/v1/applications/{app_id}")
        ensure_status(app_row, 200, "get application")
        rotated = await management.post(
            f"/api/v1/applications/{app_id}/rotate-key",
            headers={
                "Idempotency-Key": idempotency_key(run_id, "rotate-key"),
                "If-Match": app_row.json()["etag"],
            },
        )
        ensure_status(rotated, 200, "rotate application key")
        app_key = rotated.json()["api_key"]
        require(app_key.startswith("eh_"), "rotated key format mismatch")

        token_responses: dict[str, dict[str, Any]] = {}
        issued_tokens: dict[str, str] = {}
        for person_id, label in (("p_new", "new"), ("p_zhou", "zhou")):
            await dev_login(management, person_id)
            issued = await management.post(
                f"/api/v1/applications/{app_id}/delegation-tokens",
                headers={
                    "Idempotency-Key": idempotency_key(
                        run_id, f"delegation-{label}"
                    )
                },
                json={"grant_id": grant["id"]},
            )
            ensure_status(issued, 201, f"issue delegation token for {person_id}")
            body = issued.json()
            require(
                body["token"].startswith("ehd_")
                and body["person_id"] == person_id
                and body["grant_id"] == grant["id"]
                and body["header"] == "X-Delegation-Token",
                f"unexpected delegation token response for {person_id}",
            )
            issued_tokens[label] = body["token"]
            token_responses[label] = {
                "person_id": body["person_id"],
                "grant_id": body["grant_id"],
                "header": body["header"],
                "token_type": body["token_type"],
                "expires_at": body["expires_at"],
                "cache_control": issued.headers.get("cache-control"),
                "pragma": issued.headers.get("pragma"),
                "credential_delivery": body["credential_delivery"],
            }

        await dev_login(management, "p_wang")
        denied = await management.post(
            f"/api/v1/applications/{app_id}/delegation-tokens",
            headers={
                "Idempotency-Key": idempotency_key(
                    run_id, "delegation-wang-denied"
                )
            },
            json={"grant_id": grant["id"]},
        )
        ensure_status(denied, 403, "issue delegation token outside audience")
        denial_body = denied.json()
        require(
            denial_body.get("code") == "OUT_OF_AUDIENCE",
            f"out-of-audience token issuance returned {denial_body}",
        )

    return SetupContext(
        app_id=app_id,
        app_key=app_key,
        grant_id=grant["id"],
        grant_etag=grant["etag"],
        grant=grant,
        new_token=issued_tokens["new"],
        zhou_token=issued_tokens["zhou"],
        token_responses=token_responses,
        wang_denial={
            "status_code": denied.status_code,
            "code": denial_body.get("code"),
            "person_id": "p_wang",
            "department_id": "dep_fin",
        },
    )


async def raw_rpc(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    method: str,
    params: dict[str, Any] | None = None,
    request_id: int = 1,
) -> tuple[httpx.Response, dict[str, Any]]:
    payload: dict[str, Any] = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
    }
    if params is not None:
        payload["params"] = params
    response = await client.post("/mcp", headers=headers, json=payload)
    ensure_status(response, 200, f"MCP {method} over raw HTTP")
    return response, response.json()


async def require_ok_call(
    client: OfficialSdkClient | IndependentJsonRpcClient,
    name: str,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = await client.call_tool(name, arguments)
    if result["is_error"]:
        raise VerificationError(
            f"MCP tools/call {name} returned business error: "
            f"{result['structured_content']}"
        )
    structured = result["structured_content"]
    require(
        isinstance(structured, dict),
        f"MCP tools/call {name} did not return structuredContent object",
    )
    return result, structured


def search_ids(payload: dict[str, Any]) -> list[str]:
    return [item["id"] for item in payload.get("items", [])]


async def rest_search(
    client: httpx.AsyncClient,
    *,
    app_id: str,
    app_key: str,
    extra_headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    extra = extra_headers or {}
    app_headers = {"X-App-Key": app_key, **extra}
    bearer_headers = {
        "Authorization": f"Bearer {app_key}",
        **extra,
    }
    app_response = await client.get(
        f"/api/v1/applications/{app_id}/tools",
        headers=app_headers,
        params=params or {},
    )
    root_response = await client.get(
        "/api/v1/tools", headers=app_headers, params=params or {}
    )
    bearer_response = await client.get(
        "/api/v1/tools", headers=bearer_headers, params=params or {}
    )
    ensure_status(app_response, 200, "REST app search")
    ensure_status(root_response, 200, "REST root search with X-App-Key")
    ensure_status(bearer_response, 200, "REST root search with Bearer")
    return {
        "app": app_response.json(),
        "root": root_response.json(),
        "bearer": bearer_response.json(),
    }


async def verify_protocol_and_auth(
    recorder: Recorder,
    base_url: str,
    setup: SetupContext,
) -> None:
    async with httpx.AsyncClient(
        base_url=base_url, timeout=httpx.Timeout(30.0)
    ) as raw:
        app_headers = {"X-App-Key": setup.app_key}
        supported_response, supported = await raw_rpc(
            raw,
            app_headers,
            "initialize",
            {"protocolVersion": "2024-11-05"},
            request_id=101,
        )
        supported_result = supported["result"]
        unknown_response, unknown = await raw_rpc(
            raw,
            app_headers,
            "initialize",
            {"protocolVersion": "1900-01-01"},
            request_id=102,
        )
        unknown_result = unknown["result"]
        require(
            supported_result["protocolVersion"] == "2024-11-05",
            "server did not preserve supported protocolVersion 2024-11-05",
        )
        require(
            unknown_result["protocolVersion"] == "2025-03-26",
            "server did not fall back to 2025-03-26",
        )
        require(
            supported_result["serverInfo"] == {
                "name": "easy-hub",
                "version": "1.0.0",
            }
            and supported_result["capabilities"]["tools"]["listChanged"] is False,
            "initialize serverInfo/capabilities mismatch",
        )
        recorder.add(
            "RA-AC-29-02",
            "MCP initialize 协议版本协商",
            True,
            summary={
                "supported_requested": "2024-11-05",
                "supported_negotiated": supported_result["protocolVersion"],
                "unknown_requested": "1900-01-01",
                "unknown_fallback": unknown_result["protocolVersion"],
                "serverInfo": supported_result["serverInfo"],
                "capabilities": supported_result["capabilities"],
            },
            details={
                "http_status": supported_response.status_code,
                "server_fallback_http_status": unknown_response.status_code,
                "content_type": supported_response.headers.get("content-type"),
                "request_id_header_present": bool(
                    supported_response.headers.get("x-request-id")
                ),
            },
        )

        bearer_response, bearer_body = await raw_rpc(
            raw, {"Authorization": f"Bearer {setup.app_key}"}, "tools/list", request_id=103
        )
        bearer_names = [
            item["name"] for item in bearer_body.get("result", {}).get("tools", [])
        ]
        invalid_response, invalid_body = await raw_rpc(
            raw,
            {"X-App-Key": "eh_invalid_ra_ac_29"},
            "tools/call",
            {"name": "search_tools", "arguments": {}},
            request_id=104,
        )
        invalid_result = invalid_body.get("result", {})
        invalid_code = invalid_result.get("structuredContent", {}).get("code")
        require(
            bearer_names == list(EXPECTED_TOOLS),
            f"Authorization Bearer tools/list mismatch: {bearer_names}",
        )
        require(
            invalid_response.headers.get("x-mcp-business-error") == "1"
            and invalid_result.get("isError") is True
            and invalid_code == "APP_UNAUTHENTICATED",
            "invalid application key did not return business error APP_UNAUTHENTICATED",
        )
        recorder.add(
            "RA-AC-29-03",
            "MCP 鉴权头兼容与无效密钥拒绝",
            True,
            summary={
                "bearer_header_accepted": True,
                "bearer_tool_names": bearer_names,
                "invalid_key_http_status": invalid_response.status_code,
                "invalid_key_business_error_header": invalid_response.headers.get(
                    "x-mcp-business-error"
                ),
                "invalid_key_code": invalid_code,
            },
            details={
                "bearer_http_status": bearer_response.status_code,
                "invalid_key_audit_stream_200": invalid_response.status_code == 200,
            },
        )


async def verify_owner_sdk_flow(
    recorder: Recorder,
    base_url: str,
    setup: SetupContext,
) -> None:
    owner_headers = {"X-App-Key": setup.app_key}
    async with httpx.AsyncClient(
        base_url=base_url, timeout=httpx.Timeout(30.0)
    ) as rest:
        async with open_mcp_client(base_url, owner_headers) as client:
            initialized = await client.initialize()
            require(
                initialized["protocol_version"] == "2025-03-26",
                f"unexpected negotiated protocol from SDK handshake: {initialized}",
            )
            require(
                initialized["server_info"]["name"] == "easy-hub"
                and initialized["server_info"]["version"] == "1.0.0",
                "SDK initialize serverInfo mismatch",
            )
            tools = await client.list_tools()
            names = [tool["name"] for tool in tools]
            require(
                names == list(EXPECTED_TOOLS),
                f"tools/list mismatch: {names}",
            )
            schema_by_name = {tool["name"]: tool["input_schema"] for tool in tools}
            require(
                schema_by_name["get_download_link"].get("required")
                == ["tool_id", "version_id"]
                and schema_by_name["get_tool_detail"].get("required")
                == ["tool_id"],
                "tools/list required schema mismatch",
            )
            recorder.add(
                "RA-AC-29-04",
                "官方 MCP SDK initialize、tools/list 与能力发现",
                True,
                summary={
                    "client_handshake_requested": LATEST_HANDSHAKE_VERSION,
                    "negotiated_protocol_version": initialized["protocol_version"],
                    "serverInfo": initialized["server_info"],
                    "tool_names": names,
                    "list_changed": initialized["capabilities"].get("tools", {}).get(
                        "listChanged"
                    ),
                },
                details={
                    "tool_count": len(tools),
                    "get_download_link_required": schema_by_name[
                        "get_download_link"
                    ].get("required"),
                },
            )

            _, owner_search = await require_ok_call(
                client, "search_tools", {"limit": 100}
            )
            owner_rest = await rest_search(
                rest,
                app_id=setup.app_id,
                app_key=setup.app_key,
                params={"limit": 100},
            )
            mcp_ids = search_ids(owner_search)
            require(
                search_ids(owner_rest["root"]) == mcp_ids
                and search_ids(owner_rest["app"]) == mcp_ids
                and search_ids(owner_rest["bearer"]) == mcp_ids
                and owner_rest["root"]["total"] == owner_search["total"] == 6,
                "owner REST/MCP search parity mismatch",
            )
            recorder.add(
                "RA-AC-29-05",
                "应用负责人主体 REST 与 MCP 搜索一致性",
                True,
                summary={
                    "principal": "application owner (p_he, dep_dev)",
                    "total": owner_search["total"],
                    "tool_ids": mcp_ids,
                    "x_app_key_rest_equal_mcp": True,
                    "authorization_bearer_rest_equal_mcp": True,
                    "app_scoped_rest_equal_mcp": True,
                },
            )

            _, departments = await require_ok_call(client, "list_departments", {})
            department_ids = [row["id"] for row in departments["items"]]
            require(
                set(department_ids) == {"dep_dev", "dep_ops"},
                f"owner list_departments mismatch: {department_ids}",
            )
            _, rankings = await require_ok_call(
                client,
                "get_rankings",
                {
                    "entity": "tool",
                    "metric": "contribution",
                    "period_mode": "natural_month",
                },
            )
            _, statistics = await require_ok_call(
                client,
                "get_statistics",
                {
                    "metric": "effective_runs",
                    "direction": "consumer",
                    "period_mode": "natural_month",
                },
            )
            require(
                rankings.get("population") == "visible_listed",
                f"rankings population mismatch: {rankings.get('population')}",
            )
            require(
                statistics.get("population") == "managed_history"
                and statistics.get("period_mode") == "natural_month",
                "statistics population/period mismatch",
            )
            recorder.add(
                "RA-AC-29-06",
                "MCP tools/call 部门、榜单与统计能力",
                True,
                summary={
                    "owner_department_ids": department_ids,
                    "ranking_population": rankings.get("population"),
                    "ranking_metric": rankings.get("metric"),
                    "statistics_population": statistics.get("population"),
                    "statistics_period_mode": statistics.get("period_mode"),
                },
            )


async def verify_delegated_flows(
    recorder: Recorder,
    base_url: str,
    setup: SetupContext,
) -> tuple[str, dict[str, Any]]:
    recorder.add(
        "RA-AC-29-07",
        "委托令牌签发、受众交集与越界拒绝",
        True,
        summary={
            "grant_audience_departments": ["dep_dev", "dep_ops"],
            "requested_selected_departments": ["dep_ops"],
            "issued_for": ["p_new", "p_zhou"],
            "out_of_audience_denied": setup.wang_denial,
            "delegation_mode": setup.grant["delegation_mode"],
        },
        details={"token_responses": setup.token_responses},
    )

    async with httpx.AsyncClient(
        base_url=base_url, timeout=httpx.Timeout(30.0)
    ) as rest:
        new_headers = {
            "X-App-Key": setup.app_key,
            "X-Delegation-Token": setup.new_token,
        }
        zhou_headers = {
            "X-App-Key": setup.app_key,
            "X-Delegation-Token": setup.zhou_token,
        }

        async with open_mcp_client(base_url, new_headers) as new_client:
            new_init = await new_client.initialize()
            require(
                new_init["protocol_version"] == "2025-03-26",
                "p_new delegated initialize failed",
            )
            new_tools = await new_client.list_tools()
            require(
                [tool["name"] for tool in new_tools] == list(EXPECTED_TOOLS),
                "p_new delegated tools/list mismatch",
            )
            _, new_search = await require_ok_call(
                new_client, "search_tools", {"limit": 100}
            )
            new_rest = await rest_search(
                rest,
                app_id=setup.app_id,
                app_key=setup.app_key,
                extra_headers={"X-Delegation-Token": setup.new_token},
                params={"limit": 100},
            )
            new_ids = search_ids(new_search)
            require(
                search_ids(new_rest["root"]) == new_ids
                and search_ids(new_rest["app"]) == new_ids
                and search_ids(new_rest["bearer"]) == new_ids
                and new_rest["root"]["total"] == new_search["total"] == 6,
                "p_new delegated REST/MCP search parity mismatch",
            )
            require(
                {"t_report", "t_json", "t_code"} <= set(new_ids)
                and "t_excel" not in new_ids
                and "t_pdf" not in new_ids,
                f"p_new resource audience filter mismatch: {new_ids}",
            )
            recorder.add(
                "RA-AC-29-08",
                "p_new 委托主体 REST 与 MCP 搜索一致性",
                True,
                summary={
                    "principal": "p_new (dep_dev via X-Delegation-Token)",
                    "total": new_search["total"],
                    "tool_ids": new_ids,
                    "delegated_tools_list_count": len(new_tools),
                    "rest_mcp_equal": True,
                },
            )

            page_records: list[dict[str, Any]] = []
            collected: list[str] = []
            cursor: str | None = None
            expected_cursors: list[str | None] = []
            while True:
                arguments: dict[str, Any] = {"limit": 2}
                if cursor:
                    arguments["cursor"] = cursor
                _, page = await require_ok_call(
                    new_client, "search_tools", arguments
                )
                rest_page_response = await rest.get(
                    f"/api/v1/applications/{setup.app_id}/tools",
                    headers=new_headers,
                    params=arguments,
                )
                ensure_status(rest_page_response, 200, "p_new REST paging")
                rest_page = rest_page_response.json()
                require(
                    search_ids(page) == search_ids(rest_page)
                    and page.get("next_cursor") == rest_page.get("next_cursor"),
                    "MCP and REST pagination page/cursor mismatch",
                )
                ids = search_ids(page)
                collected.extend(ids)
                next_cursor = page.get("next_cursor")
                page_records.append(
                    {
                        "page": len(page_records) + 1,
                        "item_ids": ids,
                        "next_cursor_present": bool(next_cursor),
                        "total": page.get("total"),
                    }
                )
                expected_cursors.append(next_cursor)
                if not next_cursor:
                    break
                cursor = next_cursor
                require(
                    len(page_records) < 10,
                    "pagination loop exceeded safety bound",
                )
            require(
                len(page_records) >= 2
                and [len(item["item_ids"]) for item in page_records]
                == [2, 2, 2]
                and len(collected) == len(set(collected)) == 6
                and set(collected) == set(new_ids),
                f"unexpected pagination shape: {page_records}",
            )
            recorder.add(
                "RA-AC-29-09",
                "MCP 搜索游标分页（3 页）与 REST 逐页一致",
                True,
                summary={
                    "page_count": len(page_records),
                    "page_sizes": [
                        len(item["item_ids"]) for item in page_records
                    ],
                    "collected_unique_count": len(set(collected)),
                    "pages": page_records,
                    "cursors_match_rest": True,
                },
            )

            query = "林岚"
            _, query_mcp = await require_ok_call(
                new_client, "search_tools", {"q": query, "limit": 100}
            )
            query_rest = await rest_search(
                rest,
                app_id=setup.app_id,
                app_key=setup.app_key,
                extra_headers={"X-Delegation-Token": setup.new_token},
                params={"q": query, "limit": 100},
            )
            require(
                query_mcp["total"] == 3
                and search_ids(query_rest["root"]) == search_ids(query_mcp)
                and search_ids(query_rest["app"]) == search_ids(query_mcp)
                and search_ids(query_rest["bearer"]) == search_ids(query_mcp)
                and set(search_ids(query_mcp))
                == {"t_sheet", "t_report", "t_code"},
                "keyword search REST/MCP parity mismatch",
            )
            recorder.add(
                "RA-AC-29-10",
                "MCP 关键词搜索与 REST 一致性",
                True,
                summary={
                    "query": query,
                    "total": query_mcp["total"],
                    "tool_ids": search_ids(query_mcp),
                    "rest_mcp_order_equal": True,
                },
            )

            _, new_departments = await require_ok_call(
                new_client, "list_departments", {}
            )
            new_department_ids = [
                row["id"] for row in new_departments["items"]
            ]
            require(
                new_department_ids == ["dep_dev"],
                f"p_new delegated department scope mismatch: {new_department_ids}",
            )

        async with open_mcp_client(base_url, zhou_headers) as zhou_client:
            zhou_init = await zhou_client.initialize()
            require(
                zhou_init["protocol_version"] == "2025-03-26",
                "p_zhou delegated initialize failed",
            )
            zhou_tools = await zhou_client.list_tools()
            require(
                [tool["name"] for tool in zhou_tools] == list(EXPECTED_TOOLS),
                "p_zhou delegated tools/list mismatch",
            )
            _, zhou_search = await require_ok_call(
                zhou_client, "search_tools", {"limit": 100}
            )
            zhou_rest = await rest_search(
                rest,
                app_id=setup.app_id,
                app_key=setup.app_key,
                extra_headers={"X-Delegation-Token": setup.zhou_token},
                params={"limit": 100},
            )
            zhou_ids = search_ids(zhou_search)
            require(
                search_ids(zhou_rest["root"]) == zhou_ids
                and search_ids(zhou_rest["app"]) == zhou_ids
                and search_ids(zhou_rest["bearer"]) == zhou_ids
                and zhou_rest["root"]["total"] == zhou_search["total"] == 4,
                "p_zhou delegated REST/MCP search parity mismatch",
            )
            require(
                {"t_sheet", "t_excel", "t_figma", "t_pdf"}
                == set(zhou_ids)
                and "t_report" not in zhou_ids,
                f"p_zhou resource audience filter mismatch: {zhou_ids}",
            )
            _, zhou_departments = await require_ok_call(
                zhou_client, "list_departments", {}
            )
            zhou_department_ids = [
                row["id"] for row in zhou_departments["items"]
            ]
            require(
                zhou_department_ids == ["dep_ops"],
                f"p_zhou delegated department scope mismatch: {zhou_department_ids}",
            )
            recorder.add(
                "RA-AC-29-11",
                "应用密钥与委托令牌交集收敛",
                True,
                summary={
                    "owner_departments": ["dep_dev", "dep_ops"],
                    "p_new_departments": new_department_ids,
                    "p_zhou_departments": zhou_department_ids,
                    "p_new_tool_ids": new_ids,
                    "p_zhou_tool_ids": zhou_ids,
                    "p_zhou_rest_mcp_equal": True,
                },
            )

            _, detail_mcp = await require_ok_call(
                zhou_client, "get_tool_detail", {"tool_id": "t_sheet"}
            )
            detail_rest_response = await rest.get(
                f"/api/v1/applications/{setup.app_id}/tools/t_sheet",
                headers=zhou_headers,
            )
            ensure_status(detail_rest_response, 200, "p_zhou REST tool detail")
            detail_rest = detail_rest_response.json()
            require(
                detail_mcp["id"] == detail_rest["id"] == "t_sheet"
                and detail_mcp["name"] == detail_rest["name"]
                and detail_mcp["actions"] == detail_rest["actions"] == ["tools.download"]
                and detail_mcp.get("current_version", {}).get("semver")
                == detail_rest.get("current_version", {}).get("semver"),
                "tool detail REST/MCP parity mismatch",
            )

            _, versions_mcp = await require_ok_call(
                zhou_client, "list_tool_versions", {"tool_id": "t_sheet"}
            )
            versions_rest_response = await rest.get(
                f"/api/v1/applications/{setup.app_id}/tools/t_sheet/versions",
                headers=zhou_headers,
            )
            ensure_status(
                versions_rest_response, 200, "p_zhou REST tool versions"
            )
            versions_rest = versions_rest_response.json()
            mcp_version_rows = [
                {
                    "id": row["id"],
                    "semver": row["semver"],
                    "actions": row["actions"],
                }
                for row in versions_mcp["items"]
            ]
            rest_version_rows = [
                {
                    "id": row["id"],
                    "semver": row["semver"],
                    "actions": row["actions"],
                }
                for row in versions_rest["items"]
            ]
            require(
                mcp_version_rows == rest_version_rows
                and mcp_version_rows
                and mcp_version_rows[0]["id"] == "v_12"
                and mcp_version_rows[0]["semver"] == "1.0.0",
                f"version metadata parity mismatch: {mcp_version_rows} vs {rest_version_rows}",
            )
            recorder.add(
                "RA-AC-29-12",
                "详情与版本信息 REST/MCP 同主体一致",
                True,
                summary={
                    "principal": "p_zhou via X-Delegation-Token",
                    "tool_id": detail_mcp["id"],
                    "actions": detail_mcp["actions"],
                    "current_version": detail_mcp.get("current_version"),
                    "versions": mcp_version_rows,
                    "detail_rest_equal_mcp": True,
                    "versions_rest_equal_mcp": True,
                },
            )

            _, download_ref = await require_ok_call(
                zhou_client,
                "get_download_link",
                {"tool_id": "t_sheet", "version_id": "v_12"},
            )
            content_path = download_ref["content_path"]
            require(
                re.fullmatch(r"/api/v1/downloads/[^/]+/content", content_path)
                is not None
                and download_ref["version_id"] == "v_12"
                and download_ref["person_id"] == "p_zhou",
                f"download reference contract mismatch: {download_ref}",
            )
            forbidden_storage_keys = {
                "object_ref",
                "storage_path",
                "bucket",
                "local_path",
            }
            require(
                not (forbidden_storage_keys & set(download_ref)),
                "download reference leaked storage location fields",
            )
            content_response = await rest.get(content_path, headers=zhou_headers)
            ensure_status(content_response, 200, "download content")
            content = content_response.content
            digest = hashlib.sha256(content).hexdigest()
            require(
                len(content) == download_ref["size_bytes"]
                and digest == download_ref["sha256"]
                and content_response.headers.get("x-content-sha256")
                == download_ref["sha256"]
                and content_response.headers.get("x-content-size")
                == str(download_ref["size_bytes"])
                and content_response.headers.get("content-disposition", "").startswith(
                    "attachment;"
                ),
                "downloaded content size/hash/header verification failed",
            )
            recorder.add(
                "RA-AC-29-13",
                "MCP 短时下载引用及内容完整性",
                True,
                summary={
                    "download_id_present": bool(download_ref.get("download_id")),
                    "version_id": download_ref["version_id"],
                    "person_id": download_ref["person_id"],
                    "content_path_shape": "/api/v1/downloads/<id>/content",
                    "expires_at": download_ref["expires_at"],
                    "size_bytes": download_ref["size_bytes"],
                    "sha256": download_ref["sha256"],
                    "content_sha256_header_match": True,
                    "storage_location_fields_present": False,
                },
            )

            async with httpx.AsyncClient(
                base_url=base_url, timeout=httpx.Timeout(30.0)
            ) as management:
                await dev_login(management, "p_he")
                grants_response = await management.get(
                    f"/api/v1/applications/{setup.app_id}/grants"
                )
                ensure_status(grants_response, 200, "list grants before revoke")
                active_grant = next(
                    (
                        row
                        for row in grants_response.json()["items"]
                        if row["id"] == setup.grant_id
                    ),
                    None,
                )
                require(active_grant is not None, "active grant not found")
                revoked_response = await management.post(
                    f"/api/v1/grants/{setup.grant_id}/revoke",
                    headers={
                        "Idempotency-Key": idempotency_key(
                            recorder.run_id, "grant-revoke"
                        ),
                        "If-Match": active_grant["etag"],
                    },
                )
                ensure_status(revoked_response, 200, "revoke grant")
                revoked_grant = revoked_response.json()
                require(
                    revoked_grant["status"] == "REVOKED",
                    "grant did not enter REVOKED state",
                )

            next_result = await zhou_client.call_tool(
                "search_tools", {"limit": 2}
            )
            next_error = next_result["structured_content"] or {}
            require(
                next_result["is_error"] is True
                and next_error.get("code") == "DELEGATION_GRANT_INVALID",
                f"next MCP call after grant revocation was not rejected: {next_result}",
            )
            recorder.add(
                "RA-AC-29-14",
                "撤销授权后下一次 MCP 调用立即拒绝",
                True,
                summary={
                    "grant_id": setup.grant_id,
                    "revoked_status": revoked_grant["status"],
                    "next_mcp_call": "tools/call search_tools",
                    "next_mcp_is_error": next_result["is_error"],
                    "next_mcp_error_code": next_error.get("code"),
                    "token_reused": True,
                },
            )

            async with httpx.AsyncClient(
                base_url=base_url, timeout=httpx.Timeout(30.0)
            ) as raw:
                business_response, business_body = await raw_rpc(
                    raw,
                    zhou_headers,
                    "tools/call",
                    {"name": "search_tools", "arguments": {"limit": 2}},
                    request_id=201,
                )
                business_result = business_body.get("result", {})
                business_error = business_result.get("structuredContent", {})
                require(
                    business_response.headers.get("x-mcp-business-error") == "1"
                    and business_result.get("isError") is True
                    and business_error.get("code") == "DELEGATION_GRANT_INVALID",
                    "post-revoke raw MCP business error contract mismatch",
                )
                revoked_download = await raw.get(
                    content_path, headers=zhou_headers
                )
                ensure_status(
                    revoked_download, 403, "revoked grant download reference"
                )
                require(
                    revoked_download.json().get("code")
                    == "DELEGATION_GRANT_INVALID",
                    "revoked download reference error code mismatch",
                )
                recorder.add(
                    "RA-AC-29-15",
                    "撤销授权后的错误契约与既有下载引用拒绝",
                    True,
                    summary={
                        "raw_mcp_http_status": business_response.status_code,
                        "raw_mcp_business_error_header": business_response.headers.get(
                            "x-mcp-business-error"
                        ),
                        "raw_mcp_error_code": business_error.get("code"),
                        "existing_download_http_status": revoked_download.status_code,
                        "existing_download_error_code": revoked_download.json().get(
                            "code"
                        ),
                    },
                )

    return "delegated_flows_complete", {
        "p_new_search_ids": new_ids,
        "p_zhou_search_ids": zhou_ids,
    }


async def run_verification(
    recorder: Recorder,
    base_url: str,
    setup: SetupContext,
) -> None:
    await verify_protocol_and_auth(recorder, base_url, setup)
    await verify_owner_sdk_flow(recorder, base_url, setup)
    await verify_delegated_flows(recorder, base_url, setup)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run an external live-HTTP MCP verification for RA-AC-29."
    )
    parser.add_argument(
        "--database", default="easyhub_mcp_verify"
    )
    parser.add_argument("--mysql-host", default="127.0.0.1")
    parser.add_argument("--mysql-port", type=int, default=13306)
    parser.add_argument("--mysql-user", default="root")
    parser.add_argument(
        "--mysql-password",
        default=None,
        help="Defaults to EASYHUB_MCP_MYSQL_PASSWORD, EASYHUB_DB_PASSWORD or MYSQL_PWD.",
    )
    parser.add_argument(
        "--redis-url", default="redis://127.0.0.1:16379/15"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8034)
    parser.add_argument("--storage-dir", type=Path, default=STORAGE_DEFAULT)
    parser.add_argument("--report", type=Path, default=REPORT_DEFAULT)
    parser.add_argument("--startup-timeout", type=float, default=120.0)
    parser.add_argument(
        "--reset-db",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    return parser.parse_args(argv)


def resolve_password(args: argparse.Namespace) -> str:
    if args.mysql_password is not None:
        return args.mysql_password
    for env_name in (
        "EASYHUB_MCP_MYSQL_PASSWORD",
        "EASYHUB_DB_PASSWORD",
        "MYSQL_PWD",
    ):
        value = os.environ.get(env_name)
        if value:
            return value
    return ""


def write_report(
    path: Path,
    *,
    recorder: Recorder,
    args: argparse.Namespace,
    started_at: str,
    client_metadata: dict[str, Any],
    environment: dict[str, Any],
    limitations: list[str],
    secrets: list[str],
) -> None:
    passed = sum(1 for item in recorder.checks if item["result"] == "PASS")
    failed = len(recorder.checks) - passed
    payload = {
        "schema": "easyhub.mcp_external_verification.v1",
        "requirement": "RA-AC-29",
        "run_id": recorder.run_id,
        "started_at_utc": started_at,
        "finished_at_utc": utc_now(),
        "client": client_metadata,
        "environment": environment,
        "summary": {
            "total_checks": len(recorder.checks),
            "passed": passed,
            "failed": failed,
            "all_passed": failed == 0 and bool(recorder.checks),
        },
        "checks": recorder.checks,
        "limitations": limitations,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    for secret in secrets:
        if secret:
            serialized = serialized.replace(secret, "[REDACTED]")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialized + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    run_id = uuid.uuid4().hex[:10]
    recorder = Recorder(run_id)
    started_at = utc_now()
    password = resolve_password(args)
    base_url = f"http://{args.host}:{args.port}"
    secrets = [password]
    limitations = [
        "Single uvicorn worker on localhost without TLS or reverse proxy.",
        "The official SDK uses a stateless Streamable HTTP JSON response path; server-initiated SSE, session resumption, and sampling are not offered by this endpoint and were not tested.",
        "Developer mode is enabled only for application/grant setup through dev-login; MCP calls themselves use X-App-Key and X-Delegation-Token.",
        "The official SDK's current handshake version is recorded; raw httpx probes cover the supported 2024-11-05 version and unknown-version fallback.",
    ]
    client_metadata: dict[str, Any] = {
        "primary_type": (
            "official-python-mcp-sdk-streamable-http"
            if MCP_SDK_AVAILABLE
            else "independent-httpx-jsonrpc-http"
        ),
        "sdk": sdk_metadata(),
        "supplementary_type": "independent-httpx-jsonrpc-http",
        "transport": "Streamable HTTP POST /mcp (JSON-RPC 2.0)",
    }
    environment: dict[str, Any] = {
        "server_url": base_url,
        "bind_host": args.host,
        "port": args.port,
        "database": args.database,
        "mysql_host": args.mysql_host,
        "mysql_port": args.mysql_port,
        "redis_db": 15,
        "dev_mode": True,
        "seed_on_start": True,
        "auto_create": False,
        "alembic_upgrade_head": True,
    }

    process: subprocess.Popen[bytes] | None = None
    log_path: Path | None = None
    log_handle = None
    exit_code = 1
    runtime_temp: tempfile.TemporaryDirectory[str] | None = None

    try:
        validate_database_name(args.database)
        require(
            args.host in {"127.0.0.1", "localhost"},
            "The verification server must bind to 127.0.0.1.",
        )
        require(
            args.port == 8034,
            "RA-AC-29 verification must use port 8034.",
        )
        require(
            not port_in_use(args.host, args.port),
            f"Port {args.port} is already in use; refusing to disturb another process.",
        )
        db_info: dict[str, Any] = {}
        if args.reset_db:
            db_info = reset_database(args, password)

        db_url = build_db_url(args, password)
        env = server_environment(
            args,
            db_url=db_url,
            run_id=run_id,
            storage_dir=args.storage_dir,
        )
        args.storage_dir.mkdir(parents=True, exist_ok=True)
        migration = run_alembic(env)
        db_info.update(inspect_database(args, password))
        environment.update(
            {
                "mysql_version": db_info.get("mysql_version"),
                "migration_revisions": db_info.get("migration_revisions", []),
                "reset_database": db_info.get("dropped_and_recreated", False),
                "storage_dir": str(args.storage_dir),
            }
        )

        runtime_temp = tempfile.TemporaryDirectory(
            prefix="easyhub-mcp-external-"
        )
        log_path = Path(runtime_temp.name) / "uvicorn.log"
        log_handle = log_path.open("wb", buffering=0)
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                args.host,
                "--port",
                str(args.port),
                "--workers",
                "1",
                "--log-level",
                "warning",
            ],
            cwd=BACKEND,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
        environment["uvicorn_pid"] = process.pid
        ready = asyncio.run(
            wait_for_ready(base_url, process, args.startup_timeout)
        )
        health = asyncio.run(
            _single_get(f"{base_url}/api/v1/health")
        )
        environment.update(
            {
                "ready_status": ready.get("status"),
                "cache": ready.get("cache"),
                "api_version": ready.get("version"),
                "health": health,
                "alembic_stdout_tail": migration.get("stdout_tail"),
                "alembic_stderr_tail": migration.get("stderr_tail"),
            }
        )
        require(
            ready.get("cache") == "redis",
            f"server cache is {ready.get('cache')!r}, expected redis",
        )
        wait_until_listening = 0
        while wait_until_listening < 20 and not port_in_use(
            args.host, args.port
        ):
            time.sleep(0.1)
            wait_until_listening += 1
        require(
            port_in_use(args.host, args.port),
            f"uvicorn process did not listen on {args.host}:{args.port}",
        )
        recorder.add(
            "RA-AC-29-01",
            "隔离 MySQL、迁移、播种与真实 uvicorn 启动",
            True,
            summary={
                "database": args.database,
                "reset_database": bool(
                    db_info.get("dropped_and_recreated", False)
                ),
                "mysql_version": db_info.get("mysql_version"),
                "migration_revisions": db_info.get(
                    "migration_revisions", []
                ),
                "bind": f"{args.host}:{args.port}",
                "ready": ready,
                "health": health,
                "seed_on_start": True,
                "dev_mode": True,
            },
            details={
                "alembic_exit_code": migration.get("exit_code"),
                "uvicorn_pid": process.pid,
            },
        )

        setup = asyncio.run(create_setup_context(base_url, run_id))
        secrets.extend(
            [
                setup.app_key,
                setup.new_token,
                setup.zhou_token,
            ]
        )
        environment.update(
            {
                "application_id": setup.app_id,
                "grant_id": setup.grant_id,
                "grant_audience_mode": setup.grant["audience_mode"],
                "grant_selected_departments": setup.grant[
                    "audience_department_ids"
                ],
                "grant_delegation_mode": setup.grant["delegation_mode"],
            }
        )
        asyncio.run(run_verification(recorder, base_url, setup))
        exit_code = 0 if recorder.passed() else 1
    except Exception as exc:
        trace = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )[-6000:]
        recorder.add(
            "RA-AC-29-FATAL",
            "验证执行异常",
            False,
            summary={"error_type": type(exc).__name__},
            error=trace,
        )
        exit_code = 1
    finally:
        cleanup: dict[str, Any] = {
            "uvicorn_started": process is not None,
            "port_before_cleanup": port_in_use(args.host, args.port),
        }
        if process is not None:
            cleanup.update(stop_process(process))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and port_in_use(
                args.host, args.port
            ):
                time.sleep(0.2)
        if log_handle is not None:
            log_handle.close()
        cleanup["port_after_cleanup"] = port_in_use(args.host, args.port)
        cleanup["port_8034_free"] = not cleanup["port_after_cleanup"]
        environment["server_cleanup"] = cleanup
        if process is not None:
            cleanup_passed = bool(cleanup["port_8034_free"])
            recorder.add(
                "RA-AC-29-16",
                "验证结束后停止自有 uvicorn 并释放 8034",
                cleanup_passed,
                summary=cleanup,
                error=(
                    None
                    if cleanup_passed
                    else "port 8034 remained in use after uvicorn cleanup"
                ),
            )
            if exit_code == 0 and not cleanup_passed:
                exit_code = 1
        if log_path is not None and log_path.exists() and exit_code != 0:
            try:
                tail = log_path.read_text(
                    encoding="utf-8", errors="replace"
                )[-4000:]
                environment["uvicorn_log_tail"] = tail
            except OSError:
                pass
        if runtime_temp is not None:
            runtime_temp.cleanup()
        write_report(
            args.report,
            recorder=recorder,
            args=args,
            started_at=started_at,
            client_metadata=client_metadata,
            environment=environment,
            limitations=limitations,
            secrets=secrets,
        )
        print(f"report: {args.report}")
        print(
            f"summary: {sum(1 for c in recorder.checks if c['result'] == 'PASS')}"
            f"/{len(recorder.checks)} passed"
        )
    return exit_code


async def _single_get(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(url)
        ensure_status(response, 200, f"GET {url}")
        return response.json()


if __name__ == "__main__":
    raise SystemExit(main())
