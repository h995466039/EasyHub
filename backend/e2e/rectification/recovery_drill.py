#!/usr/bin/env python3
"""RA-AC-35 isolated same-version backup and restore drill."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import socket
import stat
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pymysql
import requests

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent.parent
REPO_ROOT = BACKEND_DIR.parent
DEPLOY_DIR = BACKEND_DIR / "deploy"
sys.path.insert(0, str(DEPLOY_DIR))

import easyhub_recovery as recovery

SOURCE_DB = "easyhub_restore_src"
TARGET_DB = "easyhub_restore_dst"
API_PORT = 8035
EVENT_ID = "evt_recovery_drill_20261220_1"
EXECUTION_ID = "run_recovery_drill_20261220_1"
APP_KEY = "eh_demo_app_key_1"
DRILL_ROOT = SCRIPT_DIR / "recovery-drill"
REPORT_PATH = SCRIPT_DIR / "recovery_drill_report.json"

DOCUMENTATION_AUDIT = [
    {
        "file": "backend/deploy/backup-mysql.ps1",
        "lines": "28-37",
        "gap": "Only searches C:\\Program Files\\MySQL for mysqldump.exe; no Docker/WSL or configurable cross-platform client resolution.",
    },
    {
        "file": "backend/deploy/backup-mysql.ps1",
        "lines": "39-59",
        "gap": "Writes a database-only SQL dump directly into the retention directory; no attachment snapshot, manifest, SHA-256, Alembic/git provenance, atomic staging, or post-write verification.",
    },
    {
        "file": "backend/deploy/README.md",
        "lines": "140-162",
        "gap": "Scheduled backup covers MySQL only; the restore command manually targets an existing database, has no attachment restore, integrity check, new-target guard, or reconciliation.",
    },
    {
        "file": "backend/deploy/README.md",
        "lines": "164-175",
        "gap": "Pre-upgrade backup again covers MySQL only and does not create a same-version attachment manifest.",
    },
    {
        "file": "PRODUCTION_DEPLOYMENT.md",
        "lines": "545-560",
        "gap": "Database dump and attachment archive are separate commands without a shared timestamp/manifest, digest verification, restore runbook, or automated drill.",
    },
    {
        "file": "PRODUCTION_DEPLOYMENT.md",
        "lines": "600-613",
        "gap": "Checklist requires same-version recovery, summary, ledger, replay, statistics, and revocation checks, but the runbook did not provide a tool to execute or prove them.",
    },
    {
        "file": "PRODUCTION_DEPLOYMENT.md",
        "lines": "617-641",
        "gap": "Upgrade/rollback steps neither pair attachments with the database backup nor guard against restoring a revoked grant or writing into a non-empty target.",
    },
]


class DrillError(RuntimeError):
    pass


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def command_display(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv)


def port_is_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def safe_remove(path: Path, root: Path) -> None:
    resolved_root = root.resolve(strict=False)
    resolved = path.resolve(strict=False)
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise DrillError(f"Refusing to remove path outside drill root: {resolved}")
    if resolved.is_dir() and not resolved.is_symlink():
        shutil.rmtree(resolved)
    elif resolved.exists() or resolved.is_symlink():
        resolved.unlink()


def drop_database(credentials: recovery.DatabaseCredentials, database: str) -> None:
    recovery.validate_identifier(database, "database")
    connection = recovery.connect_mysql(credentials)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"DROP DATABASE IF EXISTS {recovery.quote_identifier(database)}"
            )
    finally:
        connection.close()


def create_source_database(
    credentials: recovery.DatabaseCredentials, database: str
) -> None:
    connection = recovery.connect_mysql(credentials)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE {recovery.quote_identifier(database)} "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        connection.close()


def database_exists(
    credentials: recovery.DatabaseCredentials, database: str
) -> bool:
    connection = recovery.connect_mysql(credentials)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
                (database,),
            )
            return cursor.fetchone() is not None
    finally:
        connection.close()


def db_state(
    credentials: recovery.DatabaseCredentials, database: str
) -> dict[str, Any]:
    connection = recovery.connect_mysql(credentials, database=database)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*), COALESCE(SUM(delta), 0) FROM score_entries"
            )
            score_count, score_total = cursor.fetchone()
            cursor.execute(
                "SELECT reason, COUNT(*), COALESCE(SUM(delta), 0) "
                "FROM score_entries GROUP BY reason ORDER BY reason"
            )
            by_reason = {
                str(reason): {"entries": int(count), "points": int(total)}
                for reason, count, total in cursor.fetchall()
            }
            cursor.execute(
                "SELECT COUNT(*), COALESCE(SUM(delta), 0) FROM score_entries "
                "WHERE cause_id=%s AND reversal_of IS NULL",
                ("first_use:t_json:p_new",),
            )
            drill_score_count, drill_score_points = cursor.fetchone()
            cursor.execute(
                "SELECT COUNT(*), COALESCE(SUM(delta), 0) FROM score_entries "
                "WHERE cause_id=%s AND reversal_of IS NULL",
                ("first_listed:t_sheet",),
            )
            sheet_list_score_count, sheet_list_points = cursor.fetchone()
            cursor.execute(
                "SELECT COUNT(*) FROM usage_facts"
            )
            fact_count = cursor.fetchone()[0]
            cursor.execute(
                "SELECT type, status, COUNT(*) FROM usage_facts "
                "GROUP BY type, status ORDER BY type, status"
            )
            fact_groups = {
                f"{fact_type}|{status}": int(count)
                for fact_type, status, count in cursor.fetchall()
            }
            cursor.execute(
                "SELECT id, type, tool_id, version_id, person_id, app_id, status, "
                "channel, event_id, execution_id FROM usage_facts WHERE event_id=%s",
                (EVENT_ID,),
            )
            event_rows = [
                {
                    "id": row[0],
                    "type": row[1],
                    "tool_id": row[2],
                    "version_id": row[3],
                    "person_id": row[4],
                    "app_id": row[5],
                    "status": row[6],
                    "channel": row[7],
                    "event_id": row[8],
                    "execution_id": row[9],
                }
                for row in cursor.fetchall()
            ]
            cursor.execute(
                "SELECT id, status, revision FROM applications "
                "WHERE id='app_1'"
            )
            app_row = cursor.fetchone()
            cursor.execute(
                "SELECT id, status, revision, revoked_at FROM application_grants "
                "WHERE id='ag_1'"
            )
            grant_row = cursor.fetchone()
            cursor.execute(
                "SELECT object_ref, sha256, size_bytes FROM artifacts ORDER BY id"
            )
            artifacts = {
                str(row[0]): {"sha256": str(row[1]), "size_bytes": int(row[2])}
                for row in cursor.fetchall()
            }
            cursor.execute(
                "SELECT COUNT(*) FROM downloads WHERE status='COMPLETED'"
            )
            completed_downloads = int(cursor.fetchone()[0])
        snapshot, _ = recovery.database_snapshot(connection, database)
    finally:
        connection.close()
    return {
        "score_entry_count": int(score_count),
        "score_ledger_total": int(score_total),
        "score_by_reason": by_reason,
        "drill_first_use_entries": int(drill_score_count),
        "drill_first_use_points": int(drill_score_points),
        "sheet_first_listed_entries": int(sheet_list_score_count),
        "sheet_first_listed_points": int(sheet_list_points),
        "usage_fact_count": int(fact_count),
        "usage_fact_groups": fact_groups,
        "drill_event_rows": event_rows,
        "application": (
            {
                "id": app_row[0],
                "status": app_row[1],
                "revision": int(app_row[2]),
            }
            if app_row
            else None
        ),
        "grant": (
            {
                "id": grant_row[0],
                "status": grant_row[1],
                "revision": int(grant_row[2]),
                "revoked_at": (
                    grant_row[3].isoformat() if grant_row[3] is not None else None
                ),
            }
            if grant_row
            else None
        ),
        "artifacts": artifacts,
        "completed_downloads": completed_downloads,
        "table_row_counts": snapshot["table_row_counts"],
        "table_checksums": snapshot["table_checksums"],
        "alembic_revisions": snapshot["alembic_revisions"],
    }


def _naive_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(UTC).replace(tzinfo=None)


def direct_statistics(
    credentials: recovery.DatabaseCredentials,
    database: str,
    start_iso: str,
    end_iso: str,
) -> dict[str, int]:
    start = _naive_utc(start_iso)
    end = _naive_utc(end_iso)
    connection = recovery.connect_mysql(credentials, database=database)
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*), COUNT(DISTINCT person_id) FROM usage_facts "
                "WHERE org_id='org_1' AND type='USE_SUCCEEDED' "
                "AND status='accepted' AND occurred_at>=%s AND occurred_at<%s",
                (start, end),
            )
            effective_runs, active_users = cursor.fetchone()
            cursor.execute(
                "SELECT COUNT(*) FROM usage_facts WHERE org_id='org_1' "
                "AND type='DOWNLOAD_COMPLETED' AND occurred_at>=%s AND occurred_at<%s",
                (start, end),
            )
            downloads = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(DISTINCT person_id) FROM usage_facts WHERE org_id='org_1' "
                "AND type='DOWNLOAD_COMPLETED' AND occurred_at>=%s AND occurred_at<%s",
                (start, end),
            )
            downloaders = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COALESCE(SUM(delta), 0) FROM score_entries WHERE org_id='org_1' "
                "AND occurred_at>=%s AND occurred_at<%s",
                (start, end),
            )
            contribution = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM tools WHERE org_id='org_1' "
                "AND first_listed_at IS NOT NULL "
                "AND first_listed_at>=%s AND first_listed_at<%s",
                (start, end),
            )
            first_releases = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM usage_facts WHERE org_id='org_1' "
                "AND type='AUTOMATION_RUN' AND status='accepted' "
                "AND occurred_at>=%s AND occurred_at<%s",
                (start, end),
            )
            automation_runs = cursor.fetchone()[0]
        return {
            "effective_runs": int(effective_runs),
            "active_users": int(active_users),
            "downloads": int(downloads),
            "downloaders": int(downloaders),
            "contribution": int(contribution),
            "first_releases": int(first_releases),
            "automation_runs": int(automation_runs),
        }
    finally:
        connection.close()


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return round(ordered[index], 3)


class Drill:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.env_file = Path(args.env_file).expanduser().resolve(strict=False)
        self.report_path = Path(args.report).expanduser().resolve(strict=False)
        self.commands: list[dict[str, Any]] = []
        self.operations: list[dict[str, Any]] = []
        self.checks: list[dict[str, Any]] = []
        self.timings: dict[str, float] = {}
        self.processes: list[dict[str, Any]] = []
        self.started = time.perf_counter()
        self.started_at = utc_now()
        self.guard_validated = False
        self.credentials: recovery.DatabaseCredentials | None = None
        self.current_database = SOURCE_DB
        self.values: dict[str, str] = {}
        self.source_storage = DRILL_ROOT / "source-storage"
        self.backup_b1 = DRILL_ROOT / "backup-pre-revocation"
        self.storage_b1 = DRILL_ROOT / "restored-storage-pre-revocation"
        self.backup_b2 = DRILL_ROOT / "backup-post-revocation"
        self.storage_b2 = DRILL_ROOT / "restored-storage-post-revocation"
        self.overwrite_probe_storage = DRILL_ROOT / "overwrite-probe-storage"
        self.negative_probe_root = DRILL_ROOT / "negative-probes"
        self.interrupt_backup_probe = DRILL_ROOT / "interrupt-backup-probe"
        self.interrupt_restore_probe = (
            DRILL_ROOT / "interrupt-restore-probe-storage"
        )
        self.log_dir = DRILL_ROOT / "logs"
        self.report: dict[str, Any] = {}

    def validate_guard(self) -> None:
        self.values = recovery.parse_env_file(self.env_file)
        credentials = recovery.parse_database_credentials(self.values)
        if credentials.database != SOURCE_DB:
            raise DrillError(
                f"Drill must target {SOURCE_DB}, got {credentials.database}."
            )
        if credentials.host not in {"127.0.0.1", "localhost"} or credentials.port != 13306:
            raise DrillError(
                "Drill guard requires isolated MySQL at 127.0.0.1:13306."
            )
        if self.args.api_port != API_PORT:
            raise DrillError(f"Drill guard requires API port {API_PORT}.")
        if self.args.docker_mysql_port != 3306:
            raise DrillError("Docker client MySQL endpoint must use container port 3306.")
        self.credentials = credentials
        self.guard_validated = True

    def add_operation(
        self,
        step: str,
        method: str,
        path: str,
        *,
        status: int | None = None,
        elapsed_seconds: float | None = None,
        note: str | None = None,
    ) -> None:
        self.operations.append(
            {
                "step": step,
                "method": method,
                "path": path,
                "status_code": status,
                "elapsed_seconds": round(elapsed_seconds, 3)
                if elapsed_seconds is not None
                else None,
                "note": note,
            }
        )

    def request(
        self,
        step: str,
        session: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> requests.Response:
        kwargs.setdefault("timeout", 30)
        started = time.perf_counter()
        response = session.request(method, url, **kwargs)
        note = response.text[:1000] if response.status_code >= 400 else None
        self.add_operation(
            step,
            method,
            url.split(f":{self.args.api_port}", 1)[-1],
            status=response.status_code,
            elapsed_seconds=time.perf_counter() - started,
            note=note,
        )
        return response

    def run_command(
        self,
        step: str,
        argv: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: int = 3600,
        summary: str | None = None,
        expect_json: bool = False,
        expect_failure: bool = False,
        expected_error: str | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Any]:
        started = time.perf_counter()
        result = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        elapsed = time.perf_counter() - started
        entry = {
            "step": step,
            "command": summary or command_display(argv),
            "cwd": str(cwd) if cwd else None,
            "exit_code": result.returncode,
            "elapsed_seconds": round(elapsed, 3),
        }
        self.commands.append(entry)
        if expect_failure:
            combined = (result.stdout + "\n" + result.stderr).strip()
            if result.returncode == 0:
                raise DrillError(f"{step} unexpectedly succeeded.")
            if expected_error and expected_error not in combined:
                raise DrillError(
                    f"{step} failed without expected message {expected_error!r}: {combined}"
                )
        elif result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise DrillError(
                f"{step} failed with exit code {result.returncode}: {detail}"
            )
        parsed = None
        if expect_json:
            try:
                parsed = json.loads(result.stdout)
            except json.JSONDecodeError as exc:
                raise DrillError(
                    f"{step} did not return valid JSON: {exc}; output={result.stdout!r}"
                ) from exc
        return result, parsed

    def check(
        self,
        check_id: str,
        description: str,
        passed: bool,
        observed: Any,
        expected: Any,
        *,
        details: Any = None,
    ) -> None:
        item = {
            "id": check_id,
            "description": description,
            "status": "passed" if passed else "failed",
            "observed": observed,
            "expected": expected,
        }
        if details is not None:
            item["details"] = details
        self.checks.append(item)
        if not passed:
            raise DrillError(
                f"Check {check_id} failed: observed={observed!r}, expected={expected!r}"
            )

    def api_environment(
        self,
        credentials: recovery.DatabaseCredentials,
        storage_dir: Path,
    ) -> dict[str, str]:
        environment = os.environ.copy()
        environment.update(
            {
                "EASYHUB_DB_URL": recovery.mysql_url(credentials),
                "EASYHUB_STORAGE_DIR": str(storage_dir),
                "EASYHUB_REDIS_URL": "",
                "EASYHUB_ENV": "development",
                "EASYHUB_DEV_MODE": "true",
                "EASYHUB_DEMO_LOGIN_CODE": "",
                "EASYHUB_COOKIE_SECURE": "false",
                "EASYHUB_SEED_ON_START": "false",
                "EASYHUB_AUTO_CREATE": "false",
                "EASYHUB_RATE_LIMIT_ENABLED": "false",
                "EASYHUB_LOG_REQUESTS": "false",
                "EASYHUB_CACHE_NAMESPACE": f"recovery-drill-{uuid.uuid4().hex[:8]}",
                "PYTHONUTF8": "1",
            }
        )
        return environment

    def start_api(
        self,
        label: str,
        credentials: recovery.DatabaseCredentials,
        storage_dir: Path,
    ) -> tuple[subprocess.Popen[str], Any]:
        if port_is_open(self.args.api_port):
            raise DrillError(f"Port {self.args.api_port} is already in use.")
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.log_dir / f"api-{label}.log"
        handle = log_path.open("w", encoding="utf-8")
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        started = time.perf_counter()
        argv = [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(self.args.api_port),
            "--log-level",
            "warning",
        ]
        process = subprocess.Popen(
            argv,
            cwd=BACKEND_DIR,
            env=self.api_environment(credentials, storage_dir),
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
            creationflags=creation_flags,
        )
        record = {
            "label": label,
            "process": process,
            "handle": handle,
            "log": str(log_path),
            "argv": argv,
        }
        self.processes.append(record)
        self.add_operation(
            f"start-api-{label}",
            "PROCESS",
            f"127.0.0.1:{self.args.api_port}",
            note=f"pid={process.pid}",
        )
        base_url = f"http://127.0.0.1:{self.args.api_port}"
        deadline = time.monotonic() + 45
        last_error = ""
        while time.monotonic() < deadline:
            if process.poll() is not None:
                handle.flush()
                log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                raise DrillError(
                    f"API {label} exited early with code {process.returncode}: {log_tail}"
                )
            try:
                response = requests.get(
                    f"{base_url}/api/v1/ready", timeout=1.5
                )
                if response.status_code == 200:
                    ready = response.json()
                    self.add_operation(
                        f"ready-{label}",
                        "GET",
                        "/api/v1/ready",
                        status=response.status_code,
                        elapsed_seconds=time.perf_counter() - started,
                    )
                    self.check(
                        f"api_ready_{label}",
                        f"Recovered backend {label} reports database ready with process-local cache.",
                        ready.get("database") == "ok" and ready.get("cache") == "memory",
                        ready,
                        {"database": "ok", "cache": "memory"},
                    )
                    return process, handle
                last_error = response.text
            except requests.RequestException as exc:
                last_error = str(exc)
            time.sleep(0.35)
        raise DrillError(f"API {label} did not become ready: {last_error}")

    def stop_api(self, process: subprocess.Popen[str], label: str) -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        for record in self.processes:
            if record["process"] is process and not record["handle"].closed:
                record["handle"].close()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and port_is_open(self.args.api_port):
            time.sleep(0.2)
        self.add_operation(
            f"stop-api-{label}",
            "PROCESS",
            f"127.0.0.1:{self.args.api_port}",
            note=f"exit_code={process.poll()}",
        )
        self.check(
            f"api_stopped_{label}",
            f"Backend {label} stopped and port {self.args.api_port} is closed.",
            process.poll() is not None and not port_is_open(self.args.api_port),
            {"exit_code": process.poll(), "port_open": port_is_open(self.args.api_port)},
            {"stopped": True, "port_open": False},
        )

    def login(
        self, session: requests.Session, base_url: str, person_id: str, step: str
    ) -> None:
        response = self.request(
            step,
            session,
            "POST",
            f"{base_url}/api/v1/auth/dev-login",
            json={"person_id": person_id},
        )
        self.check(
            f"{step}_status",
            f"Dev-session login succeeded for {person_id}.",
            response.status_code == 200,
            response.status_code,
            200,
        )

    def statistics_probe(
        self,
        session: requests.Session,
        base_url: str,
        label: str,
        from_date: str,
        to_date: str,
    ) -> dict[str, Any]:
        headers = {"X-Assignment-Id": "a_shen_admin"}
        specs = [
            ("effective_runs", "provider"),
            ("active_users", "provider"),
            ("contribution", "provider"),
            ("downloads", "provider"),
            ("downloaders", "provider"),
            ("first_releases", "provider"),
            ("automation_runs", "provider"),
        ]
        responses: dict[str, Any] = {}
        compact: dict[str, Any] = {}
        for metric, direction in specs:
            response = self.request(
                f"statistics-{label}-{metric}",
                session,
                "GET",
                f"{base_url}/api/v1/statistics",
                params={
                    "metric": metric,
                    "direction": direction,
                    "period_mode": "custom",
                    "from": from_date,
                    "to": to_date,
                },
                headers=headers,
            )
            self.check(
                f"statistics_{label}_{metric}_status",
                f"Statistics query {metric} succeeded on {label}.",
                response.status_code == 200,
                response.status_code,
                200,
            )
            payload = response.json()
            responses[metric] = payload
            compact[metric] = {
                key: payload.get(key)
                for key in (
                    "metric",
                    "trend_metric",
                    "trend_meta",
                    "label",
                    "from",
                    "to",
                    "time_zone",
                    "scope",
                    "direction",
                    "rule_version",
                    "population",
                    "period_mode",
                    "breakdown_status",
                    "data_status",
                    "numerator",
                    "denominator",
                    "value",
                    "sample_size",
                    "rows",
                )
            }
        first = responses["effective_runs"]
        direct = direct_statistics(
            self.credentials, self.current_database, first["from"], first["to"]
        )
        comparisons = {
            "effective_runs": (
                responses["effective_runs"]["value"],
                direct["effective_runs"],
            ),
            "active_users": (
                responses["active_users"]["value"],
                direct["active_users"],
            ),
            "downloads": (responses["downloads"]["value"], direct["downloads"]),
            "downloaders": (
                responses["downloaders"]["value"],
                direct["downloaders"],
            ),
            "contribution": (
                responses["contribution"]["value"],
                direct["contribution"],
            ),
            "first_releases": (
                responses["first_releases"]["value"],
                direct["first_releases"],
            ),
            "automation_runs": (
                responses["automation_runs"]["value"],
                direct["automation_runs"],
            ),
        }
        direct_match = all(left == right for left, right in comparisons.values())
        self.check(
            f"statistics_reconcile_{label}",
            f"Statistics API values reconcile with direct database queries on {label}.",
            direct_match,
            direct,
            {key: value[0] for key, value in comparisons.items()},
            details={
                key: {"api": value[0], "database": value[1]}
                for key, value in comparisons.items()
            },
        )
        return {
            "from": first["from"],
            "to": first["to"],
            "compact": compact,
            "direct": direct,
            "comparisons": {
                key: {"api": value[0], "database": value[1]}
                for key, value in comparisons.items()
            },
        }

    def run_backup(
        self, step: str, backup_dir: Path
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        wrapper = DEPLOY_DIR / "backup-easyhub.ps1"
        argv = [
            self.args.powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(wrapper),
            "-EnvFile",
            str(self.env_file),
            "-BackupDir",
            str(backup_dir),
            "-DockerContainer",
            self.args.docker_container,
            "-DockerMysqlPort",
            str(self.args.docker_mysql_port),
        ]
        if self.args.docker_via_wsl:
            argv.append("-DockerViaWsl")
        _, result = self.run_command(
            step, argv, cwd=REPO_ROOT, timeout=self.args.timeout_seconds, expect_json=True
        )
        manifest = json.loads(
            (backup_dir / "manifest.json").read_text(encoding="utf-8")
        )
        return result, manifest

    def run_restore(
        self,
        step: str,
        backup_dir: Path,
        target_storage: Path,
    ) -> dict[str, Any]:
        argv = self.restore_argv(backup_dir, target_storage)
        _, result = self.run_command(
            step, argv, cwd=REPO_ROOT, timeout=self.args.timeout_seconds, expect_json=True
        )
        return result

    def restore_argv(self, backup_dir: Path, target_storage: Path) -> list[str]:
        wrapper = DEPLOY_DIR / "restore-easyhub.ps1"
        argv = [
            self.args.powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(wrapper),
            "-BackupDir",
            str(backup_dir),
            "-EnvFile",
            str(self.env_file),
            "-TargetDatabase",
            TARGET_DB,
            "-TargetStorageDir",
            str(target_storage),
            "-DockerContainer",
            self.args.docker_container,
            "-DockerMysqlPort",
            str(self.args.docker_mysql_port),
        ]
        if self.args.docker_via_wsl:
            argv.append("-DockerViaWsl")
        return argv

    def assert_restore_refused(
        self,
        step: str,
        backup_dir: Path,
        target_storage: Path,
        expected_error: str,
    ) -> tuple[int, str]:
        result, _ = self.run_command(
            step,
            self.restore_argv(backup_dir, target_storage),
            cwd=REPO_ROOT,
            timeout=self.args.timeout_seconds,
            expect_failure=True,
            expected_error=expected_error,
        )
        combined = (result.stdout + "\n" + result.stderr).strip()
        return result.returncode, combined

    def run_negative_restore_probes(self) -> None:
        assert self.credentials is not None
        probe_backup = self.negative_probe_root
        probe_targets: list[Path] = []
        try:
            shutil.copytree(self.backup_b1, probe_backup)
            manifest_path = probe_backup / "manifest.json"
            original_manifest = manifest_path.read_bytes()
            probe_file = next(
                path
                for path in sorted((probe_backup / "storage" / "artifacts").glob("*.bin"))
                if path.stat().st_size > 0
            )
            source_file = self.backup_b1 / probe_file.relative_to(probe_backup)
            original_bytes = probe_file.read_bytes()
            original_stat = probe_file.stat()

            def verify_refusal(check_id: str, expected_error: str) -> bool:
                target_storage = DRILL_ROOT / f"{check_id}-target-storage"
                probe_targets.append(target_storage)
                exit_code, output = self.assert_restore_refused(
                    check_id,
                    probe_backup,
                    target_storage,
                    expected_error,
                )
                database_created = database_exists(self.credentials, TARGET_DB)
                storage_created = target_storage.exists()
                self.check(
                    check_id,
                    f"Restore refuses tampered backup: {check_id.removeprefix('restore-')}.",
                    exit_code != 0 and not database_created and not storage_created,
                    {
                        "exit_code": exit_code,
                        "target_database_created": database_created,
                        "target_storage_created": storage_created,
                        "error_excerpt": output[-500:],
                    },
                    {
                        "exit_code_nonzero": True,
                        "target_database_created": False,
                        "target_storage_created": False,
                    },
                )
                return exit_code != 0 and not database_created and not storage_created

            corrupted = bytearray(original_bytes)
            corrupted[0] ^= 0xFF
            probe_file.write_bytes(corrupted)
            os.chmod(probe_file, stat.S_IMODE(original_stat.st_mode))
            os.utime(
                probe_file,
                ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
            )
            verify_refusal(
                "restore_refuses_corrupted_attachment",
                "Backup storage files do not match manifest entries",
            )
            shutil.copy2(source_file, probe_file)

            probe_file.unlink()
            verify_refusal(
                "restore_refuses_missing_attachment",
                "Backup storage files do not match manifest entries",
            )
            shutil.copy2(source_file, probe_file)

            manifest = json.loads(original_manifest.decode("utf-8"))
            manifest["source"]["artifact_objects"][0]["size_bytes"] += 1
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            verify_refusal(
                "restore_refuses_artifact_reference_mismatch",
                "Manifest database artifact references do not match attachments",
            )
            manifest_path.write_bytes(original_manifest)

            changed_stat = probe_file.stat()
            os.utime(
                probe_file,
                ns=(
                    changed_stat.st_atime_ns,
                    changed_stat.st_mtime_ns + 1_000_000_000,
                ),
            )
            verify_refusal(
                "restore_refuses_modified_attachment_metadata",
                "Backup storage files do not match manifest entries",
            )
        finally:
            if probe_backup.exists() or probe_backup.is_symlink():
                safe_remove(probe_backup, DRILL_ROOT)
            for target_storage in probe_targets:
                if target_storage.exists() or target_storage.is_symlink():
                    safe_remove(target_storage, DRILL_ROOT)
            if database_exists(self.credentials, TARGET_DB):
                drop_database(self.credentials, TARGET_DB)

    def run_interrupt_cleanup_probes(self) -> None:
        assert self.credentials is not None
        original_resolver = recovery.resolve_mysql_transport
        backup_probe_dir = self.interrupt_backup_probe
        restore_probe_storage = self.interrupt_restore_probe
        backup_pattern = f".{backup_probe_dir.name}.tmp-*"
        restore_pattern = f".{restore_probe_storage.name}.restore-*"

        class AbortDumpTransport:
            def dump(self, *, output_file, timeout_seconds):
                raise KeyboardInterrupt("injected backup interruption")

        class AbortRestoreTransport:
            def restore(self, *, input_file, timeout_seconds):
                raise KeyboardInterrupt("injected restore interruption")

        try:
            recovery.resolve_mysql_transport = (
                lambda args, credentials: AbortDumpTransport()
            )
            backup_args = argparse.Namespace(
                env_file=str(self.env_file),
                backup_dir=str(backup_probe_dir),
                mysql_bin=None,
                docker_container=self.args.docker_container,
                docker_via_wsl=self.args.docker_via_wsl,
                docker_mysql_host=None,
                docker_mysql_port=self.args.docker_mysql_port,
                timeout_seconds=self.args.timeout_seconds,
            )
            backup_interrupted = False
            try:
                recovery.backup(backup_args)
            except KeyboardInterrupt:
                backup_interrupted = True
            backup_staging = sorted(DRILL_ROOT.glob(backup_pattern))
            self.check(
                "backup_interrupt_cleanup",
                "KeyboardInterrupt during backup removes staging output without altering the source database.",
                backup_interrupted
                and not backup_probe_dir.exists()
                and not backup_staging
                and database_exists(self.credentials, SOURCE_DB),
                {
                    "interrupt_propagated": backup_interrupted,
                    "probe_backup_created": backup_probe_dir.exists(),
                    "staging_directories": [str(path) for path in backup_staging],
                    "source_database_exists": database_exists(
                        self.credentials, SOURCE_DB
                    ),
                },
                {
                    "interrupt_propagated": True,
                    "probe_backup_created": False,
                    "staging_directories": [],
                    "source_database_exists": True,
                },
            )

            restore_probe_storage.mkdir(parents=True, exist_ok=True)
            recovery.resolve_mysql_transport = (
                lambda args, credentials: AbortRestoreTransport()
            )
            restore_args = argparse.Namespace(
                backup_dir=str(self.backup_b1),
                env_file=str(self.env_file),
                target_database=TARGET_DB,
                target_storage_dir=str(restore_probe_storage),
                mysql_bin=None,
                docker_container=self.args.docker_container,
                docker_via_wsl=self.args.docker_via_wsl,
                docker_mysql_host=None,
                docker_mysql_port=self.args.docker_mysql_port,
                timeout_seconds=self.args.timeout_seconds,
            )
            restore_interrupted = False
            try:
                recovery.restore(restore_args)
            except KeyboardInterrupt:
                restore_interrupted = True
            restore_staging = sorted(DRILL_ROOT.glob(restore_pattern))
            target_database_exists = database_exists(self.credentials, TARGET_DB)
            preexisting_directory_preserved = (
                restore_probe_storage.is_dir()
                and not restore_probe_storage.is_symlink()
                and not any(restore_probe_storage.iterdir())
            )
            self.check(
                "restore_interrupt_cleanup",
                "KeyboardInterrupt during restore drops the new database, removes staging files, and preserves an empty target directory.",
                restore_interrupted
                and not target_database_exists
                and preexisting_directory_preserved
                and not restore_staging,
                {
                    "interrupt_propagated": restore_interrupted,
                    "target_database_exists": target_database_exists,
                    "preexisting_empty_directory_preserved": preexisting_directory_preserved,
                    "staging_directories": [str(path) for path in restore_staging],
                },
                {
                    "interrupt_propagated": True,
                    "target_database_exists": False,
                    "preexisting_empty_directory_preserved": True,
                    "staging_directories": [],
                },
            )
        finally:
            recovery.resolve_mysql_transport = original_resolver
            for path in [backup_probe_dir, restore_probe_storage]:
                if path.exists() or path.is_symlink():
                    safe_remove(path, DRILL_ROOT)
            for pattern in (backup_pattern, restore_pattern):
                for path in DRILL_ROOT.glob(pattern):
                    safe_remove(path, DRILL_ROOT)
            if database_exists(self.credentials, TARGET_DB):
                drop_database(self.credentials, TARGET_DB)

    def artifacts_match_state(
        self,
        state: dict[str, Any],
        storage_dir: Path,
        manifest: dict[str, Any],
    ) -> tuple[bool, dict[str, Any]]:
        storage_scan = recovery.scan_storage_tree(storage_dir)
        file_hashes = {
            item["path"]: {
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
            }
            for item in storage_scan["files"]
        }
        db_hashes = state["artifacts"]
        manifest_hashes = {
            item["path"]: {
                "sha256": item["sha256"],
                "size_bytes": item["size_bytes"],
            }
            for item in manifest["attachments"]["files"]
        }
        matches = file_hashes == db_hashes == manifest_hashes
        return matches, {
            "file_count": len(file_hashes),
            "total_bytes": sum(item["size_bytes"] for item in file_hashes.values()),
            "aggregate_sha256": recovery.attachment_aggregate(storage_scan["files"]),
            "db_matches_files": db_hashes == file_hashes,
            "manifest_matches_files": manifest_hashes == file_hashes,
        }

    def clean_previous_runs(self) -> None:
        for path in (
            self.source_storage,
            self.backup_b1,
            self.storage_b1,
            self.backup_b2,
            self.storage_b2,
            self.overwrite_probe_storage,
            self.negative_probe_root,
            self.interrupt_backup_probe,
            self.interrupt_restore_probe,
            self.log_dir,
        ):
            if path.exists() or path.is_symlink():
                safe_remove(path, DRILL_ROOT)
        for pattern in (
            f".{self.interrupt_backup_probe.name}.tmp-*",
            f".{self.interrupt_restore_probe.name}.restore-*",
            "restore_refuses_*-target-storage",
        ):
            for path in DRILL_ROOT.glob(pattern):
                safe_remove(path, DRILL_ROOT)

    def prepare(self) -> None:
        if port_is_open(self.args.api_port):
            raise DrillError(f"Port {self.args.api_port} is already open.")
        DRILL_ROOT.mkdir(parents=True, exist_ok=True)
        self.clean_previous_runs()
        assert self.credentials is not None
        drop_database(self.credentials, SOURCE_DB)
        drop_database(self.credentials, TARGET_DB)
        create_source_database(self.credentials, SOURCE_DB)
        environment = os.environ.copy()
        environment.update(
            {
                "EASYHUB_DB_URL": recovery.mysql_url(self.credentials),
                "EASYHUB_STORAGE_DIR": str(self.source_storage),
                "EASYHUB_SEED_ON_START": "false",
                "EASYHUB_AUTO_CREATE": "false",
                "PYTHONUTF8": "1",
            }
        )
        self.run_command(
            "alembic-upgrade-source",
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND_DIR,
            env=environment,
            timeout=300,
        )
        seed_code = (
            "from app.config import Settings;"
            "from app.database import make_engine, make_session_factory;"
            "from app.seed import seed_all;"
            "settings=Settings.from_env();"
            "engine=make_engine(settings);"
            "session=make_session_factory(engine)();"
            "seeded=seed_all(session, settings);"
            "session.close();engine.dispose();"
            "print('seed_all', seeded)"
        )
        seed_result, _ = self.run_command(
            "seed-all-source",
            [sys.executable, "-c", seed_code],
            cwd=BACKEND_DIR,
            env=environment,
            timeout=300,
            summary="python -c 'seed_all(db, settings)' (storage source-storage)",
        )
        self.check(
            "seed_all_source",
            "Source database was populated by the project seed_all tool.",
            "seed_all True" in seed_result.stdout,
            seed_result.stdout.strip(),
            "seed_all True",
        )

    def run(self) -> None:
        assert self.credentials is not None
        self.current_database = SOURCE_DB
        phase_started = time.perf_counter()
        self.prepare()
        self.timings["prepare_source"] = round(time.perf_counter() - phase_started, 3)

        base_url = f"http://127.0.0.1:{self.args.api_port}"
        source_proc, _ = self.start_api("source", self.credentials, self.source_storage)
        self.current_database = SOURCE_DB
        occurred_at = utc_now() - timedelta(minutes=10)
        event_payload = {
            "event_id": EVENT_ID,
            "execution_id": EXECUTION_ID,
            "tool_id": "t_json",
            "version_id": "v_json",
            "type": "USE_SUCCEEDED",
            "occurred_at": occurred_at.isoformat(timespec="seconds").replace(
                "+00:00", "Z"
            ),
        }
        app_headers = {
            "X-App-Key": APP_KEY,
            "X-Delegated-Person": "p_new",
        }
        accepted_response = self.request(
            "usage-event-first-delivery",
            requests.Session(),
            "POST",
            f"{base_url}/api/v1/usage-events",
            headers=app_headers,
            json=event_payload,
        )
        accepted = accepted_response.json()
        self.check(
            "usage_event_first_accepted",
            "First delivery of the drill usage event was accepted.",
            accepted_response.status_code == 201
            and accepted.get("duplicate") is False
            and accepted.get("status") == "accepted",
            {"status_code": accepted_response.status_code, **accepted},
            {"status_code": 201, "duplicate": False, "status": "accepted"},
        )
        fact_id = accepted["fact_id"]

        download_response = self.request(
            "artifact-download-request",
            requests.Session(),
            "POST",
            f"{base_url}/api/v1/applications/app_1/tools/t_json/downloads",
            headers={
                "X-App-Key": APP_KEY,
                "Idempotency-Key": f"recovery-download-{uuid.uuid4().hex}",
            },
            json={"version_id": "v_json"},
        )
        self.check(
            "artifact_download_request",
            "Application requested a protected download reference for t_json/v_json.",
            download_response.status_code == 201,
            {"status_code": download_response.status_code, "body": download_response.json()},
            {"status_code": 201},
        )
        download_body = download_response.json()
        stored_artifact_path = self.source_storage / "artifacts" / "art_json.bin"
        stored_artifact_digest = hashlib.sha256(
            stored_artifact_path.read_bytes()
        ).hexdigest()
        content_response = self.request(
            "artifact-download-content",
            requests.Session(),
            "GET",
            f"{base_url}{download_body['content_path']}",
            headers={"X-App-Key": APP_KEY},
        )
        downloaded_digest = hashlib.sha256(content_response.content).hexdigest()
        self.check(
            "artifact_http_hash",
            "Live downloaded attachment content matches database, storage, and response digest.",
            content_response.status_code == 200
            and downloaded_digest
            == download_body["sha256"]
            == stored_artifact_digest,
            {
                "status_code": content_response.status_code,
                "content_sha256": downloaded_digest,
                "response_sha256": download_body["sha256"],
                "storage_sha256": stored_artifact_digest,
            },
            {"all_equal": True},
        )
        download_id = download_body["download_id"]
        completion_found = False
        for _ in range(30):
            connection = recovery.connect_mysql(
                self.credentials, database=SOURCE_DB
            )
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT COUNT(*) FROM usage_facts WHERE execution_id=%s "
                        "AND type='DOWNLOAD_COMPLETED' AND status='accepted'",
                        (download_id,),
                    )
                    completion_found = int(cursor.fetchone()[0]) == 1
            finally:
                connection.close()
            if completion_found:
                break
            time.sleep(0.1)
        self.check(
            "download_completion_fact",
            "Completed HTTP download produced exactly one accepted completion fact.",
            completion_found,
            completion_found,
            True,
        )

        source_state = db_state(self.credentials, SOURCE_DB)
        self.check(
            "ledger_seed_and_first_use",
            "Seed first-release +20 ledger and drill first-use +1 ledger are present.",
            source_state["sheet_first_listed_entries"] == 1
            and source_state["sheet_first_listed_points"] == 20
            and source_state["drill_first_use_entries"] == 1
            and source_state["drill_first_use_points"] == 1
            and len(source_state["drill_event_rows"]) == 1,
            {
                "sheet_first_listed": {
                    "entries": source_state["sheet_first_listed_entries"],
                    "points": source_state["sheet_first_listed_points"],
                },
                "drill_first_use": {
                    "entries": source_state["drill_first_use_entries"],
                    "points": source_state["drill_first_use_points"],
                },
                "event_rows": source_state["drill_event_rows"],
            },
            {
                "sheet_first_listed": {"entries": 1, "points": 20},
                "drill_first_use": {"entries": 1, "points": 1},
                "event_rows": 1,
            },
        )
        self.check(
            "accepted_event_persisted_once",
            "Accepted event has one durable usage fact before backup.",
            len(source_state["drill_event_rows"]) == 1
            and source_state["drill_event_rows"][0]["id"] == fact_id
            and source_state["drill_event_rows"][0]["status"] == "accepted",
            source_state["drill_event_rows"],
            {"count": 1, "fact_id": fact_id, "status": "accepted"},
        )
        source_artifacts_ok, source_artifact_details = self.artifacts_match_state(
            source_state,
            self.source_storage,
            {
                "attachments": {
                    "files": [
                        {
                            "path": path,
                            "sha256": value["sha256"],
                            "size_bytes": value["size_bytes"],
                        }
                        for path, value in source_state["artifacts"].items()
                    ]
                }
            },
        )
        self.check(
            "source_artifacts_database_match",
            "Source attachment files match artifact rows before backup.",
            source_artifacts_ok,
            source_artifact_details,
            {"db_matches_files": True},
        )
        statistics_session = requests.Session()
        self.login(statistics_session, base_url, "p_shen", "source-stats-login")
        today_local = (utc_now() + timedelta(hours=8)).date()
        from_date = (today_local - timedelta(days=90)).isoformat()
        to_date = (today_local + timedelta(days=1)).isoformat()
        self.timings["source_setup_and_probe"] = round(
            time.perf_counter() - phase_started, 3
        )
        source_statistics = self.statistics_probe(
            statistics_session, base_url, "source", from_date, to_date
        )
        source_state = db_state(self.credentials, SOURCE_DB)
        self.stop_api(source_proc, "source")

        phase_started = time.perf_counter()
        backup1_result, backup1_manifest = self.run_backup(
            "backup-pre-revocation", self.backup_b1
        )
        self.timings["backup_pre_revocation"] = round(
            time.perf_counter() - phase_started, 3
        )
        self.check(
            "backup_manifest_complete",
            "Pre-revocation manifest records time, git, Alembic, dump digest, table checksums, attachment metadata, database references, and consistency checks.",
            bool(backup1_manifest.get("created_at"))
            and bool(backup1_manifest["git"].get("head"))
            and backup1_manifest["source"]["alembic_current"] is not None
            and len(backup1_manifest["source"]["alembic_revisions"]) >= 1
            and len(backup1_manifest["attachments"]["files"]) == 6
            and bool(backup1_manifest["database_dump"]["sha256"])
            and len(backup1_manifest["source"]["table_checksums"]) >= 1
            and backup1_manifest["consistency"]["atomic_cross_resource_snapshot"]
            is False
            and backup1_manifest["consistency"]["database_before_after_match"] is True
            and backup1_manifest["consistency"]["storage_before_after_match"] is True,
            {
                "backup_id": backup1_manifest["backup_id"],
                "created_at": backup1_manifest["created_at"],
                "git_head": backup1_manifest["git"]["head"],
                "git_dirty": backup1_manifest["git"]["dirty"],
                "alembic_revisions": backup1_manifest["source"]["alembic_revisions"],
                "dump_sha256": backup1_manifest["database_dump"]["sha256"],
                "attachment_count": backup1_manifest["attachments"]["file_count"],
                "attachment_directory_count": backup1_manifest["attachments"][
                    "directory_count"
                ],
                "table_checksum_count": len(
                    backup1_manifest["source"]["table_checksums"]
                ),
                "atomic_cross_resource_snapshot": backup1_manifest["consistency"][
                    "atomic_cross_resource_snapshot"
                ],
            },
            {
                "has_timestamp": True,
                "has_git": True,
                "has_alembic": True,
                "attachment_count": 6,
                "has_dump_sha256": True,
                "has_table_checksums": True,
                "atomic_cross_resource_snapshot": False,
            },
        )
        self.run_negative_restore_probes()
        self.run_interrupt_cleanup_probes()

        phase_started = time.perf_counter()
        nonempty_storage_rc, nonempty_storage_output = self.assert_restore_refused(
            "restore-reject-nonempty-storage",
            self.backup_b1,
            self.source_storage,
            "must be empty; refusing to overwrite",
        )
        self.check(
            "restore_refuses_nonempty_storage",
            "Restore refuses an existing non-empty target storage directory.",
            nonempty_storage_rc != 0 and not database_exists(self.credentials, TARGET_DB),
            {
                "exit_code": nonempty_storage_rc,
                "target_database_created": database_exists(self.credentials, TARGET_DB),
                "error_excerpt": nonempty_storage_output[-500:],
            },
            {"exit_code_nonzero": True, "target_database_created": False},
        )
        restore1_result = self.run_restore(
            "restore-pre-revocation", self.backup_b1, self.storage_b1
        )
        self.timings["restore_pre_revocation"] = round(
            time.perf_counter() - phase_started, 3
        )
        self.current_database = TARGET_DB
        target1_state = db_state(self.credentials, TARGET_DB)
        restored_artifacts1_ok, restored_artifacts1_details = (
            self.artifacts_match_state(
                target1_state, self.storage_b1, backup1_manifest
            )
        )
        self.check(
            "restore_b1_verification",
            "Restore verified manifest, dump digest, attachment metadata, database artifact references, schema counts, table checksums, and Alembic revision.",
            restore1_result["status"] == "ok"
            and restore1_result["verification"]["manifest_verified"]
            and restore1_result["verification"]["dump_sha256_match"]
            and restore1_result["verification"]["attachment_hashes_match"]
            and restore1_result["verification"]["attachment_metadata_match"]
            and restore1_result["verification"]["database_attachments_match"]
            and restore1_result["verification"]["schema_objects_match"]
            and restore1_result["verification"]["table_row_counts_match"]
            and restore1_result["verification"]["table_checksums_match"]
            and restore1_result["verification"]["alembic_revision_match"],
            restore1_result,
            {"all_restore_verification_true": True},
        )
        self.check(
            "restored_attachments_b1_hash",
            "Every restored attachment hash matches manifest and artifact database rows.",
            restored_artifacts1_ok
            and restored_artifacts1_details["aggregate_sha256"]
            == backup1_manifest["attachments"]["aggregate_sha256"]
            == backup1_result["attachments_aggregate_sha256"],
            restored_artifacts1_details,
            {
                "aggregate_sha256": backup1_manifest["attachments"][
                    "aggregate_sha256"
                ],
                "file_count": 6,
            },
        )
        self.check(
            "restored_database_b1_matches_source",
            "Restored database ledger, facts, artifacts, row counts, and table checksums match source snapshot.",
            target1_state["score_ledger_total"] == source_state["score_ledger_total"]
            and target1_state["score_by_reason"] == source_state["score_by_reason"]
            and target1_state["usage_fact_count"] == source_state["usage_fact_count"]
            and target1_state["table_row_counts"] == source_state["table_row_counts"]
            and target1_state["table_checksums"] == source_state["table_checksums"]
            and target1_state["artifacts"] == source_state["artifacts"],
            {
                "score_ledger_total": target1_state["score_ledger_total"],
                "usage_fact_count": target1_state["usage_fact_count"],
                "table_count": len(target1_state["table_row_counts"]),
                "table_checksum_count": len(target1_state["table_checksums"]),
                "artifact_count": len(target1_state["artifacts"]),
            },
            {
                "score_ledger_total": source_state["score_ledger_total"],
                "usage_fact_count": source_state["usage_fact_count"],
                "table_count": len(source_state["table_row_counts"]),
                "table_checksum_count": len(source_state["table_checksums"]),
                "artifact_count": len(source_state["artifacts"]),
            },
        )
        existing_db_rc, existing_db_output = self.assert_restore_refused(
            "restore-reject-existing-database",
            self.backup_b1,
            self.overwrite_probe_storage,
            "Target database already exists; refusing overwrite",
        )
        target_after_refusal = db_state(self.credentials, TARGET_DB)
        self.check(
            "restore_refuses_existing_database",
            "Restore refuses an existing target database and leaves it untouched.",
            existing_db_rc != 0
            and not self.overwrite_probe_storage.exists()
            and target_after_refusal["table_row_counts"]
            == target1_state["table_row_counts"]
            and target_after_refusal["table_checksums"]
            == target1_state["table_checksums"]
            and target_after_refusal["score_ledger_total"]
            == target1_state["score_ledger_total"],
            {
                "exit_code": existing_db_rc,
                "probe_storage_created": self.overwrite_probe_storage.exists(),
                "table_row_counts_unchanged": target_after_refusal["table_row_counts"]
                == target1_state["table_row_counts"],
                "table_checksums_unchanged": target_after_refusal["table_checksums"]
                == target1_state["table_checksums"],
                "error_excerpt": existing_db_output[-500:],
            },
            {
                "exit_code_nonzero": True,
                "probe_storage_created": False,
                "table_row_counts_unchanged": True,
                "table_checksums_unchanged": True,
            },
        )

        target_proc, _ = self.start_api(
            "target-pre-revocation", self.credentials, self.storage_b1
        )
        self.current_database = TARGET_DB
        target_stats_session = requests.Session()
        self.login(
            target_stats_session,
            base_url,
            "p_shen",
            "target-b1-stats-login",
        )
        b1_statistics = self.statistics_probe(
            target_stats_session, base_url, "restored-b1", from_date, to_date
        )
        self.check(
            "statistics_source_b1_equal",
            "Restored pre-revocation statistics responses equal source responses.",
            b1_statistics["compact"] == source_statistics["compact"]
            and b1_statistics["direct"] == source_statistics["direct"],
            {
                "restored": b1_statistics["comparisons"],
                "source": source_statistics["comparisons"],
            },
            {"responses_equal": True, "direct_metrics_equal": True},
        )
        state_before_replay = db_state(self.credentials, TARGET_DB)
        replay_response = self.request(
            "usage-event-replay-restored",
            requests.Session(),
            "POST",
            f"{base_url}/api/v1/usage-events",
            headers=app_headers,
            json=event_payload,
        )
        replay_body = replay_response.json()
        state_after_replay = db_state(self.credentials, TARGET_DB)
        self.check(
            "replay_duplicate_response",
            "Replaying the accepted event on restored data returns duplicate with the same fact.",
            replay_response.status_code == 200
            and replay_body.get("duplicate") is True
            and replay_body.get("fact_id") == fact_id,
            {"status_code": replay_response.status_code, **replay_body},
            {"status_code": 200, "duplicate": True, "fact_id": fact_id},
        )
        self.check(
            "replay_no_new_fact_or_score",
            "Duplicate replay adds no usage fact and no score entry.",
            state_after_replay["usage_fact_count"]
            == state_before_replay["usage_fact_count"]
            and state_after_replay["score_entry_count"]
            == state_before_replay["score_entry_count"]
            and state_after_replay["score_ledger_total"]
            == state_before_replay["score_ledger_total"]
            and len(state_after_replay["drill_event_rows"]) == 1,
            {
                "facts_before": state_before_replay["usage_fact_count"],
                "facts_after": state_after_replay["usage_fact_count"],
                "score_entries_before": state_before_replay["score_entry_count"],
                "score_entries_after": state_after_replay["score_entry_count"],
                "score_total_before": state_before_replay["score_ledger_total"],
                "score_total_after": state_after_replay["score_ledger_total"],
            },
            {
                "facts_delta": 0,
                "score_entries_delta": 0,
                "score_total_delta": 0,
            },
        )
        self.stop_api(target_proc, "target-pre-revocation")

        phase_started = time.perf_counter()
        source_proc, _ = self.start_api(
            "source-revocation", self.credentials, self.source_storage
        )
        self.current_database = SOURCE_DB
        owner_session = requests.Session()
        self.login(
            owner_session, base_url, "p_he", "source-owner-login"
        )
        app_before = self.request(
            "application-before-revoke",
            owner_session,
            "GET",
            f"{base_url}/api/v1/applications/app_1",
        )
        app_before_body = app_before.json()
        self.check(
            "application_active_before_revoke",
            "Seed application is ACTIVE before revocation.",
            app_before.status_code == 200
            and app_before_body.get("status") == "ACTIVE",
            {
                "status_code": app_before.status_code,
                "status": app_before_body.get("status"),
                "etag": app_before_body.get("etag"),
            },
            {"status_code": 200, "status": "ACTIVE"},
        )
        revoke_response = self.request(
            "application-revoke-api",
            owner_session,
            "POST",
            f"{base_url}/api/v1/applications/app_1/revoke",
            headers={
                "If-Match": app_before_body["etag"],
                "Idempotency-Key": f"recovery-revoke-{uuid.uuid4().hex}",
            },
        )
        revoke_body = revoke_response.json()
        post_revocation_state = db_state(self.credentials, SOURCE_DB)
        self.check(
            "application_revoke_api",
            "Real revoke API marks application and active grant REVOKED.",
            revoke_response.status_code == 200
            and revoke_body.get("status") == "REVOKED"
            and post_revocation_state["application"]["status"] == "REVOKED"
            and post_revocation_state["grant"]["status"] == "REVOKED"
            and post_revocation_state["grant"]["revoked_at"] is not None,
            {
                "response": {
                    "status_code": revoke_response.status_code,
                    "status": revoke_body.get("status"),
                    "revision": revoke_body.get("revision"),
                    "etag": revoke_response.headers.get("ETag"),
                },
                "application": post_revocation_state["application"],
                "grant": post_revocation_state["grant"],
            },
            {"application_status": "REVOKED", "grant_status": "REVOKED"},
        )
        self.check(
            "revocation_does_not_change_ledger",
            "Revocation itself does not alter usage facts or score ledger.",
            post_revocation_state["usage_fact_count"]
            == state_after_replay["usage_fact_count"]
            and post_revocation_state["score_ledger_total"]
            == state_after_replay["score_ledger_total"],
            {
                "facts": post_revocation_state["usage_fact_count"],
                "score_total": post_revocation_state["score_ledger_total"],
            },
            {
                "facts": state_after_replay["usage_fact_count"],
                "score_total": state_after_replay["score_ledger_total"],
            },
        )
        self.stop_api(source_proc, "source-revocation")
        self.timings["revoke_on_source"] = round(
            time.perf_counter() - phase_started, 3
        )

        phase_started = time.perf_counter()
        backup2_result, backup2_manifest = self.run_backup(
            "backup-post-revocation", self.backup_b2
        )
        self.timings["backup_post_revocation"] = round(
            time.perf_counter() - phase_started, 3
        )
        drop_database(self.credentials, TARGET_DB)
        phase_started = time.perf_counter()
        restore2_result = self.run_restore(
            "restore-post-revocation", self.backup_b2, self.storage_b2
        )
        self.timings["restore_post_revocation"] = round(
            time.perf_counter() - phase_started, 3
        )
        self.current_database = TARGET_DB
        target2_state = db_state(self.credentials, TARGET_DB)
        restored_artifacts2_ok, restored_artifacts2_details = (
            self.artifacts_match_state(
                target2_state, self.storage_b2, backup2_manifest
            )
        )
        self.check(
            "restore_b2_verification",
            "Post-revocation restore verified manifest, dump digest, attachment metadata, database artifact references, schema counts, table checksums, and Alembic revision.",
            restore2_result["status"] == "ok"
            and restore2_result["verification"]["manifest_verified"]
            and restore2_result["verification"]["dump_sha256_match"]
            and restore2_result["verification"]["attachment_hashes_match"]
            and restore2_result["verification"]["attachment_metadata_match"]
            and restore2_result["verification"]["database_attachments_match"]
            and restore2_result["verification"]["schema_objects_match"]
            and restore2_result["verification"]["table_row_counts_match"]
            and restore2_result["verification"]["table_checksums_match"]
            and restore2_result["verification"]["alembic_revision_match"],
            restore2_result,
            {"all_restore_verification_true": True},
        )
        self.check(
            "restored_attachments_b2_hash",
            "Post-revocation backup restores identical attachment hashes.",
            restored_artifacts2_ok
            and restored_artifacts2_details["aggregate_sha256"]
            == restored_artifacts1_details["aggregate_sha256"],
            restored_artifacts2_details,
            {
                "aggregate_sha256": restored_artifacts1_details[
                    "aggregate_sha256"
                ],
                "file_count": 6,
            },
        )
        self.check(
            "restored_revoked_state_preserved",
            "Post-revocation backup restores application and grant in REVOKED state.",
            target2_state["application"]["status"] == "REVOKED"
            and target2_state["grant"]["status"] == "REVOKED"
            and target2_state["grant"]["revoked_at"] is not None,
            {
                "application": target2_state["application"],
                "grant": target2_state["grant"],
            },
            {"application_status": "REVOKED", "grant_status": "REVOKED"},
        )
        self.check(
            "restored_b2_ledger_matches",
            "Post-revocation restore preserves facts, score ledger, table counts, and table checksums.",
            target2_state["usage_fact_count"]
            == post_revocation_state["usage_fact_count"]
            and target2_state["score_ledger_total"]
            == post_revocation_state["score_ledger_total"]
            and target2_state["table_row_counts"]
            == post_revocation_state["table_row_counts"]
            and target2_state["table_checksums"]
            == post_revocation_state["table_checksums"],
            {
                "usage_fact_count": target2_state["usage_fact_count"],
                "score_ledger_total": target2_state["score_ledger_total"],
                "table_count": len(target2_state["table_row_counts"]),
                "table_checksum_count": len(target2_state["table_checksums"]),
            },
            {
                "usage_fact_count": post_revocation_state["usage_fact_count"],
                "score_ledger_total": post_revocation_state["score_ledger_total"],
                "table_count": len(post_revocation_state["table_row_counts"]),
                "table_checksum_count": len(post_revocation_state["table_checksums"]),
            },
        )

        target2_proc, _ = self.start_api(
            "target-post-revocation", self.credentials, self.storage_b2
        )
        self.current_database = TARGET_DB
        denied_tools = self.request(
            "revoked-app-tools-after-restore",
            requests.Session(),
            "GET",
            f"{base_url}/api/v1/applications/app_1/tools",
            headers={"X-App-Key": APP_KEY},
        )
        denied_replay = self.request(
            "revoked-app-replay-after-restore",
            requests.Session(),
            "POST",
            f"{base_url}/api/v1/usage-events",
            headers={"X-App-Key": APP_KEY, "X-Delegated-Person": "p_new"},
            json=event_payload,
        )
        denied_resume_owner = requests.Session()
        self.login(
            denied_resume_owner,
            base_url,
            "p_he",
            "target-b2-owner-login",
        )
        denied_resume = self.request(
            "revoked-app-resume-after-restore",
            denied_resume_owner,
            "POST",
            f"{base_url}/api/v1/applications/app_1/resume",
            headers={
                "If-Match": (
                    f'"{post_revocation_state["application"]["revision"]}"'
                ),
                "Idempotency-Key": f"recovery-resume-{uuid.uuid4().hex}",
            },
        )
        target2_after_requests = db_state(self.credentials, TARGET_DB)
        self.check(
            "revoked_requests_denied",
            "Restored revoked application rejects tools, event replay, and resume requests.",
            denied_tools.status_code == 403
            and denied_tools.json().get("code") == "APP_DISABLED"
            and denied_replay.status_code == 403
            and denied_replay.json().get("code") == "APP_DISABLED"
            and denied_resume.status_code == 403
            and denied_resume.json().get("code") == "APP_DISABLED",
            {
                "tools": {
                    "status_code": denied_tools.status_code,
                    "body": denied_tools.json(),
                },
                "replay": {
                    "status_code": denied_replay.status_code,
                    "body": denied_replay.json(),
                },
                "resume": {
                    "status_code": denied_resume.status_code,
                    "body": denied_resume.json(),
                },
            },
            {
                "tools": {"status_code": 403, "code": "APP_DISABLED"},
                "replay": {"status_code": 403, "code": "APP_DISABLED"},
                "resume": {"status_code": 403, "code": "APP_DISABLED"},
            },
        )
        self.check(
            "revoked_requests_no_ledger_change",
            "Denied requests after post-revocation restore add no facts or points and cannot revive grant.",
            target2_after_requests["usage_fact_count"]
            == target2_state["usage_fact_count"]
            and target2_after_requests["score_entry_count"]
            == target2_state["score_entry_count"]
            and target2_after_requests["score_ledger_total"]
            == target2_state["score_ledger_total"]
            and target2_after_requests["application"]["status"] == "REVOKED"
            and target2_after_requests["grant"]["status"] == "REVOKED",
            {
                "facts_before": target2_state["usage_fact_count"],
                "facts_after": target2_after_requests["usage_fact_count"],
                "score_entries_before": target2_state["score_entry_count"],
                "score_entries_after": target2_after_requests["score_entry_count"],
                "score_total_before": target2_state["score_ledger_total"],
                "score_total_after": target2_after_requests["score_ledger_total"],
                "application": target2_after_requests["application"],
                "grant": target2_after_requests["grant"],
            },
            {
                "facts_delta": 0,
                "score_entries_delta": 0,
                "score_total_delta": 0,
                "application_status": "REVOKED",
                "grant_status": "REVOKED",
            },
        )

        target2_stats_session = requests.Session()
        self.login(
            target2_stats_session,
            base_url,
            "p_shen",
            "target-b2-stats-login",
        )
        b2_statistics = self.statistics_probe(
            target2_stats_session, base_url, "restored-b2", from_date, to_date
        )
        self.check(
            "statistics_source_b2_equal",
            "Post-revocation restored statistics equal source responses and direct database aggregates.",
            b2_statistics["compact"] == source_statistics["compact"]
            and b2_statistics["direct"] == source_statistics["direct"],
            {
                "restored": b2_statistics["comparisons"],
                "source": source_statistics["comparisons"],
            },
            {"responses_equal": True, "direct_metrics_equal": True},
        )
        health_latencies: list[float] = []
        stats_latencies: list[float] = []
        for _ in range(25):
            started = time.perf_counter()
            response = requests.get(f"{base_url}/api/v1/ready", timeout=5)
            health_latencies.append((time.perf_counter() - started) * 1000)
            if response.status_code != 200:
                raise DrillError(f"Latency ready probe failed: {response.status_code}")
        for _ in range(15):
            started = time.perf_counter()
            response = requests.get(
                f"{base_url}/api/v1/statistics",
                params={
                    "metric": "effective_runs",
                    "direction": "provider",
                    "period_mode": "custom",
                    "from": from_date,
                    "to": to_date,
                },
                headers={"X-Assignment-Id": "a_shen_admin"},
                cookies=target2_stats_session.cookies,
                timeout=5,
            )
            stats_latencies.append((time.perf_counter() - started) * 1000)
            if response.status_code != 200:
                raise DrillError(
                    f"Latency statistics probe failed: {response.status_code}"
                )
        latency = {
            "ready_ms": {
                "samples": len(health_latencies),
                "p50": _percentile(health_latencies, 0.50),
                "p95": _percentile(health_latencies, 0.95),
                "max": round(max(health_latencies), 3),
            },
            "statistics_ms": {
                "samples": len(stats_latencies),
                "p50": _percentile(stats_latencies, 0.50),
                "p95": _percentile(stats_latencies, 0.95),
                "max": round(max(stats_latencies), 3),
            },
            "method": "Sequential local probes against a small seed fixture; not a production capacity test.",
        }
        self.stop_api(target2_proc, "target-post-revocation")
        self.timings["post_restore_checks"] = round(
            time.perf_counter() - phase_started, 3
        )

        self.report = {
            "acceptance_id": "RA-AC-35",
            "title": "Same-version database and attachment backup/restore drill",
            "status": "passed",
            "executed_at": iso_utc(self.started_at),
            "duration_seconds": round(time.perf_counter() - self.started, 3),
            "environment": {
                "isolated": True,
                "orchestration": "Windows PowerShell wrappers over Python recovery engine",
                "mysql_endpoint": "127.0.0.1:13306",
                "mysql_container": self.args.docker_container,
                "mysql_version": backup1_manifest["source"]["server_version"],
                "redis": "not used; process-local cache",
                "backend_port": self.args.api_port,
                "source_database": SOURCE_DB,
                "restore_database": TARGET_DB,
                "storage_source": str(self.source_storage),
                "storage_restore_pre": str(self.storage_b1),
                "storage_restore_post": str(self.storage_b2),
                "fixture_scope": "project seed_all fixture, not production scale",
            },
            "documentation_audit": {
                "scope": [
                    "backend/deploy/backup-mysql.ps1",
                    "backend/deploy/README.md",
                    "PRODUCTION_DEPLOYMENT.md",
                ],
                "findings": DOCUMENTATION_AUDIT,
            },
            "commands": self.commands,
            "http_operations": self.operations,
            "timings_seconds": self.timings,
            "backups": {
                "pre_revocation": {
                    "directory": str(self.backup_b1),
                    "result": backup1_result,
                    "manifest_summary": {
                        "backup_id": backup1_manifest["backup_id"],
                        "created_at": backup1_manifest["created_at"],
                        "git": backup1_manifest["git"],
                        "alembic_revisions": backup1_manifest["source"][
                            "alembic_revisions"
                        ],
                        "table_row_counts": backup1_manifest["source"][
                            "table_row_counts"
                        ],
                        "table_checksum_count": len(
                            backup1_manifest["source"]["table_checksums"]
                        ),
                        "attachments": backup1_manifest["attachments"],
                        "database_dump": backup1_manifest["database_dump"],
                        "consistency": backup1_manifest["consistency"],
                    },
                },
                "post_revocation": {
                    "directory": str(self.backup_b2),
                    "result": backup2_result,
                    "manifest_summary": {
                        "backup_id": backup2_manifest["backup_id"],
                        "created_at": backup2_manifest["created_at"],
                        "git_head": backup2_manifest["git"]["head"],
                        "git_dirty": backup2_manifest["git"]["dirty"],
                        "alembic_revisions": backup2_manifest["source"][
                            "alembic_revisions"
                        ],
                        "database_dump_sha256": backup2_manifest["database_dump"][
                            "sha256"
                        ],
                        "attachments_aggregate_sha256": backup2_manifest[
                            "attachments"
                        ]["aggregate_sha256"],
                        "consistency": backup2_manifest["consistency"],
                    },
                },
            },
            "checks": self.checks,
            "key_measurements": {
                "dataset": {
                    "seed_artifact_count": len(source_state["artifacts"]),
                    "attachment_total_bytes": sum(
                        item["size_bytes"]
                        for item in backup1_manifest["attachments"]["files"]
                    ),
                    "score_entries": source_state["score_entry_count"],
                    "score_ledger_total": source_state["score_ledger_total"],
                    "score_by_reason": source_state["score_by_reason"],
                    "first_release_sheet_points": source_state[
                        "sheet_first_listed_points"
                    ],
                    "drill_first_use_points": source_state[
                        "drill_first_use_points"
                    ],
                    "usage_fact_count": source_state["usage_fact_count"],
                    "usage_fact_groups": source_state["usage_fact_groups"],
                },
                "attachments": {
                    "sha256_aggregate": backup1_manifest["attachments"][
                        "aggregate_sha256"
                    ],
                    "files": [
                        {
                            "path": item["path"],
                            "size_bytes": item["size_bytes"],
                            "sha256": item["sha256"],
                        }
                        for item in backup1_manifest["attachments"]["files"]
                    ],
                    "live_download_sha256": downloaded_digest,
                    "live_download_bytes": len(content_response.content),
                },
                "database": {
                    "dump_sha256": backup1_manifest["database_dump"]["sha256"],
                    "dump_size_bytes": backup1_manifest["database_dump"][
                        "size_bytes"
                    ],
                    "row_counts": backup1_manifest["source"]["table_row_counts"],
                    "table_checksum_count": len(
                        backup1_manifest["source"]["table_checksums"]
                    ),
                    "alembic_revisions": backup1_manifest["source"][
                        "alembic_revisions"
                    ],
                    "git_head": backup1_manifest["git"]["head"],
                    "git_dirty": backup1_manifest["git"]["dirty"],
                    "git_tracked_diff_sha256": backup1_manifest["git"][
                        "tracked_diff_sha256"
                    ],
                },
                "backup_consistency": backup1_manifest["consistency"],
                "idempotency": {
                    "event_id": EVENT_ID,
                    "execution_id": EXECUTION_ID,
                    "fact_id": fact_id,
                    "first_status_code": accepted_response.status_code,
                    "replay_status_code": replay_response.status_code,
                    "replay_duplicate": replay_body.get("duplicate"),
                    "fact_count_before_replay": state_before_replay[
                        "usage_fact_count"
                    ],
                    "fact_count_after_replay": state_after_replay[
                        "usage_fact_count"
                    ],
                    "score_total_before_replay": state_before_replay[
                        "score_ledger_total"
                    ],
                    "score_total_after_replay": state_after_replay[
                        "score_ledger_total"
                    ],
                },
                "statistics": {
                    "period_from": source_statistics["from"],
                    "period_to": source_statistics["to"],
                    "source": source_statistics["comparisons"],
                    "restored_pre_revocation": b1_statistics["comparisons"],
                    "restored_post_revocation": b2_statistics["comparisons"],
                },
                "revocation": {
                    "application_status": target2_after_requests["application"][
                        "status"
                    ],
                    "grant_status": target2_after_requests["grant"]["status"],
                    "tools_status_code": denied_tools.status_code,
                    "replay_status_code": denied_replay.status_code,
                    "resume_status_code": denied_resume.status_code,
                    "facts_before_denied_requests": target2_state[
                        "usage_fact_count"
                    ],
                    "facts_after_denied_requests": target2_after_requests[
                        "usage_fact_count"
                    ],
                    "score_total_before_denied_requests": target2_state[
                        "score_ledger_total"
                    ],
                    "score_total_after_denied_requests": target2_after_requests[
                        "score_ledger_total"
                    ],
                },
                "restored_latency_probe": latency,
            },
            "limitations": [
                "This is an isolated local drill using the small seed_all fixture, not a production environment or production capacity sign-off.",
                "MySQL logical dump does not include binlog/PITR; restoration loses transactions committed after the dump and revocation state committed only after the dump.",
                "No offsite copy, object-storage replication, backup encryption/KMS, retention scheduler, or disaster-recovery network failure test was performed.",
                "Redis cache was deliberately not used; process-local memory cache was exercised while MySQL and attachments were verified.",
                "The database dump and attachment copy are not an atomic cross-resource snapshot; the drill stopped API writes before each backup, and operators must quiesce writes for production runs.",
                "A DB backup taken before a later revocation can restore an older ACTIVE grant; operators must take a post-revocation backup (as B2 does here) or replay an append-only revocation journal before reopening traffic.",
                "The source worktree was already dirty; git HEAD, dirty status, and tracked diff digest are recorded, but this run does not certify a clean candidate build.",
                "Latency samples are small sequential local probes and do not replace the root specification's 10k/1M/50-concurrency capacity test.",
            ],
            "cleanup": {},
        }

    def cleanup(self) -> None:
        errors: list[str] = []
        for record in reversed(self.processes):
            process = record["process"]
            if process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=10)
                except (OSError, subprocess.SubprocessError):
                    try:
                        process.kill()
                        process.wait(timeout=10)
                    except (OSError, subprocess.SubprocessError) as exc:
                        errors.append(f"stop pid {process.pid}: {exc}")
            handle = record.get("handle")
            if handle is not None and not handle.closed:
                handle.close()
        source_exists = None
        target_exists = None
        if self.guard_validated and self.credentials is not None:
            for database in (TARGET_DB, SOURCE_DB):
                try:
                    drop_database(self.credentials, database)
                except (
                    recovery.RecoveryError,
                    pymysql.MySQLError,
                    OSError,
                ) as exc:
                    errors.append(f"drop {database}: {exc}")
            try:
                source_exists = database_exists(self.credentials, SOURCE_DB)
                target_exists = database_exists(self.credentials, TARGET_DB)
            except (
                recovery.RecoveryError,
                pymysql.MySQLError,
                OSError,
            ) as exc:
                errors.append(f"verify database cleanup: {exc}")
        port_open = port_is_open(self.args.api_port)
        cleanup = {
            "backend_processes_stopped": all(
                record["process"].poll() is not None for record in self.processes
            )
            and not port_open,
            "port_8035_open": port_open,
            "source_database_exists": source_exists,
            "target_database_exists": target_exists,
            "errors": errors,
            "containers_stopped_or_modified": False,
            "retained_artifacts": {
                "backup_pre_revocation": str(self.backup_b1),
                "backup_post_revocation": str(self.backup_b2),
                "restored_storage_pre_revocation": str(self.storage_b1),
                "restored_storage_post_revocation": str(self.storage_b2),
                "source_storage": str(self.source_storage),
                "logs": str(self.log_dir),
                "report": str(self.report_path),
            },
        }
        if errors or source_exists or target_exists or port_open:
            cleanup["status"] = "failed"
        else:
            cleanup["status"] = "passed"
        self._cleanup_result = cleanup
        if self.report:
            self.report["cleanup"] = cleanup

    def write_report(self, error: str | None = None) -> None:
        if error is not None:
            self.report = self.report or {
                "acceptance_id": "RA-AC-35",
                "title": "Same-version database and attachment backup/restore drill",
                "status": "failed",
                "executed_at": iso_utc(self.started_at),
                "environment": {
                    "isolated": True,
                    "mysql_endpoint": "127.0.0.1:13306",
                    "source_database": SOURCE_DB,
                    "restore_database": TARGET_DB,
                    "backend_port": self.args.api_port,
                },
                "documentation_audit": {
                    "scope": [
                        "backend/deploy/backup-mysql.ps1",
                        "backend/deploy/README.md",
                        "PRODUCTION_DEPLOYMENT.md",
                    ],
                    "findings": DOCUMENTATION_AUDIT,
                },
                "commands": self.commands,
                "http_operations": self.operations,
                "timings_seconds": self.timings,
                "checks": self.checks,
                "limitations": [
                    "This is an isolated local drill using the small seed_all fixture, not a production environment or production capacity sign-off.",
                    "MySQL logical dump does not include binlog/PITR and no offsite copy was tested.",
                ],
            }
            self.report["status"] = "failed"
            self.report["error"] = error
        self.report["duration_seconds"] = round(time.perf_counter() - self.started, 3)
        self.report["cleanup"] = getattr(self, "_cleanup_result", self.report.get("cleanup", {}))
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(
            json.dumps(self.report, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", required=True)
    parser.add_argument(
        "--docker-container", default="easyhub-verify-mysql-20261220"
    )
    parser.add_argument("--docker-mysql-port", type=int, default=3306)
    parser.add_argument("--docker-via-wsl", action="store_true", default=True)
    parser.add_argument("--no-docker-via-wsl", dest="docker_via_wsl", action="store_false")
    parser.add_argument("--api-port", type=int, default=API_PORT)
    parser.add_argument("--powershell", default="powershell.exe")
    parser.add_argument("--report", default=str(REPORT_PATH))
    parser.add_argument("--timeout-seconds", type=int, default=3600)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    drill = Drill(args)
    failure: str | None = None
    try:
        drill.validate_guard()
        drill.run()
    except BaseException as exc:  # noqa: BLE001
        failure = f"{type(exc).__name__}: {exc}"
        if not drill.report:
            drill.report = {}
    finally:
        drill.cleanup()
        cleanup_result = getattr(drill, "_cleanup_result", {})
        if failure is None and cleanup_result.get("status") != "passed":
            failure = f"Cleanup failed: {cleanup_result.get('errors')}"
            if drill.report:
                drill.report["status"] = "failed"
        drill.write_report(failure)
    if failure:
        print(f"Recovery drill failed: {failure}", file=sys.stderr)
        return 1
    print(f"Recovery drill passed: {drill.report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
