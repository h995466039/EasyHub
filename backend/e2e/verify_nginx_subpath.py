"""RA-AC-34 real Nginx subpath verification.

The script provisions an isolated MySQL database, migrates and seeds the real
FastAPI backend on port 8033, serves ``dist-deploy`` through an
``nginx:1.27-alpine`` container on port 8041, drives Chromium with Playwright,
checks backend outage/recovery behavior, and removes all temporary resources.

Run from the repository root:

    python backend/e2e/verify_nginx_subpath.py
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.parse
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymysql
import redis
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright


ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT / "backend"
DIST_DIR = ROOT / "dist-deploy"
SOURCE_CONF = BACKEND_DIR / "deploy" / "nginx-easyhub-subpath.conf"
OUT_DIR = BACKEND_DIR / "e2e" / "rectification"
REPORT_PATH = OUT_DIR / "nginx_subpath_report.json"
SCREENSHOT_PATH = OUT_DIR / "nginx_subpath_main.png"

BACKEND_PORT = 8033
NGINX_PORT = 8041
NGINX_IMAGE = "nginx:1.27-alpine"
NGINX_CONTAINER = f"easyhub-nginx-subpath-verify-{os.getpid()}"

MYSQL_CONTAINER = os.environ.get(
    "EASYHUB_VERIFY_MYSQL_CONTAINER", "easyhub-verify-mysql-20261220"
)
MYSQL_HOST = "127.0.0.1"
MYSQL_PORT = 13306
DATABASE = "easyhub_nginx_verify"

REDIS_CONTAINER = os.environ.get(
    "EASYHUB_VERIFY_REDIS_CONTAINER", "easyhub-verify-redis-20261220"
)
REDIS_HOST = "127.0.0.1"
REDIS_PORT = 16379
REDIS_DB = 15
CACHE_NAMESPACE = "easyhub_nginx_subpath"

APP_URL = f"http://127.0.0.1:{NGINX_PORT}/easyhub/"
AGENT_API = f"http://127.0.0.1:{NGINX_PORT}/easyhub/api/v1"
ADMIN_USERNAME = os.environ.get("EASYHUB_E2E_USERNAME", "zhouhe")
ADMIN_PASSWORD = os.environ.get("EASYHUB_E2E_PASSWORD", "EasyHub" + "@" + "123")

TOOL_ID = "t_sheet"
TOOL_NAME = "表格合并助手"
SEARCH_TERM = "表格合并助手"
ARTIFACT_FILENAME = "表格合并助手.zip"
ARTIFACT_MEMBER = "README.md"
ARTIFACT_TEXT = "表格合并助手 1.0.0\n"


class VerificationError(RuntimeError):
    """Raised when a verification assertion fails."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def run(
    args: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float = 120,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.STDOUT if capture else None,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        output = completed.stdout or ""
        raise VerificationError(
            f"command failed ({completed.returncode}): {' '.join(args)}\n"
            f"{output[-4000:]}"
        )
    return completed


def wsl_run(
    args: list[str], *, timeout: float = 120
) -> subprocess.CompletedProcess[str]:
    return run(["wsl.exe", "-e", *args], timeout=timeout)


def wsl_path(path: Path) -> str:
    completed = wsl_run(["wslpath", "-a", str(path)], timeout=30)
    return completed.stdout.strip()


def mysql_password() -> str:
    configured = os.environ.get("EASYHUB_VERIFY_MYSQL_PASSWORD")
    if configured:
        return configured
    completed = wsl_run(
        [
            "docker",
            "inspect",
            MYSQL_CONTAINER,
            "--format",
            "{{range .Config.Env}}{{println .}}{{end}}",
        ],
        timeout=30,
    )
    for line in completed.stdout.splitlines():
        if line.startswith("MYSQL_ROOT_PASSWORD="):
            password = line.split("=", 1)[1]
            if password:
                return password
    raise VerificationError(
        "cannot resolve isolated MySQL root password; set "
        "EASYHUB_VERIFY_MYSQL_PASSWORD"
    )


def mysql_connect(password: str, database: str | None = None) -> pymysql.Connection:
    return pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user="root",
        password=password,
        database=database,
        charset="utf8mb4",
        autocommit=True,
        connect_timeout=5,
        read_timeout=10,
        write_timeout=10,
    )


def mysql_scalar(password: str, database: str, sql: str) -> Any:
    connection = mysql_connect(password, database)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql)
            row = cursor.fetchone()
            return row[0] if row else None
    finally:
        connection.close()


def mysql_row(password: str, database: str, sql: str) -> tuple[Any, ...] | None:
    connection = mysql_connect(password, database)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql)
            return cursor.fetchone()
    finally:
        connection.close()


def initialize_database(password: str) -> None:
    connection = mysql_connect(password)
    try:
        with connection.cursor() as cursor:
            cursor.execute(f"DROP DATABASE IF EXISTS `{DATABASE}`")
            cursor.execute(
                f"CREATE DATABASE `{DATABASE}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        connection.close()


def drop_database(password: str) -> None:
    connection = mysql_connect(password)
    try:
        with connection.cursor() as cursor:
            cursor.execute(f"DROP DATABASE IF EXISTS `{DATABASE}`")
    finally:
        connection.close()


def database_exists(password: str) -> bool:
    value = mysql_scalar(
        password,
        "information_schema",
        f"SELECT COUNT(*) FROM SCHEMATA WHERE SCHEMA_NAME='{DATABASE}'",
    )
    return bool(value)


def cleanup_redis_prefix() -> int:
    client = redis.Redis(
        host=REDIS_HOST,
        port=REDIS_PORT,
        db=REDIS_DB,
        decode_responses=True,
        socket_timeout=3,
        socket_connect_timeout=3,
    )
    try:
        keys = list(client.scan_iter(match=f"{CACHE_NAMESPACE}:*", count=200))
        if keys:
            client.delete(*keys)
        return len(keys)
    finally:
        client.close()


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def wait_port_closed(port: int, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not port_open(port):
            return True
        time.sleep(0.2)
    return False


def raw_http(
    method: str,
    path: str,
    *,
    host: str = "127.0.0.1",
    port: int = NGINX_PORT,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10,
) -> dict[str, Any]:
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        return {
            "status": response.status,
            "reason": response.reason,
            "headers": {key.lower(): value for key, value in response.getheaders()},
            "body": payload,
        }
    finally:
        connection.close()


def backend_environment(storage_dir: Path, database_url: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(BACKEND_DIR),
            "PYTHONIOENCODING": "utf-8",
            "EASYHUB_ENV": "verification",
            "EASYHUB_DB_URL": database_url,
            "EASYHUB_STORAGE_DIR": str(storage_dir),
            "EASYHUB_DEV_MODE": "false",
            "EASYHUB_TIME_ZONE": "Asia/Shanghai",
            "EASYHUB_COOKIE_SECURE": "false",
            "EASYHUB_AUTO_CREATE": "false",
            "EASYHUB_SEED_ON_START": "true",
            "EASYHUB_FILE_CHECK_LEVEL": "BASIC",
            "EASYHUB_FILE_CHECK_POLICY_REVISION": "1",
            "EASYHUB_CORS_ORIGINS": f"http://127.0.0.1:{NGINX_PORT}",
            "EASYHUB_REDIS_URL": f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}",
            "EASYHUB_REDIS_TIMEOUT": "0.5",
            "EASYHUB_CACHE_NAMESPACE": CACHE_NAMESPACE,
            "EASYHUB_DB_POOL_SIZE": "5",
            "EASYHUB_DB_MAX_OVERFLOW": "5",
            "EASYHUB_RATE_LIMIT_ENABLED": "false",
            "EASYHUB_LOG_REQUESTS": "true",
        }
    )
    env.pop("EASYHUB_DEMO_LOGIN_CODE", None)
    return env


class BackendProcess:
    def __init__(
        self,
        env: dict[str, str],
        log_path: Path,
        port: int = BACKEND_PORT,
    ) -> None:
        self.env = env
        self.log_path = log_path
        self.port = port
        self.process: subprocess.Popen[bytes] | None = None
        self.log_handle = None
        self.starts = 0

    def start(self) -> None:
        if self.process is not None and self.process.poll() is None:
            raise VerificationError("backend process is already running")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_handle = open(self.log_path, "ab")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--workers",
                "1",
                "--proxy-headers",
                "--forwarded-allow-ips=127.0.0.1",
                "--log-level",
                "info",
            ],
            cwd=str(BACKEND_DIR),
            env=self.env,
            stdout=self.log_handle,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        self.starts += 1
        self.wait_ready()

    def wait_ready(self, timeout: float = 90.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        last_error = ""
        while time.time() < deadline:
            if self.process is not None and self.process.poll() is not None:
                last_error = f"process exited with {self.process.returncode}"
                break
            try:
                response = raw_http(
                    "GET",
                    "/api/v1/ready",
                    port=self.port,
                    timeout=3,
                )
                if response["status"] == 200:
                    payload = json.loads(response["body"])
                    if payload.get("database") == "ok" and payload.get("cache") == "redis":
                        return payload
                    last_error = f"unexpected readiness payload: {payload}"
                else:
                    last_error = f"readiness HTTP {response['status']}"
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.4)
        raise VerificationError(
            f"backend did not become ready in {timeout}s: {last_error}\n"
            f"{self.log_excerpt()}"
        )

    def stop(self) -> None:
        process = self.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=12)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        self.process = None
        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None
        wait_port_closed(self.port)

    def log_excerpt(self, limit: int = 8000) -> str:
        if not self.log_path.exists():
            return ""
        return self.log_path.read_text(encoding="utf-8", errors="replace")[-limit:]


def build_nginx_config() -> tuple[str, str]:
    source = SOURCE_CONF.read_text(encoding="utf-8")
    required = [
        "location = /easyhub {",
        "return 301 /easyhub/;",
        "location /easyhub/api/ {",
        "proxy_pass http://127.0.0.1:8000/api/;",
        "proxy_set_header X-Forwarded-Prefix /easyhub;",
        "location /easyhub/ {",
        "alias /opt/easyhub/frontend/;",
        "index index.html;",
        "try_files $uri $uri/ /easyhub/index.html;",
        'add_header Cache-Control "no-store";',
    ]
    missing = [item for item in required if item not in source]
    if missing:
        raise VerificationError(f"source Nginx rules missing fragments: {missing}")
    old_upstream = "proxy_pass http://127.0.0.1:8000/api/;"
    new_upstream = "proxy_pass http://127.0.0.1:8033/api/;"
    if source.count(old_upstream) != 1:
        raise VerificationError("expected exactly one upstream proxy_pass line")
    rules = source.replace(old_upstream, new_upstream)
    rules = "\n".join(f"        {line}" if line else "" for line in rules.splitlines())
    config = (
        "worker_processes 1;\n"
        "pid /tmp/easyhub-nginx.pid;\n"
        "error_log /dev/stderr info;\n"
        "events { worker_connections 1024; }\n"
        "http {\n"
        "    access_log /dev/stdout;\n"
        "    default_type application/octet-stream;\n"
        "    client_body_temp_path /tmp/client_temp;\n"
        "    proxy_temp_path /tmp/proxy_temp;\n"
        "    fastcgi_temp_path /tmp/fastcgi_temp;\n"
        "    uwsgi_temp_path /tmp/uwsgi_temp;\n"
        "    scgi_temp_path /tmp/scgi_temp;\n"
        "    server {\n"
        f"        listen {NGINX_PORT};\n"
        "        server_name _;\n"
        f"{rules}\n"
        "    }\n"
        "}\n"
    )
    return config, sha256_bytes(source.encode("utf-8"))


def start_nginx(config_path: Path) -> dict[str, Any]:
    config_wsl = wsl_path(config_path)
    dist_wsl = wsl_path(DIST_DIR)
    container_id = wsl_run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            NGINX_CONTAINER,
            "--network",
            "host",
            "--entrypoint",
            "nginx",
            "-v",
            f"{dist_wsl}:/opt/easyhub/frontend:ro",
            "-v",
            f"{config_wsl}:/etc/nginx/nginx.conf:ro",
            NGINX_IMAGE,
            "-g",
            "daemon off;",
        ],
        timeout=90,
    ).stdout.strip()
    deadline = time.time() + 25
    last_error = ""
    while time.time() < deadline:
        try:
            response = raw_http("GET", "/easyhub/", timeout=3)
            if response["status"] == 200:
                break
            last_error = f"HTTP {response['status']}"
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.3)
    else:
        logs = wsl_run(["docker", "logs", NGINX_CONTAINER], timeout=30).stdout
        raise VerificationError(
            f"nginx did not start serving port {NGINX_PORT}: {last_error}\n{logs[-6000:]}"
        )
    version = wsl_run(
        ["docker", "exec", NGINX_CONTAINER, "nginx", "-v"], timeout=30
    ).stdout.strip()
    inspect_raw = wsl_run(
        [
            "docker",
            "inspect",
            NGINX_CONTAINER,
            "--format",
            "{{json .}}",
        ],
        timeout=30,
    ).stdout
    inspected_payload = json.loads(inspect_raw)
    inspected = (
        inspected_payload[0]
        if isinstance(inspected_payload, list)
        else inspected_payload
    )
    return {
        "container_id": container_id,
        "container_name": NGINX_CONTAINER,
        "image_ref": inspected["Config"]["Image"],
        "image_id": inspected["Image"],
        "binary_version": version,
        "network_mode": inspected["HostConfig"]["NetworkMode"],
        "mounts": [
            {
                "type": item.get("Type"),
                "source": item.get("Source"),
                "destination": item.get("Destination"),
                "read_only": not bool(item.get("RW")),
            }
            for item in inspected.get("Mounts", [])
        ],
    }


def nginx_logs() -> str:
    return wsl_run(["docker", "logs", NGINX_CONTAINER], timeout=30).stdout


def parse_access_logs(log_text: str) -> dict[str, Any]:
    access_pattern = re.compile(
        r'"([A-Z]+) ([^ ]+) HTTP/[^"]+" (\d{3}) '
    )
    entries: list[dict[str, Any]] = []
    for line in log_text.splitlines():
        match = access_pattern.search(line)
        if match:
            entries.append(
                {
                    "method": match.group(1),
                    "path": match.group(2),
                    "status": int(match.group(3)),
                }
            )
    unique_paths = sorted({entry["path"] for entry in entries})
    non_subpath = [
        entry["path"]
        for entry in entries
        if not (
            entry["path"] == "/easyhub"
            or entry["path"].startswith("/easyhub/")
        )
    ]
    upstream_refused = [
        line
        for line in log_text.splitlines()
        if "connect() failed" in line and "upstream" in line
    ]
    return {
        "request_count": len(entries),
        "unique_paths": unique_paths,
        "non_subpath_requests": sorted(set(non_subpath)),
        "status_counts": {
            str(status): sum(1 for entry in entries if entry["status"] == status)
            for status in sorted({entry["status"] for entry in entries})
        },
        "upstream_refused_count": len(upstream_refused),
        "upstream_refused_sample": upstream_refused[:4],
    }


def assert_condition(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def launch_browser(playwright: Any) -> Any:
    candidates = [
        ("chrome-channel", {"channel": "chrome"}),
        (
            "chrome-executable",
            {
                "executable_path": str(
                    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
                )
            },
        ),
        (
            "edge-executable",
            {
                "executable_path": str(
                    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
                )
            },
        ),
        ("playwright-chromium", {}),
    ]
    errors: list[str] = []
    for name, options in candidates:
        if "executable_path" in options and not Path(options["executable_path"]).is_file():
            continue
        try:
            return playwright.chromium.launch(headless=True, **options)
        except PlaywrightError as exc:
            errors.append(f"{name}: {exc}")
    raise VerificationError("could not launch Chromium: " + " | ".join(errors))


def parse_build_stamp(text: str) -> dict[str, str]:
    normalized = " ".join(text.split())
    match = re.search(
        r"deploy\s*·\s*v([^\s·]+)\s*·\s*([0-9a-f]{7,40}|unknown)\s*·\s*"
        r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})",
        normalized,
    )
    if not match:
        raise VerificationError(f"unexpected deploy build stamp: {text!r}")
    return {
        "label": normalized,
        "mode": "deploy",
        "version": match.group(1),
        "commit": match.group(2),
        "built_at": match.group(3),
    }


def session_report(session: dict[str, Any]) -> dict[str, Any]:
    keys = ["name", "domain", "path", "httpOnly", "secure", "sameSite"]
    return {key: session[key] for key in keys} | {
        "has_value": bool(session["value"])
    }


def verify_browser_flow(
    browser: Any,
    backend: BackendProcess,
) -> dict[str, Any]:
    context = browser.new_context(
        viewport={"width": 1440, "height": 1000},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        accept_downloads=True,
    )
    page = context.new_page()
    page.set_default_timeout(20000)

    requests: list[dict[str, str]] = []
    responses: list[dict[str, Any]] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    def on_request(request: Any) -> None:
        parsed = urllib.parse.urlparse(request.url)
        if parsed.scheme not in {"http", "https"}:
            return
        requests.append(
            {
                "method": request.method,
                "scheme": parsed.scheme,
                "host": parsed.netloc,
                "path": parsed.path,
                "query": parsed.query,
            }
        )

    def on_response(response: Any) -> None:
        parsed = urllib.parse.urlparse(response.url)
        if parsed.scheme not in {"http", "https"}:
            return
        entry = {
            "status": response.status,
            "method": response.request.method,
            "host": parsed.netloc,
            "path": parsed.path,
        }
        responses.append(entry)

    def on_console(message: Any) -> None:
        if message.type != "error":
            return
        location = message.location or {}
        console_errors.append(f"{location.get('url', '')} :: {message.text}")

    context.on("request", on_request)
    context.on("response", on_response)
    page.on("console", on_console)
    page.on("pageerror", lambda error: page_errors.append(str(error)))

    try:
        bootstrap_login_response = context.request.post(
            f"{AGENT_API}/auth/login",
            data={"username": ADMIN_USERNAME, "password": ADMIN_PASSWORD},
        )
        assert_condition(
            bootstrap_login_response.status == 200,
            "context bootstrap login returned HTTP "
            f"{bootstrap_login_response.status}",
        )
        bootstrap_cookie = next(
            (
                cookie
                for cookie in context.cookies(APP_URL)
                if cookie["name"] == "easyhub_session"
            ),
            None,
        )
        assert_condition(
            bootstrap_cookie is not None and bool(bootstrap_cookie["value"]),
            "context bootstrap login did not set easyhub_session cookie",
        )

        page.goto(APP_URL, wait_until="domcontentloaded")
        page.wait_for_selector(".app", timeout=25000)
        page.wait_for_selector(".api-banner", state="detached", timeout=25000)
        page.locator("header .user").click()
        page.wait_for_selector(".usermenu")
        bootstrap_stamp_text = page.locator(
            ".usermenu .build-stamp-menu"
        ).inner_text()
        bootstrap_stamp = parse_build_stamp(bootstrap_stamp_text)
        with page.expect_response(
            lambda response: (
                urllib.parse.urlparse(response.url).path
                == "/easyhub/api/v1/auth/logout"
                and response.request.method == "POST"
                and response.status == 204
            ),
            timeout=20000,
        ) as logout_info:
            page.locator(".usermenu button").last.click()
        logout_response = logout_info.value
        page.wait_for_selector("#login-username")
        page.wait_for_selector(".app", state="detached", timeout=25000)
        page.keyboard.press("Escape")
        page.wait_for_selector(".usermenu", state="detached", timeout=10000)

        login_stamp_text = page.locator(".build-stamp").first.inner_text()
        login_stamp = parse_build_stamp(login_stamp_text)
        assert_condition(
            bootstrap_stamp["version"] == login_stamp["version"]
            and bootstrap_stamp["commit"] == login_stamp["commit"],
            "authenticated bootstrap and login-page build stamps disagree",
        )

        page.fill("#login-username", ADMIN_USERNAME)
        page.fill("#login-password", ADMIN_PASSWORD)
        with page.expect_response(
            lambda response: (
                urllib.parse.urlparse(response.url).path
                == "/easyhub/api/v1/auth/login"
                and response.request.method == "POST"
                and response.status == 200
            ),
            timeout=20000,
        ) as login_info:
            page.locator(".login-btn").click()
        login_response = login_info.value

        page.wait_for_selector(".app", timeout=25000)
        page.wait_for_selector(".api-banner", state="detached", timeout=25000)

        cookies = context.cookies(APP_URL)
        session_cookie = next(
            (cookie for cookie in cookies if cookie["name"] == "easyhub_session"),
            None,
        )
        assert_condition(
            session_cookie is not None,
            "login did not set easyhub_session cookie",
        )
        assert_condition(
            bool(session_cookie["value"])
            and session_cookie["httpOnly"]
            and session_cookie["path"] == "/"
            and session_cookie["sameSite"] == "Lax"
            and not session_cookie["secure"],
            f"unexpected session cookie attributes: {session_cookie}",
        )
        assert_condition(
            session_cookie["value"] != bootstrap_cookie["value"],
            "UI login did not rotate the bootstrap session cookie",
        )
        page.locator("header .user").click()
        page.wait_for_selector(".usermenu")
        menu_stamp_text = page.locator(".usermenu .build-stamp-menu").inner_text()
        menu_build = parse_build_stamp(menu_stamp_text)
        assert_condition(
            menu_build["version"] == bootstrap_stamp["version"]
            and menu_build["commit"] == bootstrap_stamp["commit"]
            and menu_build["version"] == login_stamp["version"]
            and menu_build["commit"] == login_stamp["commit"],
            "login and menu build stamps disagree",
        )
        page.keyboard.press("Escape")
        page.wait_for_selector(".usermenu", state="detached")

        page.locator("header nav button", has_text="工具集市").first.click()
        page.wait_for_selector(".search-band")
        page.wait_for_selector(".resource")

        search_pattern = re.compile(r"/easyhub/api/v1/tools$")

        def is_search_response(response: Any) -> bool:
            parsed = urllib.parse.urlparse(response.url)
            query = urllib.parse.parse_qs(parsed.query)
            return (
                bool(search_pattern.search(parsed.path))
                and query.get("q") == [SEARCH_TERM]
                and response.status == 200
            )

        with page.expect_response(is_search_response, timeout=20000) as search_info:
            page.get_by_label("搜索工具", exact=True).fill(SEARCH_TERM)
        search_response = search_info.value
        search_payload = search_response.json()
        search_items = search_payload.get("items", [])
        assert_condition(
            any(item.get("id") == TOOL_ID for item in search_items),
            f"{TOOL_ID} missing from search response",
        )

        card = page.locator(".resource", has_text=TOOL_NAME).first
        card.wait_for(state="visible")
        with page.expect_response(
            lambda response: (
                urllib.parse.urlparse(response.url).path
                == f"/easyhub/api/v1/tools/{TOOL_ID}"
                and response.status == 200
            ),
            timeout=20000,
        ) as detail_info:
            card.locator(".card-name").click()
        detail_response = detail_info.value
        detail_payload = detail_response.json()
        assert_condition(
            detail_payload.get("id") == TOOL_ID
            and detail_payload.get("name") == TOOL_NAME,
            f"unexpected detail response: {detail_payload}",
        )

        page.wait_for_selector("dialog[open] .detail h2")
        heading = page.locator("dialog[open] .detail h2").inner_text().strip()
        assert_condition(heading == TOOL_NAME, f"unexpected detail heading: {heading}")
        page.wait_for_selector(
            "dialog[open] .detail .version-picker select:not([disabled])"
        )
        page.wait_for_function(
            "() => {"
            " const b=document.querySelector('dialog[open] .detail .tools button.primary');"
            " return Boolean(b) && !b.disabled;"
            "}"
        )
        detail_hash = urllib.parse.urlparse(page.url).fragment
        assert_condition(
            detail_hash == f"tool/{TOOL_ID}",
            f"detail did not update hash: {detail_hash!r}",
        )

        page.screenshot(path=str(SCREENSHOT_PATH), full_page=False)
        assert_condition(
            SCREENSHOT_PATH.exists() and SCREENSHOT_PATH.stat().st_size > 10_000,
            "main-flow screenshot was not written",
        )

        download_button = page.locator(
            "dialog[open] .detail .tools button.primary"
        )
        with page.expect_download(timeout=30000) as download_info:
            download_button.click()
        download = download_info.value
        download_fd, download_filename = tempfile.mkstemp(
            prefix="easyhub-download-", suffix=".zip"
        )
        os.close(download_fd)
        download_path = Path(download_filename)
        try:
            download.save_as(str(download_path))
            downloaded_bytes = download_path.read_bytes()
        finally:
            download_path.unlink(missing_ok=True)

        assert_condition(
            download.suggested_filename == ARTIFACT_FILENAME,
            f"unexpected download filename: {download.suggested_filename}",
        )
        with zipfile.ZipFile(_bytes_io(downloaded_bytes)) as archive:
            names = archive.namelist()
            assert_condition(
                ARTIFACT_MEMBER in names,
                f"{ARTIFACT_MEMBER} missing from downloaded archive: {names}",
            )
            member_text = archive.read(ARTIFACT_MEMBER).decode("utf-8")
        assert_condition(
            member_text == ARTIFACT_TEXT,
            f"unexpected downloaded content: {member_text!r}",
        )
        download_content_paths = [
            item["path"]
            for item in requests
            if item["path"].startswith("/easyhub/api/v1/downloads/")
            and item["path"].endswith("/content")
        ]
        assert_condition(
            bool(download_content_paths),
            "download did not request content through /easyhub/api/v1/downloads/",
        )
        download_url_path = download_content_paths[-1]

        page.wait_for_timeout(500)
        page.keyboard.press("Escape")
        page.wait_for_selector("dialog[open]", state="detached")

        deep_link_url = f"{APP_URL}#tool/{TOOL_ID}"
        page.goto(deep_link_url, wait_until="domcontentloaded")
        page.wait_for_selector("dialog[open] .detail h2")
        initial_deep_link_heading = (
            page.locator("dialog[open] .detail h2").inner_text().strip()
        )
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".app")
        page.wait_for_selector("dialog[open] .detail h2")
        reloaded_heading = page.locator("dialog[open] .detail h2").inner_text().strip()
        reloaded_url = page.url
        assert_condition(
            initial_deep_link_heading == TOOL_NAME
            and reloaded_heading == TOOL_NAME
            and urllib.parse.urlparse(reloaded_url).fragment == f"tool/{TOOL_ID}",
            f"hash deep-link reload failed: {reloaded_url}",
        )
        page.wait_for_load_state("networkidle", timeout=15000)
        page.wait_for_timeout(300)

        outage_path = "/easyhub/api/v1/ready"
        backend.stop()
        assert_condition(
            wait_port_closed(BACKEND_PORT),
            f"backend port {BACKEND_PORT} stayed open during outage",
        )
        outage_response = raw_http("GET", outage_path, timeout=15)
        outage_payload = outage_response["body"].decode("utf-8", errors="replace")
        assert_condition(
            outage_response["status"] in {502, 503},
            f"backend outage returned HTTP {outage_response['status']}",
        )
        static_during_outage = raw_http("GET", "/easyhub/", timeout=10)
        assert_condition(
            static_during_outage["status"] == 200,
            "frontend did not remain available during backend outage",
        )

        backend.start()
        recovered_ready = raw_http("GET", outage_path, timeout=15)
        recovered_payload = json.loads(recovered_ready["body"])
        assert_condition(
            recovered_ready["status"] == 200
            and recovered_payload.get("database") == "ok"
            and recovered_payload.get("cache") == "redis",
            f"subpath readiness failed after recovery: {recovered_payload}",
        )

        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("dialog[open] .detail h2")
        recovered_heading = page.locator("dialog[open] .detail h2").inner_text().strip()
        page.wait_for_load_state("networkidle", timeout=15000)
        page.wait_for_timeout(500)
        assert_condition(
            recovered_heading == TOOL_NAME,
            "hash deep link did not continue after backend recovery",
        )

        http_requests = [item for item in requests if item["host"] == f"127.0.0.1:{NGINX_PORT}"]
        unexpected_hosts = sorted(
            {item["host"] for item in requests if item["host"] != f"127.0.0.1:{NGINX_PORT}"}
        )
        non_subpath_requests = sorted(
            {
                item["path"]
                for item in requests
                if not (
                    item["path"] == "/easyhub"
                    or item["path"].startswith("/easyhub/")
                )
            }
        )
        root_api_requests = sorted(
            {
                item["path"]
                for item in requests
                if item["path"].startswith("/api/")
            }
        )
        api_requests = [
            item for item in requests if "/api/" in item["path"]
        ]
        wrong_api_prefixes = sorted(
            {
                item["path"]
                for item in api_requests
                if not item["path"].startswith("/easyhub/api/")
            }
        )
        api_paths = sorted({item["path"] for item in api_requests})
        error_responses = [
            item
            for item in responses
            if item["status"] >= 400
        ]

        assert_condition(not unexpected_hosts, f"unexpected request hosts: {unexpected_hosts}")
        assert_condition(
            not non_subpath_requests,
            f"browser issued non-subpath requests: {non_subpath_requests}",
        )
        assert_condition(not root_api_requests, f"browser called root API: {root_api_requests}")
        assert_condition(
            not wrong_api_prefixes,
            f"browser API requests missed /easyhub/api/ prefix: {wrong_api_prefixes}",
        )
        assert_condition(
            any(path == "/easyhub/api/v1/auth/login" for path in api_paths)
            and any(path == "/easyhub/api/v1/auth/logout" for path in api_paths)
            and any(path == f"/easyhub/api/v1/tools/{TOOL_ID}" for path in api_paths)
            and any(path == f"/easyhub/api/v1/tools/{TOOL_ID}/downloads" for path in api_paths)
            and any(
                path.startswith("/easyhub/api/v1/downloads/")
                and path.endswith("/content")
                for path in api_paths
            ),
            f"expected API calls missing from browser trace: {api_paths}",
        )
        assert_condition(not error_responses, f"browser received error responses: {error_responses}")
        assert_condition(not console_errors, f"browser console errors: {console_errors}")
        assert_condition(not page_errors, f"browser page errors: {page_errors}")

        return {
            "browser_version": browser.version,
            "viewport": "1440x1000",
            "url": APP_URL,
            "build": menu_build,
            "login": {
                "username": ADMIN_USERNAME,
                "response_status": login_response.status,
                "session": session_report(session_cookie),
            },
            "search": {
                "term": SEARCH_TERM,
                "response_status": search_response.status,
                "matched_ids": [item.get("id") for item in search_items],
                "ui_card_visible": card.is_visible(),
            },
            "detail": {
                "tool_id": TOOL_ID,
                "name": heading,
                "response_status": detail_response.status,
                "hash": f"#tool/{TOOL_ID}",
            },
            "download": {
                "filename": download.suggested_filename,
                "size_bytes": len(downloaded_bytes),
                "sha256": sha256_bytes(downloaded_bytes),
                "archive_member": ARTIFACT_MEMBER,
                "member_text": member_text,
                "content_request_path": download_url_path,
                "browser_blob_scheme": urllib.parse.urlparse(download.url).scheme,
            },
            "hash_deep_link": {
                "navigated_url": deep_link_url,
                "navigated_heading": initial_deep_link_heading,
                "reloaded_url": reloaded_url,
                "reloaded_heading": reloaded_heading,
                "post_recovery_heading": recovered_heading,
            },
            "network": {
                "http_request_count": len(http_requests),
                "unique_paths": sorted({item["path"] for item in http_requests}),
                "api_request_count": len(api_requests),
                "api_paths": api_paths,
                "unexpected_hosts": unexpected_hosts,
                "non_subpath_requests": non_subpath_requests,
                "root_api_requests": root_api_requests,
                "wrong_api_prefixes": wrong_api_prefixes,
                "error_responses": error_responses,
            },
            "auth_bootstrap": {
                "clean_bootstrap_login_status": bootstrap_login_response.status,
                "clean_bootstrap_session": session_report(bootstrap_cookie),
                "clean_bootstrap_authenticated_ui": True,
                "clean_bootstrap_logout": {
                    "method": logout_response.request.method,
                    "path": urllib.parse.urlparse(logout_response.url).path,
                    "status": logout_response.status,
                    "login_form_visible_after_logout": True,
                    "cookie_rotated_after_ui_login": (
                        session_cookie["value"] != bootstrap_cookie["value"]
                    ),
                },
                "unexpected_error_response_count": len(error_responses),
                "unexpected_console_error_count": len(console_errors),
                "unexpected_page_error_count": len(page_errors),
            },
            "console_errors": console_errors,
            "page_errors": page_errors,
            "screenshot": {
                "path": str(SCREENSHOT_PATH.relative_to(ROOT)).replace("\\", "/"),
                "size_bytes": SCREENSHOT_PATH.stat().st_size,
                "sha256": sha256_bytes(SCREENSHOT_PATH.read_bytes()),
            },
            "outage_recovery": {
                "backend_down_path": outage_path,
                "backend_down_status": outage_response["status"],
                "backend_down_reason": outage_response["reason"],
                "backend_down_body_excerpt": outage_payload[:300],
                "static_status_during_outage": static_during_outage["status"],
                "recovered_status": recovered_ready["status"],
                "recovered_ready": recovered_payload,
                "browser_reloaded_after_recovery": True,
            },
        }
    finally:
        context.close()


def _bytes_io(value: bytes) -> Any:
    import io

    return io.BytesIO(value)


def cleanup_resources(
    *,
    password: str | None,
    backend: BackendProcess | None,
    container_started: bool,
    runtime_dir: Path | None,
    report_holder: dict[str, Any],
) -> dict[str, Any]:
    cleanup: dict[str, Any] = {}

    try:
        if backend is not None:
            backend.stop()
            cleanup["backend_stopped"] = backend.process is None
            report_holder["backend_log_excerpt"] = backend.log_excerpt(5000)
        else:
            cleanup["backend_stopped"] = True
    except Exception as exc:
        cleanup["backend_stop_error"] = f"{type(exc).__name__}: {exc}"

    try:
        existing = wsl_run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"name=^{NGINX_CONTAINER}$",
                "--format",
                "{{.Names}}",
            ],
            timeout=30,
        ).stdout.strip()
        if existing:
            try:
                report_holder["nginx_log_excerpt"] = nginx_logs()[-8000:]
            except Exception:
                pass
            wsl_run(["docker", "stop", "-t", "5", NGINX_CONTAINER], timeout=30)
            wsl_run(["docker", "rm", NGINX_CONTAINER], timeout=30)
        remaining = wsl_run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                f"name=^{NGINX_CONTAINER}$",
                "--format",
                "{{.Names}}",
            ],
            timeout=30,
        ).stdout.strip()
        cleanup["nginx_container_removed"] = remaining == ""
    except Exception as exc:
        cleanup["nginx_container_error"] = f"{type(exc).__name__}: {exc}"

    try:
        if password is not None:
            drop_database(password)
            exists = database_exists(password)
            cleanup["database_dropped"] = not exists
        else:
            cleanup["database_dropped"] = None
    except Exception as exc:
        cleanup["database_cleanup_error"] = f"{type(exc).__name__}: {exc}"

    try:
        cleanup["redis_namespace_keys_removed"] = cleanup_redis_prefix()
    except Exception as exc:
        cleanup["redis_cleanup_error"] = f"{type(exc).__name__}: {exc}"

    if runtime_dir is not None and runtime_dir.exists():
        shutil.rmtree(runtime_dir, ignore_errors=True)
        cleanup["runtime_dir_removed"] = not runtime_dir.exists()

    cleanup["port_8033_open"] = port_open(BACKEND_PORT)
    cleanup["port_8041_open"] = port_open(NGINX_PORT)
    cleanup["ok"] = (
        cleanup.get("backend_stopped") is True
        and cleanup.get("nginx_container_removed") is True
        and cleanup.get("database_dropped") is True
        and cleanup["port_8033_open"] is False
        and cleanup["port_8041_open"] is False
        and "backend_stop_error" not in cleanup
        and "nginx_container_error" not in cleanup
        and "database_cleanup_error" not in cleanup
        and "redis_cleanup_error" not in cleanup
    )
    return cleanup


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "generated_at": utc_now(),
        "verification": "RA-AC-34 actual Nginx subpath verification",
        "status": "RUNNING",
        "failures": [],
        "environment": {
            "platform": sys.platform,
            "docker_engine": "WSL2 Ubuntu /var/run/docker.sock",
            "docker_cli": "wsl.exe -e docker",
            "nginx_image": NGINX_IMAGE,
            "frontend_dist": str(DIST_DIR.relative_to(ROOT)).replace("\\", "/"),
            "backend_port": BACKEND_PORT,
            "nginx_port": NGINX_PORT,
            "mysql_endpoint": f"{MYSQL_HOST}:{MYSQL_PORT}",
            "redis_endpoint": f"{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}",
            "mysql_container": MYSQL_CONTAINER,
            "redis_container": REDIS_CONTAINER,
        },
        "connectivity_path": [
            "Playwright Chromium (Windows) -> http://127.0.0.1:8041",
            f"Temporary nginx container uses --network host and listens on {NGINX_PORT}",
            "nginx proxy_pass -> http://127.0.0.1:8033/api/ in the shared WSL network namespace",
            "WSL2 mirrored localhost -> Windows uvicorn 127.0.0.1:8033",
        ],
    }

    password: str | None = None
    backend: BackendProcess | None = None
    container_started = False
    runtime_dir: Path | None = None
    exit_code = 1

    try:
        assert_condition(
            not port_open(BACKEND_PORT),
            f"port {BACKEND_PORT} is already in use before verification",
        )
        assert_condition(
            not port_open(NGINX_PORT),
            f"port {NGINX_PORT} is already in use before verification",
        )
        assert_condition(DIST_DIR.joinpath("index.html").is_file(), "dist-deploy/index.html missing")
        assert_condition(SOURCE_CONF.is_file(), "nginx subpath source config missing")

        running_mysql = wsl_run(
            ["docker", "inspect", "-f", "{{.State.Running}}", MYSQL_CONTAINER],
            timeout=30,
        ).stdout.strip()
        running_redis = wsl_run(
            ["docker", "inspect", "-f", "{{.State.Running}}", REDIS_CONTAINER],
            timeout=30,
        ).stdout.strip()
        assert_condition(running_mysql == "true", f"{MYSQL_CONTAINER} is not running")
        assert_condition(running_redis == "true", f"{REDIS_CONTAINER} is not running")

        password = mysql_password()
        redis_cleared_before = cleanup_redis_prefix()
        initialize_database(password)
        report["database_bootstrap"] = {
            "database": DATABASE,
            "drop_create": True,
            "redis_namespace_keys_cleared_before": redis_cleared_before,
        }

        runtime_dir = Path(tempfile.mkdtemp(prefix="easyhub-nginx-subpath-"))
        storage_dir = runtime_dir / "storage"
        backend_log = runtime_dir / "backend.log"
        database_url = (
            "mysql+pymysql://root:"
            + urllib.parse.quote(password, safe="")
            + f"@{MYSQL_HOST}:{MYSQL_PORT}/{DATABASE}?charset=utf8mb4"
        )
        env = backend_environment(storage_dir, database_url)

        migration = run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=env,
            timeout=180,
        )
        revision = mysql_scalar(password, DATABASE, "SELECT version_num FROM alembic_version")
        table_count = mysql_scalar(
            password,
            "information_schema",
            f"SELECT COUNT(*) FROM TABLES WHERE TABLE_SCHEMA='{DATABASE}'",
        )
        report["database_bootstrap"].update(
            {
                "alembic_upgrade_exit_code": migration.returncode,
                "alembic_upgrade_output": (migration.stdout or "").strip()[-2500:],
                "alembic_revision": revision,
                "table_count": table_count,
            }
        )
        assert_condition(bool(revision) and table_count > 20, "Alembic schema was not created")

        backend = BackendProcess(env, backend_log)
        backend.start()
        seed_counts = mysql_row(
            password,
            DATABASE,
            "SELECT (SELECT COUNT(*) FROM organizations), "
            "(SELECT COUNT(*) FROM persons), "
            "(SELECT COUNT(*) FROM tools), "
            "(SELECT COUNT(*) FROM tool_versions)",
        )
        report["database_bootstrap"].update(
            {
                "seed_on_start": True,
                "seeded_rows": {
                    "organizations": seed_counts[0],
                    "persons": seed_counts[1],
                    "tools": seed_counts[2],
                    "tool_versions": seed_counts[3],
                },
            }
        )
        assert_condition(seed_counts[0] >= 1 and seed_counts[2] >= 1, "database seed did not run")

        direct_ready = raw_http(
            "GET", "/api/v1/ready", host=MYSQL_HOST, port=BACKEND_PORT, timeout=10
        )
        direct_ready_payload = json.loads(direct_ready["body"])
        assert_condition(
            direct_ready["status"] == 200
            and direct_ready_payload.get("database") == "ok"
            and direct_ready_payload.get("cache") == "redis",
            f"direct backend readiness failed: {direct_ready_payload}",
        )
        report["backend"] = {
            "url": f"http://{MYSQL_HOST}:{BACKEND_PORT}",
            "bind": "127.0.0.1",
            "database_url": (
                f"mysql+pymysql://root:***@{MYSQL_HOST}:{MYSQL_PORT}/{DATABASE}"
                "?charset=utf8mb4"
            ),
            "redis_url": f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}",
            "cache_namespace": CACHE_NAMESPACE,
            "direct_ready": direct_ready_payload,
            "startup_count": backend.starts,
        }

        nginx_config_text, source_conf_sha = build_nginx_config()
        nginx_config_path = runtime_dir / "nginx.conf"
        nginx_config_path.write_text(nginx_config_text, encoding="utf-8")
        nginx_info = start_nginx(nginx_config_path)
        container_started = True
        report["nginx"] = nginx_info
        report["nginx"]["source_conf"] = {
            "path": str(SOURCE_CONF.relative_to(ROOT)).replace("\\", "/"),
            "sha256": source_conf_sha,
            "copied_location_rules": True,
            "only_rule_rewrite": {
                "from": "proxy_pass http://127.0.0.1:8000/api/;",
                "to": "proxy_pass http://127.0.0.1:8033/api/;",
                "reason": "verify backend is isolated on port 8033",
            },
        }
        report["nginx"]["generated_config_sha256"] = sha256_bytes(
            nginx_config_text.encode("utf-8")
        )

        nginx_ready = raw_http("GET", "/easyhub/api/v1/ready", timeout=10)
        nginx_ready_payload = json.loads(nginx_ready["body"])
        assert_condition(
            nginx_ready["status"] == 200
            and nginx_ready_payload.get("database") == "ok"
            and nginx_ready_payload.get("cache") == "redis",
            f"subpath readiness failed: {nginx_ready_payload}",
        )

        redirect = raw_http("GET", "/easyhub", timeout=10)
        redirect_location = redirect["headers"].get("location", "")
        assert_condition(
            redirect["status"] == 301
            and urllib.parse.urlparse(redirect_location).path == "/easyhub/",
            f"unexpected /easyhub redirect: {redirect}",
        )
        frontend_response = raw_http("GET", "/easyhub/", timeout=10)
        local_index = DIST_DIR.joinpath("index.html").read_bytes()
        assert_condition(frontend_response["status"] == 200, "frontend did not return 200")
        assert_condition(
            sha256_bytes(frontend_response["body"]) == sha256_bytes(local_index),
            "served frontend bytes do not match dist-deploy/index.html",
        )
        assert_condition(
            frontend_response["headers"].get("cache-control") == "no-store",
            "frontend Cache-Control header mismatch",
        )
        fallback_path = "/easyhub/nonexistent/hash/deep-link"
        fallback_response = raw_http("GET", fallback_path, timeout=10)
        assert_condition(
            fallback_response["status"] == 200
            and sha256_bytes(fallback_response["body"]) == sha256_bytes(local_index),
            "SPA fallback did not return the deployed index",
        )
        report["http_checks"] = {
            "redirect": {
                "request": "GET /easyhub",
                "status": redirect["status"],
                "location": redirect_location,
            },
            "frontend": {
                "request": "GET /easyhub/",
                "status": frontend_response["status"],
                "bytes": len(frontend_response["body"]),
                "sha256": sha256_bytes(frontend_response["body"]),
                "matches_dist_index": True,
                "cache_control": frontend_response["headers"].get("cache-control"),
            },
            "spa_fallback": {
                "request": f"GET {fallback_path}",
                "status": fallback_response["status"],
                "matches_dist_index": True,
            },
            "ready": {
                "request": "GET /easyhub/api/v1/ready",
                "status": nginx_ready["status"],
                "payload": nginx_ready_payload,
            },
        }

        logs_before_browser = nginx_logs()
        report["nginx"]["logs_before_browser"] = {
            "error_lines": [
                line
                for line in logs_before_browser.splitlines()
                if "[error]" in line or "[emerg]" in line or "[crit]" in line
            ]
        }

        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                report["browser"] = verify_browser_flow(browser, backend)
            finally:
                browser.close()

        time.sleep(0.5)
        final_logs = nginx_logs()
        parsed_logs = parse_access_logs(final_logs)
        report["nginx"]["access_log"] = parsed_logs
        report["nginx"]["upstream_error_sample"] = parsed_logs["upstream_refused_sample"]
        assert_condition(
            parsed_logs["request_count"] > 0
            and not parsed_logs["non_subpath_requests"],
            f"nginx saw root/non-subpath requests: {parsed_logs['non_subpath_requests']}",
        )
        assert_condition(
            parsed_logs["upstream_refused_count"] >= 1,
            "nginx log did not record the expected backend refusal",
        )
        assert_condition(
            report["browser"]["build"]["mode"] == "deploy",
            "browser did not report a deploy build",
        )

        report["status"] = "PASS"
        exit_code = 0
    except Exception as exc:
        report["status"] = "FAIL"
        report["failures"].append(f"{type(exc).__name__}: {exc}")
        report["traceback"] = traceback.format_exc()[-10000:]
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        cleanup = cleanup_resources(
            password=password,
            backend=backend,
            container_started=container_started,
            runtime_dir=runtime_dir,
            report_holder=report,
        )
        report["cleanup"] = cleanup
        if report["status"] == "PASS" and not cleanup["ok"]:
            report["status"] = "FAIL"
            report["failures"].append("cleanup did not complete cleanly")
            exit_code = 1
        report["generated_at"] = utc_now()
        rendered = json.dumps(report, ensure_ascii=False, indent=2)
        if password:
            for secret in {password, urllib.parse.quote(password, safe="")}:
                if secret:
                    rendered = rendered.replace(secret, "***")
        REPORT_PATH.write_text(rendered + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "status": report["status"],
                "report": str(REPORT_PATH.relative_to(ROOT)).replace("\\", "/"),
                "screenshot": (
                    report.get("browser", {}).get("screenshot", {}).get("path")
                    if report["status"] == "PASS"
                    else None
                ),
                "cleanup_ok": report.get("cleanup", {}).get("ok"),
            },
            ensure_ascii=False,
        )
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
