#!/usr/bin/env python3
"""Backup and restore Easy Hub MySQL databases together with attachment storage."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import pymysql

FORMAT_VERSION = 2
TOOL_VERSION = "2.0.0"
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
SYSTEM_DATABASES = {"information_schema", "mysql", "performance_schema", "sys"}
IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_]{1,64}$")


class RecoveryError(RuntimeError):
    pass


@dataclass(frozen=True)
class DatabaseCredentials:
    host: str
    port: int
    user: str
    password: str
    database: str


@dataclass(frozen=True)
class MysqlTransport:
    credentials: DatabaseCredentials
    mode: str
    base_command: list[str]
    bin_dir: Path | None
    container: str | None
    client_host: str
    client_port: int
    via_wsl: bool

    def _environment(self) -> dict[str, str]:
        env = os.environ.copy()
        env["MYSQL_PWD"] = self.credentials.password
        if self.via_wsl:
            current = [item for item in env.get("WSLENV", "").split(":") if item]
            bare = [item.split("/", 1)[0] for item in current]
            if "MYSQL_PWD" not in bare:
                current.append("MYSQL_PWD")
            env["WSLENV"] = ":".join(current)
        return env

    def _client_command(
        self,
        program: str,
        exec_options: list[str],
        program_options: list[str],
    ) -> list[str]:
        common = [
            "--protocol=TCP",
            "-h",
            self.client_host,
            "-P",
            str(self.client_port),
            "-u",
            self.credentials.user,
            "--default-character-set=utf8mb4",
        ]
        if self.mode == "docker":
            return [
                *self.base_command,
                "exec",
                *exec_options,
                "-e",
                "MYSQL_PWD",
                str(self.container),
                program,
                *common,
                *program_options,
            ]
        binary = self.bin_dir / program
        if os.name == "nt":
            binary = self.bin_dir / f"{program}.exe"
        if not binary.is_file():
            raise RecoveryError(f"MySQL client binary not found: {binary}")
        return [str(binary), *common, *program_options]

    def dump(self, *, output_file: Path, timeout_seconds: int) -> str:
        command = self._client_command(
            "mysqldump",
            [],
            [
                "--single-transaction",
                "--quick",
                "--routines",
                "--events",
                "--triggers",
                "--hex-blob",
                "--set-gtid-purged=OFF",
                "--no-tablespaces",
                "--skip-dump-date",
            ],
        )
        command.append(self.credentials.database)
        version_command = self._client_command("mysqldump", [], ["--version"])
        stdout_version = subprocess.run(
            version_command,
            env=self._environment(),
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=min(timeout_seconds, 60),
        )
        if stdout_version.returncode != 0:
            detail = (stdout_version.stderr or stdout_version.stdout).strip()
            raise RecoveryError(f"Unable to execute mysqldump: {detail}")
        with output_file.open("wb") as handle:
            result = subprocess.run(
                command,
                stdout=handle,
                stderr=subprocess.PIPE,
                env=self._environment(),
                check=False,
                timeout=timeout_seconds,
            )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RecoveryError(
                f"mysqldump failed with exit code {result.returncode}: {detail}"
            )
        if output_file.stat().st_size == 0:
            raise RecoveryError("mysqldump produced an empty file.")
        return stdout_version.stdout.strip()

    def restore(self, *, input_file: Path, timeout_seconds: int) -> None:
        command = self._client_command("mysql", ["-i"], [])
        command.append(self.credentials.database)
        with input_file.open("rb") as handle:
            result = subprocess.run(
                command,
                stdin=handle,
                capture_output=True,
                env=self._environment(),
                check=False,
                timeout=timeout_seconds,
            )
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise RecoveryError(
                f"mysql restore failed with exit code {result.returncode}: {detail}"
            )

def parse_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise RecoveryError(f"Environment file not found: {path}")
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def parse_database_credentials(
    values: dict[str, str], *, database_override: str | None = None
) -> DatabaseCredentials:
    db_url = values.get("EASYHUB_DB_URL", "").strip()
    if not db_url:
        raise RecoveryError("EASYHUB_DB_URL is missing from the environment file.")
    parsed = urlsplit(db_url)
    if not parsed.scheme.startswith("mysql"):
        raise RecoveryError("EASYHUB_DB_URL must use a MySQL driver.")
    if not parsed.hostname or not parsed.username:
        raise RecoveryError("EASYHUB_DB_URL must include host and user.")
    database = database_override or unquote(parsed.path.lstrip("/"))
    if not database:
        raise RecoveryError("A database name is required.")
    validate_identifier(database, "database")
    try:
        port = parsed.port or 3306
    except ValueError as exc:
        raise RecoveryError(f"Invalid MySQL port in EASYHUB_DB_URL: {exc}") from exc
    return DatabaseCredentials(
        host=parsed.hostname,
        port=port,
        user=unquote(parsed.username),
        password=unquote(parsed.password or ""),
        database=database,
    )


def mysql_url(credentials: DatabaseCredentials) -> str:
    user = quote(credentials.user, safe="")
    password = quote(credentials.password, safe="")
    database = quote(credentials.database, safe="")
    return (
        f"mysql+pymysql://{user}:{password}@{credentials.host}:"
        f"{credentials.port}/{database}?charset=utf8mb4"
    )


def validate_identifier(value: str, label: str) -> None:
    if not isinstance(value, str) or not IDENTIFIER_PATTERN.fullmatch(value):
        raise RecoveryError(
            f"Invalid {label} identifier {value!r}; use letters, digits, and underscores only."
        )


def quote_identifier(value: str) -> str:
    validate_identifier(value, "SQL")
    return "`" + value.replace("`", "``") + "`"


def is_symlink_or_junction(path: Path) -> bool:
    is_junction = getattr(path, "is_junction", None)
    return path.is_symlink() or bool(is_junction and is_junction())


def resolve_local_path(
    raw: str, *, base: Path, label: str = "Path"
) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    if is_symlink_or_junction(path):
        raise RecoveryError(
            f"{label} must not be a symbolic link or junction: {path}"
        )
    return path.resolve(strict=False)


def source_storage_dir(values: dict[str, str], env_file: Path) -> Path:
    raw = values.get("EASYHUB_STORAGE_DIR", "").strip()
    if not raw:
        raise RecoveryError("EASYHUB_STORAGE_DIR is missing from the environment file.")
    return resolve_local_path(
        raw,
        base=env_file.resolve().parent,
        label="Source storage directory",
    )


def _find_binary_directory(raw: str | None) -> Path | None:
    if not raw:
        return None
    path = Path(raw).expanduser().resolve(strict=False)
    if path.is_file():
        path = path.parent
    if not path.is_dir():
        raise RecoveryError(f"MySQL binary directory not found: {path}")
    return path


def resolve_mysql_transport(
    args: argparse.Namespace, credentials: DatabaseCredentials
) -> MysqlTransport:
    bin_dir = _find_binary_directory(args.mysql_bin)
    if args.docker_container and bin_dir:
        raise RecoveryError("Use either --mysql-bin or --docker-container, not both.")
    if args.docker_container:
        via_wsl = bool(args.docker_via_wsl)
        if via_wsl:
            base = ["wsl.exe", "-e", "docker"]
        else:
            executable = shutil.which("docker")
            if not executable:
                raise RecoveryError(
                    "docker executable not found; install Docker CLI or pass --docker-via-wsl."
                )
            base = [executable]
        client_host = args.docker_mysql_host or credentials.host
        client_port = args.docker_mysql_port or credentials.port
        return MysqlTransport(
            credentials=credentials,
            mode="docker",
            base_command=base,
            bin_dir=None,
            container=args.docker_container,
            client_host=client_host,
            client_port=client_port,
            via_wsl=via_wsl,
        )
    if bin_dir is None:
        mysql_dump = shutil.which("mysqldump")
        mysql_client = shutil.which("mysql")
        if not mysql_dump or not mysql_client:
            raise RecoveryError(
                "MySQL client tools were not found; pass --mysql-bin or --docker-container."
            )
        bin_dir = Path(mysql_dump).resolve().parent
        if Path(mysql_client).resolve().parent != bin_dir:
            raise RecoveryError(
                "mysql and mysqldump resolve to different directories; pass --mysql-bin."
            )
    return MysqlTransport(
        credentials=credentials,
        mode="native",
        base_command=[],
        bin_dir=bin_dir,
        container=None,
        client_host=credentials.host,
        client_port=credentials.port,
        via_wsl=False,
    )


def connect_mysql(credentials: DatabaseCredentials, *, database: str | None = None):
    parameters: dict[str, Any] = {
        "host": credentials.host,
        "port": credentials.port,
        "user": credentials.user,
        "password": credentials.password,
        "charset": "utf8mb4",
        "autocommit": True,
        "connect_timeout": 10,
        "read_timeout": 120,
        "write_timeout": 120,
    }
    if database:
        parameters["database"] = database
    try:
        return pymysql.connect(**parameters)
    except pymysql.MySQLError as exc:
        raise RecoveryError(
            f"Cannot connect to MySQL at {credentials.host}:{credentials.port} "
            f"as {credentials.user}: {exc}"
        ) from exc


def database_snapshot(
    connection, database: str
) -> tuple[dict[str, Any], list[str]]:
    snapshot: dict[str, Any] = {"database": database}
    with connection.cursor() as cursor:
        cursor.execute("SELECT VERSION()")
        snapshot["server_version"] = str(cursor.fetchone()[0])
        cursor.execute(
            "SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME "
            "FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
            (database,),
        )
        schema_row = cursor.fetchone()
        if schema_row is None:
            raise RecoveryError(f"Source database does not exist: {database}")
        snapshot["charset"] = str(schema_row[0])
        snapshot["collation"] = str(schema_row[1])
        cursor.execute(
            "SELECT TABLE_NAME, TABLE_TYPE FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME",
            (database,),
        )
        objects = [
            {"name": str(row[0]), "type": str(row[1])} for row in cursor.fetchall()
        ]
        snapshot["schema_objects"] = objects
        counts: dict[str, int] = {}
        for item in objects:
            if item["type"] != "BASE TABLE":
                continue
            cursor.execute(
                f"SELECT COUNT(*) FROM {quote_identifier(database)}."
                f"{quote_identifier(item['name'])}"
            )
            counts[item["name"]] = int(cursor.fetchone()[0])
        snapshot["table_row_counts"] = counts
        checksums: dict[str, int] = {}
        if counts:
            checksum_targets = ", ".join(
                f"{quote_identifier(database)}.{quote_identifier(table_name)}"
                for table_name in sorted(counts)
            )
            try:
                cursor.execute(f"CHECKSUM TABLE {checksum_targets}")
                checksum_rows = cursor.fetchall()
            except pymysql.MySQLError as exc:
                raise RecoveryError(
                    f"Unable to checksum tables in {database}: {exc}"
                ) from exc
            if len(checksum_rows) != len(counts):
                raise RecoveryError(
                    f"CHECKSUM TABLE returned {len(checksum_rows)} rows for "
                    f"{len(counts)} tables in {database}."
                )
            for reported_table, checksum in checksum_rows:
                table_name = str(reported_table).rsplit(".", 1)[-1].strip("`")
                if table_name not in counts or checksum is None:
                    raise RecoveryError(
                        f"Unable to read CHECKSUM TABLE result for "
                        f"{reported_table!r} in {database}."
                    )
                checksums[table_name] = int(checksum)
            if sorted(checksums) != sorted(counts):
                raise RecoveryError(
                    f"CHECKSUM TABLE did not cover all tables in {database}."
                )
        snapshot["table_checksums"] = checksums
        try:
            cursor.execute("SELECT version_num FROM alembic_version ORDER BY version_num")
            snapshot["alembic_revisions"] = [str(row[0]) for row in cursor.fetchall()]
        except pymysql.MySQLError:
            snapshot["alembic_revisions"] = []
        try:
            cursor.execute(
                "SELECT object_ref, sha256, size_bytes FROM artifacts "
                "ORDER BY object_ref, id"
            )
            artifact_rows = cursor.fetchall()
        except pymysql.MySQLError as exc:
            raise RecoveryError(
                f"Unable to read artifact references from {database}: {exc}"
            ) from exc
        snapshot["artifact_objects"] = [
            {
                "path": str(object_ref),
                "sha256": str(digest),
                "size_bytes": int(size_bytes),
            }
            for object_ref, digest, size_bytes in artifact_rows
        ]
        normalized_attachments(
            snapshot["artifact_objects"], "Database artifact references"
        )
    return snapshot, snapshot["alembic_revisions"]


def run_alembic_current(database_url: str, timeout_seconds: int) -> dict[str, Any]:
    environment = os.environ.copy()
    environment["EASYHUB_DB_URL"] = database_url
    environment["EASYHUB_AUTO_CREATE"] = "false"
    environment["EASYHUB_SEED_ON_START"] = "false"
    environment["PYTHONUTF8"] = "1"
    try:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "current"],
            cwd=BACKEND_DIR,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
    except FileNotFoundError as exc:
        raise RecoveryError(f"Python executable not found: {sys.executable}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RecoveryError(
            f"alembic current failed with exit code {result.returncode}: {detail}"
        )
    output = result.stdout.strip()
    stderr = result.stderr.strip()
    return {
        "command": [sys.executable, "-m", "alembic", "current"],
        "exit_code": result.returncode,
        "output": output,
        "stderr": stderr,
    }


def _run_git(arguments: list[str], *, binary: bool = False) -> subprocess.CompletedProcess:
    executable = shutil.which("git")
    if not executable:
        raise RecoveryError("git executable is required to record code provenance.")
    try:
        result = subprocess.run(
            [executable, *arguments],
            cwd=REPO_ROOT,
            capture_output=True,
            check=False,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        raise RecoveryError(f"git command timed out: git {' '.join(arguments)}") from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise RecoveryError(
            f"git command failed ({result.returncode}): git {' '.join(arguments)}: {detail}"
        )
    return result


def git_metadata() -> dict[str, Any]:
    head = _run_git(["rev-parse", "--verify", "HEAD"]).stdout.decode().strip()
    branch_result = _run_git(["branch", "--show-current"])
    branch = branch_result.stdout.decode("utf-8", errors="replace").strip()
    status_result = _run_git(
        ["status", "--porcelain=v1", "--untracked-files=all"]
    )
    status_text = status_result.stdout.decode("utf-8", errors="replace")
    status_lines = [
        line for line in status_text.replace("\r\n", "\n").split("\n") if line
    ]
    tracked_diff = _run_git(["diff", "--binary", "--no-color", "HEAD"]).stdout
    staged_diff = _run_git(
        ["diff", "--cached", "--binary", "--no-color"]
    ).stdout
    return {
        "head": head,
        "branch": branch or None,
        "dirty": bool(status_lines),
        "status_porcelain": status_lines,
        "tracked_diff_bytes": len(tracked_diff),
        "tracked_diff_sha256": hashlib.sha256(tracked_diff).hexdigest(),
        "staged_diff_bytes": len(staged_diff),
        "staged_diff_sha256": hashlib.sha256(staged_diff).hexdigest(),
    }


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def file_contains_bytes(path: Path, needle: bytes) -> bool:
    overlap = max(len(needle) - 1, 0)
    tail = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                return False
            window = tail + chunk
            if needle in window:
                return True
            tail = window[-overlap:] if overlap else b""


def _posix_relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _validated_relative_path(raw: str) -> Path:
    parsed = PurePosixPath(raw)
    try:
        encoded = raw.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise RecoveryError(
            f"Relative attachment path is not valid UTF-8: {raw!r}"
        ) from exc
    if (
        not raw
        or parsed.is_absolute()
        or parsed.as_posix() != raw
        or ".." in parsed.parts
        or "." in parsed.parts
        or ":" in raw
        or "\\" in raw
        or any(ord(character) < 32 for character in raw)
        or len(encoded) > 4096
        or any(len(part.encode("utf-8")) > 255 for part in parsed.parts)
    ):
        raise RecoveryError(f"Unsafe relative attachment path in manifest: {raw!r}")
    return Path(*parsed.parts)


def normalized_attachments(
    items: list[dict[str, Any]], label: str
) -> dict[str, tuple[int, str]]:
    normalized: dict[str, tuple[int, str]] = {}
    for item in items:
        if not isinstance(item, dict):
            raise RecoveryError(f"{label} entries must be objects.")
        path = item.get("path")
        size = item.get("size_bytes")
        digest = item.get("sha256")
        if not isinstance(path, str):
            raise RecoveryError(f"{label} entry has no string path.")
        _validated_relative_path(path)
        if (
            not isinstance(size, int)
            or isinstance(size, bool)
            or size < 0
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise RecoveryError(
                f"{label} entry has invalid size or SHA-256: {path!r}"
            )
        if path in normalized:
            raise RecoveryError(f"{label} contains duplicate paths: {path!r}")
        normalized[path] = (size, digest)
    return normalized


def normalized_file_metadata(
    items: list[dict[str, Any]], label: str
) -> dict[str, tuple[int, str, str, str]]:
    normalized_attachments(items, label)
    metadata_by_path: dict[str, tuple[int, str, str, str]] = {}
    for item in items:
        path = item["path"]
        modified_at = item.get("modified_at")
        mode = item.get("mode")
        if (
            not isinstance(modified_at, str)
            or len(modified_at) > 40
            or not modified_at.endswith("Z")
        ):
            raise RecoveryError(
                f"{label} entry has invalid modified_at timestamp: {path!r}"
            )
        try:
            parsed_time = datetime.fromisoformat(modified_at)
        except ValueError as exc:
            raise RecoveryError(
                f"{label} entry has invalid modified_at timestamp: {path!r}"
            ) from exc
        if parsed_time.utcoffset() != timedelta(0):
            raise RecoveryError(
                f"{label} entry modified_at must be UTC: {path!r}"
            )
        if not isinstance(mode, str) or not re.fullmatch(r"0o[0-7]{3,4}", mode):
            raise RecoveryError(f"{label} entry has invalid mode: {path!r}")
        metadata_by_path[path] = (
            item["size_bytes"],
            item["sha256"],
            modified_at,
            mode,
        )
    return metadata_by_path


def attachment_reference_mismatch(
    left: dict[str, tuple[Any, ...]],
    right: dict[str, tuple[Any, ...]],
) -> str | None:
    if left == right:
        return None
    missing = sorted(set(left) - set(right))
    unexpected = sorted(set(right) - set(left))
    changed = sorted(
        path for path in set(left) & set(right) if left[path] != right[path]
    )
    details = []
    if missing:
        details.append("missing=" + ",".join(missing))
    if unexpected:
        details.append("unexpected=" + ",".join(unexpected))
    if changed:
        details.append("changed=" + ",".join(changed))
    return "; ".join(details) or "unknown mismatch"


def validate_manifest_contract(manifest: dict[str, Any]) -> None:
    if manifest.get("format_version") != FORMAT_VERSION:
        raise RecoveryError(
            f"Unsupported manifest format_version: {manifest.get('format_version')!r}"
        )
    backup_id = manifest.get("backup_id")
    if not isinstance(backup_id, str) or not re.fullmatch(
        r"\d{8}T\d{6}Z-[0-9a-f]{8}", backup_id
    ):
        raise RecoveryError("Manifest backup_id has an invalid format.")
    for field in ("created_at", "started_at"):
        value = manifest.get(field)
        if not isinstance(value, str) or len(value) > 40 or not value.endswith("Z"):
            raise RecoveryError(f"Manifest {field} is missing or not UTC.")
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError as exc:
            raise RecoveryError(f"Manifest {field} is invalid.") from exc
        if parsed.utcoffset() != timedelta(0):
            raise RecoveryError(f"Manifest {field} must be UTC.")
    tool = manifest.get("tool")
    if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
        raise RecoveryError("Manifest tool metadata is invalid.")
    source = manifest.get("source")
    if not isinstance(source, dict):
        raise RecoveryError("Manifest source must be an object.")
    database = source.get("database")
    validate_identifier(database, "manifest source database")
    validate_identifier(source.get("charset"), "manifest source charset")
    validate_identifier(source.get("collation"), "manifest source collation")
    schema_objects = source.get("schema_objects")
    if not isinstance(schema_objects, list) or not schema_objects:
        raise RecoveryError("Manifest source.schema_objects must be a non-empty list.")
    base_tables: list[str] = []
    for item in schema_objects:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("type"), str)
        ):
            raise RecoveryError("Manifest schema_objects contains an invalid entry.")
        validate_identifier(item["name"], "manifest schema object")
        if item["type"] == "BASE TABLE":
            base_tables.append(item["name"])
    if len(base_tables) != len(set(base_tables)):
        raise RecoveryError("Manifest schema_objects contains duplicate tables.")
    table_counts = source.get("table_row_counts")
    table_checksums = source.get("table_checksums")
    if not isinstance(table_counts, dict) or sorted(table_counts) != sorted(base_tables):
        raise RecoveryError("Manifest table_row_counts do not match base tables.")
    if any(
        not isinstance(value, int) or isinstance(value, bool) or value < 0
        for value in table_counts.values()
    ):
        raise RecoveryError("Manifest table_row_counts contains invalid counts.")
    if not isinstance(table_checksums, dict) or sorted(table_checksums) != sorted(
        base_tables
    ):
        raise RecoveryError("Manifest table_checksums do not match base tables.")
    if any(
        not isinstance(value, int) or isinstance(value, bool)
        for value in table_checksums.values()
    ):
        raise RecoveryError("Manifest table_checksums contains invalid values.")
    revisions = source.get("alembic_revisions")
    if not isinstance(revisions, list) or any(
        not isinstance(revision, str) or not revision for revision in revisions
    ):
        raise RecoveryError("Manifest source.alembic_revisions is invalid.")
    if not isinstance(source.get("artifact_objects"), list):
        raise RecoveryError("Manifest source.artifact_objects must be a list.")
    if not isinstance(source.get("storage_dir"), str):
        raise RecoveryError("Manifest source.storage_dir must be a string.")
    git = manifest.get("git")
    if (
        not isinstance(git, dict)
        or not isinstance(git.get("head"), str)
        or not re.fullmatch(r"[0-9a-f]{40,64}", git["head"])
        or not isinstance(git.get("dirty"), bool)
        or not isinstance(git.get("status_porcelain"), list)
        or not isinstance(git.get("tracked_diff_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", git["tracked_diff_sha256"])
    ):
        raise RecoveryError("Manifest git provenance is invalid.")
    dump_info = manifest.get("database_dump")
    if (
        not isinstance(dump_info, dict)
        or dump_info.get("path") != "database.sql"
        or not isinstance(dump_info.get("size_bytes"), int)
        or isinstance(dump_info.get("size_bytes"), bool)
        or dump_info["size_bytes"] <= 0
        or not isinstance(dump_info.get("sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", dump_info["sha256"])
    ):
        raise RecoveryError("Manifest database_dump metadata is invalid.")
    attachments = manifest.get("attachments")
    if not isinstance(attachments, dict) or attachments.get("root") != "storage":
        raise RecoveryError("Manifest attachments.root must be storage.")
    manifest_files = attachments.get("files")
    directories = attachments.get("directories")
    if not isinstance(manifest_files, list):
        raise RecoveryError("Manifest attachments.files must be a list.")
    if not isinstance(directories, list) or any(
        not isinstance(directory, str) for directory in directories
    ):
        raise RecoveryError("Manifest attachments.directories is invalid.")
    for directory in directories:
        _validated_relative_path(directory)
    if directories != sorted(set(directories)):
        raise RecoveryError(
            "Manifest attachments.directories must be sorted and unique."
        )
    file_count = attachments.get("file_count")
    directory_count = attachments.get("directory_count")
    total_bytes = attachments.get("total_bytes")
    if (
        not isinstance(file_count, int)
        or isinstance(file_count, bool)
        or file_count != len(manifest_files)
        or not isinstance(directory_count, int)
        or isinstance(directory_count, bool)
        or directory_count != len(directories)
        or not isinstance(total_bytes, int)
        or isinstance(total_bytes, bool)
        or total_bytes < 0
    ):
        raise RecoveryError("Manifest attachment counts or total bytes are invalid.")
    file_metadata = normalized_file_metadata(
        manifest_files, "Manifest attachment"
    )
    if sum(item[0] for item in file_metadata.values()) != total_bytes:
        raise RecoveryError("Manifest attachment total_bytes disagrees with files.")
    if not isinstance(attachments.get("aggregate_sha256"), str) or not re.fullmatch(
        r"[0-9a-f]{64}", attachments["aggregate_sha256"]
    ):
        raise RecoveryError("Manifest attachment aggregate_sha256 is invalid.")
    consistency = manifest.get("consistency")
    if (
        not isinstance(consistency, dict)
        or consistency.get("atomic_cross_resource_snapshot") is not False
        or consistency.get("database_before_after_match") is not True
        or consistency.get("storage_before_after_match") is not True
        or consistency.get("quiesce_required") is not True
        or not isinstance(consistency.get("methods"), list)
        or not consistency["methods"]
        or any(not isinstance(method, str) for method in consistency["methods"])
    ):
        raise RecoveryError("Manifest consistency metadata is invalid.")
    contract = manifest.get("restore_contract")
    if (
        not isinstance(contract, dict)
        or contract.get("target_database_must_be_new") is not True
        or contract.get("target_storage_must_be_new_or_empty") is not True
        or contract.get("overwrite_allowed") is not False
        or contract.get("quiesce_required") is not True
    ):
        raise RecoveryError("Manifest restore_contract is invalid.")


def format_mtime_ns(mtime_ns: int) -> str:
    value = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(
        microseconds=mtime_ns // 1000
    )
    return value.isoformat().replace("+00:00", "Z")


def copy_file_with_digest(
    source: Path, destination: Path, *, expected_sha256: str | None = None
) -> dict[str, Any]:
    before = source.stat(follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise RecoveryError(f"Storage entry is not a regular file: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as reader, destination.open("wb") as writer:
        while True:
            chunk = reader.read(1024 * 1024)
            if not chunk:
                break
            writer.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    after = source.stat(follow_symlinks=False)
    if (
        before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
        or size != after.st_size
    ):
        raise RecoveryError(f"Storage file changed while it was being copied: {source}")
    source_digest = digest.hexdigest()
    destination_digest, destination_size = sha256_file(destination)
    if destination_digest != source_digest or destination_size != size:
        raise RecoveryError(f"Copied file digest mismatch: {source} -> {destination}")
    if expected_sha256 is not None and destination_digest != expected_sha256:
        raise RecoveryError(
            f"Attachment digest mismatch for {source}: expected {expected_sha256}, "
            f"got {destination_digest}"
        )
    os.chmod(destination, stat.S_IMODE(before.st_mode))
    os.utime(destination, ns=(before.st_atime_ns, before.st_mtime_ns))
    preserved = destination.stat(follow_symlinks=False)
    if (
        stat.S_IMODE(preserved.st_mode) != stat.S_IMODE(before.st_mode)
        or preserved.st_mtime_ns != before.st_mtime_ns
    ):
        raise RecoveryError(
            f"Unable to preserve file metadata while copying: {source}"
        )
    return {
        "size_bytes": size,
        "sha256": destination_digest,
        "modified_at": format_mtime_ns(before.st_mtime_ns),
        "mode": oct(stat.S_IMODE(before.st_mode)),
    }


def copy_storage_tree(
    source_root: Path,
    destination_root: Path,
    *,
    expected_files: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not source_root.is_dir() or is_symlink_or_junction(source_root):
        raise RecoveryError(f"Attachment storage directory not found: {source_root}")
    destination_root.mkdir(parents=True, exist_ok=True)
    expected_map: dict[str, dict[str, Any]] | None = None
    if expected_files is not None:
        expected_map = {}
        for item in expected_files:
            path = item.get("path")
            if not isinstance(path, str):
                raise RecoveryError("Manifest attachment entry has no string path.")
            _validated_relative_path(path)
            expected_map[path] = item
        if len(expected_map) != len(expected_files):
            raise RecoveryError("Manifest contains duplicate attachment paths.")
    directories: list[str] = []
    files: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for current, dirnames, filenames in os.walk(
        source_root, topdown=True, followlinks=False
    ):
        current_path = Path(current)
        dirnames.sort()
        filenames.sort()
        for name in list(dirnames):
            candidate = current_path / name
            if is_symlink_or_junction(candidate):
                raise RecoveryError(f"Symbolic links are not supported in storage: {candidate}")
            relative = _posix_relative(candidate, source_root)
            directories.append(relative)
            (destination_root / relative).mkdir(parents=True, exist_ok=True)
        for name in filenames:
            candidate = current_path / name
            if is_symlink_or_junction(candidate):
                raise RecoveryError(f"Symbolic links are not supported in storage: {candidate}")
            relative = _posix_relative(candidate, source_root)
            expected = expected_map.get(relative) if expected_map is not None else None
            if expected_map is not None and expected is None:
                raise RecoveryError(
                    f"Unexpected attachment not listed in manifest: {relative}"
                )
            metadata = copy_file_with_digest(
                candidate,
                destination_root / relative,
                expected_sha256=expected.get("sha256") if expected else None,
            )
            if expected is not None:
                if expected.get("size_bytes") != metadata["size_bytes"]:
                    raise RecoveryError(
                        f"Attachment size mismatch for {relative}: expected "
                        f"{expected.get('size_bytes')}, got {metadata['size_bytes']}"
                    )
                if expected.get("modified_at") != metadata["modified_at"]:
                    raise RecoveryError(
                        f"Attachment modified_at mismatch for {relative}: expected "
                        f"{expected.get('modified_at')}, got {metadata['modified_at']}"
                    )
                if expected.get("mode") != metadata["mode"]:
                    raise RecoveryError(
                        f"Attachment mode mismatch for {relative}: expected "
                        f"{expected.get('mode')}, got {metadata['mode']}"
                    )
            files.append({"path": relative, **metadata})
            seen_files.add(relative)
    if expected_map is not None:
        missing = sorted(set(expected_map) - seen_files)
        if missing:
            raise RecoveryError(
                "Manifest attachments are missing from storage: " + ", ".join(missing)
            )
    directories.sort()
    files.sort(key=lambda item: item["path"])
    return {"directories": directories, "files": files}


def scan_storage_tree(storage_root: Path) -> dict[str, Any]:
    if not storage_root.is_dir() or is_symlink_or_junction(storage_root):
        raise RecoveryError(f"Attachment storage directory not found: {storage_root}")
    directories: list[str] = []
    files: list[dict[str, Any]] = []
    for current, dirnames, filenames in os.walk(
        storage_root, topdown=True, followlinks=False
    ):
        current_path = Path(current)
        dirnames.sort()
        filenames.sort()
        for name in list(dirnames):
            candidate = current_path / name
            if is_symlink_or_junction(candidate):
                raise RecoveryError(f"Symbolic links are not supported in storage: {candidate}")
            directories.append(_posix_relative(candidate, storage_root))
        for name in filenames:
            candidate = current_path / name
            if is_symlink_or_junction(candidate):
                raise RecoveryError(f"Symbolic links are not supported in storage: {candidate}")
            metadata = candidate.stat(follow_symlinks=False)
            if not stat.S_ISREG(metadata.st_mode):
                raise RecoveryError(
                    f"Only regular files are supported in storage: {candidate}"
                )
            relative = _posix_relative(candidate, storage_root)
            digest, size = sha256_file(candidate)
            files.append(
                {
                    "path": relative,
                    "size_bytes": size,
                    "sha256": digest,
                    "modified_at": format_mtime_ns(metadata.st_mtime_ns),
                    "mode": oct(stat.S_IMODE(metadata.st_mode)),
                }
            )
    directories.sort()
    files.sort(key=lambda item: item["path"])
    return {"directories": directories, "files": files}


def attachment_aggregate(files: list[dict[str, Any]]) -> str:
    canonical = [
        {
            "path": item["path"],
            "size_bytes": item["size_bytes"],
            "sha256": item["sha256"],
        }
        for item in sorted(files, key=lambda entry: entry["path"])
    ]
    encoded = json.dumps(
        canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def ensure_empty_or_absent_directory(path: Path, label: str) -> None:
    if is_symlink_or_junction(path):
        raise RecoveryError(
            f"{label} must not be a symbolic link or junction: {path}"
        )
    if path.exists():
        if not path.is_dir():
            raise RecoveryError(f"{label} exists and is not a directory: {path}")
        if any(path.iterdir()):
            raise RecoveryError(f"{label} must be empty; refusing to overwrite: {path}")


def paths_overlap(first: Path, second: Path) -> bool:
    return first == second or first in second.parents or second in first.parents


def schema_matches(manifest: dict[str, Any], snapshot: dict[str, Any]) -> bool:
    source = manifest["source"]
    return (
        source.get("charset") == snapshot.get("charset")
        and source.get("collation") == snapshot.get("collation")
        and source.get("schema_objects") == snapshot.get("schema_objects")
        and source.get("table_row_counts") == snapshot.get("table_row_counts")
        and source.get("alembic_revisions") == snapshot.get("alembic_revisions")
        and source.get("artifact_objects") == snapshot.get("artifact_objects")
        and source.get("table_checksums") == snapshot.get("table_checksums")
    )


def backup(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    started_utc = datetime.now(UTC)
    env_file = Path(args.env_file).expanduser().resolve(strict=False)
    values = parse_env_file(env_file)
    credentials = parse_database_credentials(values)
    storage_dir = source_storage_dir(values, env_file)
    if not storage_dir.is_dir() or is_symlink_or_junction(storage_dir):
        raise RecoveryError(f"Source storage directory not found: {storage_dir}")
    backup_dir = resolve_local_path(
        args.backup_dir,
        base=Path.cwd(),
        label="Backup directory",
    )
    ensure_empty_or_absent_directory(backup_dir, "Backup directory")
    if paths_overlap(backup_dir, storage_dir):
        raise RecoveryError(
            "Backup directory and source storage directory must be independent paths."
        )
    transport = resolve_mysql_transport(args, credentials)
    git_info = git_metadata()
    connection = connect_mysql(credentials, database=credentials.database)
    try:
        before_snapshot, revisions = database_snapshot(connection, credentials.database)
    finally:
        connection.close()
    alembic_info = run_alembic_current(
        mysql_url(credentials), timeout_seconds=max(args.timeout_seconds, 60)
    )
    backup_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(
        tempfile.mkdtemp(prefix=f".{backup_dir.name}.tmp-", dir=backup_dir.parent)
    )
    try:
        dump_path = staging_dir / "database.sql"
        dump_version = transport.dump(
            output_file=dump_path, timeout_seconds=args.timeout_seconds
        )
        dump_sha256, dump_size = sha256_file(dump_path)
        if not file_contains_bytes(dump_path, b"CREATE TABLE"):
            raise RecoveryError("Database dump does not contain table definitions.")
        storage_info = copy_storage_tree(storage_dir, staging_dir / "storage")
        aggregate = attachment_aggregate(storage_info["files"])
        connection = connect_mysql(credentials, database=credentials.database)
        try:
            after_snapshot, after_revisions = database_snapshot(
                connection, credentials.database
            )
        finally:
            connection.close()
        if before_snapshot != after_snapshot or revisions != after_revisions:
            raise RecoveryError(
                "Database schema, row counts, table checksums, artifact references, "
                "or migration revision changed during backup; pause application "
                "writes and retry."
            )
        source_storage_after = scan_storage_tree(storage_dir)
        storage_before_meta = normalized_file_metadata(
            storage_info["files"], "Attachment storage snapshot"
        )
        storage_after_meta = normalized_file_metadata(
            source_storage_after["files"], "Attachment storage rescan"
        )
        storage_change = attachment_reference_mismatch(
            storage_before_meta, storage_after_meta
        )
        if (
            storage_info["directories"] != source_storage_after["directories"]
            or storage_change is not None
        ):
            raise RecoveryError(
                "Attachment storage changed during backup "
                f"({storage_change or 'directory set changed'}); pause application "
                "writes and retry."
            )
        storage_map = normalized_attachments(
            storage_info["files"], "Attachment storage"
        )
        artifact_map = normalized_attachments(
            before_snapshot["artifact_objects"], "Database artifact references"
        )
        mismatch = attachment_reference_mismatch(artifact_map, storage_map)
        if mismatch is not None:
            raise RecoveryError(
                "Attachment storage does not match database artifact references: "
                + mismatch
            )
        completed_utc = datetime.now(UTC)
        elapsed = time.perf_counter() - started
        manifest = {
            "format_version": FORMAT_VERSION,
            "backup_id": f"{started_utc:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:8]}",
            "created_at": completed_utc.isoformat().replace("+00:00", "Z"),
            "started_at": started_utc.isoformat().replace("+00:00", "Z"),
            "created_at_local": datetime.now().astimezone().isoformat(),
            "backup_elapsed_seconds": round(elapsed, 3),
            "tool": {
                "name": "easyhub_recovery",
                "version": TOOL_VERSION,
            },
            "source": {
                "database": credentials.database,
                "host": credentials.host,
                "port": credentials.port,
                "user": credentials.user,
                "mysql_client_transport": transport.mode,
                "docker_container": transport.container,
                "docker_client_host": (
                    transport.client_host if transport.mode == "docker" else None
                ),
                "docker_client_port": (
                    transport.client_port if transport.mode == "docker" else None
                ),
                **before_snapshot,
                "alembic_current": alembic_info["output"],
                "alembic_current_stderr": alembic_info["stderr"],
                "alembic_revisions": revisions,
                "table_row_counts": before_snapshot["table_row_counts"],
                "storage_dir": str(storage_dir),
            },
            "git": git_info,
            "database_dump": {
                "path": "database.sql",
                "size_bytes": dump_size,
                "sha256": dump_sha256,
                "mysqldump_version": dump_version,
            },
            "attachments": {
                "root": "storage",
                "directory_count": len(storage_info["directories"]),
                "file_count": len(storage_info["files"]),
                "total_bytes": sum(item["size_bytes"] for item in storage_info["files"]),
                "aggregate_sha256": aggregate,
                **storage_info,
            },
            "consistency": {
                "atomic_cross_resource_snapshot": False,
                "database_before_after_match": True,
                "storage_before_after_match": True,
                "methods": [
                    "schema objects, row counts, CHECKSUM TABLE values, and migration revision before/after",
                    "artifact object_ref/sha256/size_bytes against storage files",
                    "attachment tree metadata and SHA-256 rescan before/after copy",
                ],
                "quiesce_required": True,
            },
            "restore_contract": {
                "target_database_must_be_new": True,
                "target_storage_must_be_new_or_empty": True,
                "overwrite_allowed": False,
                "quiesce_required": True,
            },
            "limitations": [
                "Logical point-in-time backup; binlog/PITR is not included.",
                "No offsite replication or backup retention is performed.",
                "Redis cache, logs, process state, and environment secrets are excluded.",
                "Application writes must be paused for a cross-resource consistent snapshot.",
                "Before/after checks detect writes that remain visible, but do not provide an atomic cross-resource snapshot or transaction log.",
            ],
        }
        (staging_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        if backup_dir.exists():
            backup_dir.rmdir()
        os.rename(staging_dir, backup_dir)
    except BaseException as exc:
        cleanup_errors: list[str] = []
        if staging_dir.exists():
            try:
                shutil.rmtree(staging_dir)
            except OSError as cleanup_exc:
                cleanup_errors.append(
                    f"remove staging directory {staging_dir}: {cleanup_exc}"
                )
        if cleanup_errors:
            raise RecoveryError(
                f"Backup failed ({type(exc).__name__}: {exc}) and cleanup was "
                f"incomplete: {'; '.join(cleanup_errors)}"
            ) from exc
        raise
    manifest_path = backup_dir / "manifest.json"
    manifest_sha256, manifest_size = sha256_file(manifest_path)
    result = {
        "status": "ok",
        "backup_dir": str(backup_dir),
        "manifest": str(manifest_path),
        "manifest_sha256": manifest_sha256,
        "manifest_size_bytes": manifest_size,
        "backup_id": manifest["backup_id"],
        "database_dump_sha256": manifest["database_dump"]["sha256"],
        "attachment_count": manifest["attachments"]["file_count"],
        "attachment_directory_count": manifest["attachments"]["directory_count"],
        "attachments_aggregate_sha256": manifest["attachments"]["aggregate_sha256"],
        "table_checksum_count": len(manifest["source"]["table_checksums"]),
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def verify_backup(backup_dir: Path) -> tuple[dict[str, Any], dict[str, Any], str]:
    if not backup_dir.is_dir() or is_symlink_or_junction(backup_dir):
        raise RecoveryError(f"Backup directory not found: {backup_dir}")
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file() or is_symlink_or_junction(manifest_path):
        raise RecoveryError(f"Manifest not found: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RecoveryError(f"Manifest is not valid JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise RecoveryError("Manifest root must be an object.")
    validate_manifest_contract(manifest)
    source = manifest["source"]
    expected_entries = {"manifest.json", "database.sql", "storage"}
    actual_entries = {item.name for item in backup_dir.iterdir()}
    if actual_entries != expected_entries:
        raise RecoveryError(
            f"Backup directory entries differ from contract: {sorted(actual_entries)}"
        )
    dump_info = manifest["database_dump"]
    dump_path = backup_dir / "database.sql"
    if not dump_path.is_file() or is_symlink_or_junction(dump_path):
        raise RecoveryError("Database dump must be a regular, non-symlink file.")
    dump_sha256, dump_size = sha256_file(dump_path)
    if dump_sha256 != dump_info.get("sha256") or dump_size != dump_info.get("size_bytes"):
        raise RecoveryError("Database dump size or SHA-256 does not match manifest.")
    attachments = manifest["attachments"]
    manifest_files = attachments["files"]
    actual_storage = scan_storage_tree(backup_dir / "storage")
    actual_metadata = normalized_file_metadata(
        actual_storage["files"], "Backup storage"
    )
    expected_metadata = normalized_file_metadata(
        manifest_files, "Manifest attachment"
    )
    metadata_mismatch = attachment_reference_mismatch(
        expected_metadata, actual_metadata
    )
    if metadata_mismatch is not None:
        raise RecoveryError(
            "Backup storage files do not match manifest entries: "
            + metadata_mismatch
        )
    actual_by_path = normalized_attachments(
        actual_storage["files"], "Backup storage"
    )
    expected_by_path = normalized_attachments(
        manifest_files, "Manifest attachment"
    )
    mismatch = attachment_reference_mismatch(expected_by_path, actual_by_path)
    if mismatch is not None:
        raise RecoveryError(
            "Backup storage files do not match manifest entries: " + mismatch
        )
    if actual_storage["directories"] != attachments.get("directories"):
        raise RecoveryError("Backup storage directories do not match manifest.")
    if len(actual_storage["directories"]) != attachments.get("directory_count"):
        raise RecoveryError("Attachment directory count does not match manifest.")
    actual_total_bytes = sum(
        item["size_bytes"] for item in actual_storage["files"]
    )
    if actual_total_bytes != attachments.get("total_bytes"):
        raise RecoveryError("Attachment total bytes do not match manifest.")
    if attachment_aggregate(actual_storage["files"]) != attachments.get(
        "aggregate_sha256"
    ):
        raise RecoveryError("Attachment aggregate SHA-256 does not match manifest.")
    if len(actual_storage["files"]) != attachments.get("file_count"):
        raise RecoveryError("Attachment file count does not match manifest.")
    artifact_objects = source.get("artifact_objects")
    if not isinstance(artifact_objects, list):
        raise RecoveryError(
            "Manifest source.artifact_objects must be a list of database references."
        )
    artifact_by_path = normalized_attachments(
        artifact_objects, "Manifest database artifact"
    )
    mismatch = attachment_reference_mismatch(expected_by_path, artifact_by_path)
    if mismatch is not None:
        raise RecoveryError(
            "Manifest database artifact references do not match attachments: "
            + mismatch
        )
    manifest_sha256, _ = sha256_file(manifest_path)
    verified = {
        "dump_sha256": dump_sha256,
        "dump_size_bytes": dump_size,
        "attachment_count": len(actual_storage["files"]),
        "attachment_directory_count": len(actual_storage["directories"]),
        "attachment_total_bytes": actual_total_bytes,
        "attachments_aggregate_sha256": attachment_aggregate(
            actual_storage["files"]
        ),
        "attachment_metadata_match": True,
        "database_attachments_match": True,
        "manifest_sha256": manifest_sha256,
    }
    return manifest, verified, manifest_sha256


def restore(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    backup_dir = resolve_local_path(
        args.backup_dir,
        base=Path.cwd(),
        label="Backup directory",
    )
    manifest, backup_verified, _ = verify_backup(backup_dir)
    env_file = Path(args.env_file).expanduser().resolve(strict=False)
    values = parse_env_file(env_file)
    credentials = parse_database_credentials(
        values, database_override=args.target_database
    )
    target_database = credentials.database
    if target_database in SYSTEM_DATABASES:
        raise RecoveryError(f"Refusing to restore into system database: {target_database}")
    if target_database == manifest["source"]["database"]:
        raise RecoveryError(
            "Target database equals the manifest source database; refusing overwrite."
        )
    target_storage = resolve_local_path(
        args.target_storage_dir,
        base=Path.cwd(),
        label="Target storage directory",
    )
    ensure_empty_or_absent_directory(target_storage, "Target storage directory")
    if paths_overlap(target_storage, backup_dir):
        raise RecoveryError(
            "Target storage directory must be independent from the backup directory."
        )
    manifest_source_storage = manifest["source"].get("storage_dir")
    if manifest_source_storage and paths_overlap(
        target_storage, Path(manifest_source_storage).resolve(strict=False)
    ):
        raise RecoveryError(
            "Target storage directory must be independent from the source storage directory."
        )
    transport = resolve_mysql_transport(args, credentials)
    admin_connection = connect_mysql(credentials)
    try:
        with admin_connection.cursor() as cursor:
            cursor.execute(
                "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s",
                (target_database,),
            )
            if cursor.fetchone() is not None:
                raise RecoveryError(
                    f"Target database already exists; refusing overwrite: {target_database}"
                )
    finally:
        admin_connection.close()
    source_charset = manifest["source"].get("charset")
    source_collation = manifest["source"].get("collation")
    validate_identifier(source_charset, "charset")
    validate_identifier(source_collation, "collation")
    target_storage_had_empty_directory = target_storage.exists()
    target_storage.parent.mkdir(parents=True, exist_ok=True)
    storage_staging = Path(
        tempfile.mkdtemp(
            prefix=f".{target_storage.name}.restore-", dir=target_storage.parent
        )
    )
    database_created = False
    storage_published = False
    try:
        restored_files = copy_storage_tree(
            backup_dir / "storage",
            storage_staging,
            expected_files=manifest["attachments"]["files"],
        )
        if restored_files["directories"] != manifest["attachments"]["directories"]:
            raise RecoveryError("Restored storage directories do not match manifest.")
        if (
            attachment_aggregate(restored_files["files"])
            != manifest["attachments"]["aggregate_sha256"]
        ):
            raise RecoveryError("Restored attachment aggregate SHA-256 mismatch.")
        admin_connection = connect_mysql(credentials)
        try:
            with admin_connection.cursor() as cursor:
                cursor.execute(
                    f"CREATE DATABASE {quote_identifier(target_database)} "
                    f"CHARACTER SET {source_charset} "
                    f"COLLATE {source_collation}"
                )
                database_created = True
        finally:
            admin_connection.close()
        transport.restore(
            input_file=backup_dir / "database.sql",
            timeout_seconds=args.timeout_seconds,
        )
        target_connection = connect_mysql(credentials, database=target_database)
        try:
            target_snapshot, target_revisions = database_snapshot(
                target_connection, target_database
            )
        finally:
            target_connection.close()
        schema_ok = schema_matches(manifest, target_snapshot)
        if not schema_ok:
            raise RecoveryError(
                "Restored schema objects, table row counts, charset, Alembic "
                "revisions, table checksums, or artifact references do not "
                "match manifest."
            )
        alembic_info = run_alembic_current(
            mysql_url(credentials),
            timeout_seconds=max(args.timeout_seconds, 60),
        )
        if target_revisions != manifest["source"].get("alembic_revisions"):
            raise RecoveryError("Restored Alembic revisions do not match manifest.")
        if target_storage.exists():
            target_storage.rmdir()
        os.rename(storage_staging, target_storage)
        storage_published = True
        final_storage = scan_storage_tree(target_storage)
        final_metadata = normalized_file_metadata(
            final_storage["files"], "Restored attachment storage"
        )
        expected_metadata = normalized_file_metadata(
            manifest["attachments"]["files"], "Manifest attachment"
        )
        metadata_mismatch = attachment_reference_mismatch(
            expected_metadata, final_metadata
        )
        if metadata_mismatch is not None:
            raise RecoveryError(
                "Final restored attachment metadata does not match manifest: "
                + metadata_mismatch
            )
        final_by_path = normalized_attachments(
            final_storage["files"], "Restored attachment storage"
        )
        expected_by_path = normalized_attachments(
            manifest["attachments"]["files"], "Manifest attachment"
        )
        mismatch = attachment_reference_mismatch(expected_by_path, final_by_path)
        if mismatch is not None:
            raise RecoveryError(
                "Final restored attachment hashes do not match manifest: " + mismatch
            )
        target_artifact_map = normalized_attachments(
            target_snapshot["artifact_objects"], "Restored database artifacts"
        )
        mismatch = attachment_reference_mismatch(
            target_artifact_map, final_by_path
        )
        if mismatch is not None:
            raise RecoveryError(
                "Restored database artifact references do not match storage: "
                + mismatch
            )
    except BaseException as exc:
        cleanup_errors: list[str] = []
        if storage_staging.exists():
            try:
                shutil.rmtree(storage_staging)
            except OSError as cleanup_exc:
                cleanup_errors.append(
                    f"remove staging directory {storage_staging}: {cleanup_exc}"
                )
        if storage_published and target_storage.exists():
            try:
                shutil.rmtree(target_storage)
            except OSError as cleanup_exc:
                cleanup_errors.append(
                    f"remove restored directory {target_storage}: {cleanup_exc}"
                )
        if target_storage_had_empty_directory and not target_storage.exists():
            try:
                target_storage.mkdir(parents=True, exist_ok=False)
            except OSError as cleanup_exc:
                cleanup_errors.append(
                    f"restore empty target directory {target_storage}: {cleanup_exc}"
                )
        if database_created:
            cleanup_connection = None
            try:
                cleanup_connection = connect_mysql(credentials)
                with cleanup_connection.cursor() as cursor:
                    cursor.execute(
                        f"DROP DATABASE IF EXISTS {quote_identifier(target_database)}"
                    )
            except (RecoveryError, pymysql.MySQLError, OSError) as cleanup_exc:
                cleanup_errors.append(
                    f"drop database {target_database}: {cleanup_exc}"
                )
            finally:
                if cleanup_connection is not None:
                    try:
                        cleanup_connection.close()
                    except (pymysql.MySQLError, OSError) as cleanup_exc:
                        cleanup_errors.append(
                            f"close cleanup connection: {cleanup_exc}"
                        )
        if cleanup_errors:
            raise RecoveryError(
                f"Restore failed ({type(exc).__name__}: {exc}) and cleanup was "
                f"incomplete: {'; '.join(cleanup_errors)}"
            ) from exc
        raise
    result = {
        "status": "ok",
        "target": {
            "database": target_database,
            "storage_dir": str(target_storage),
            "charset": target_snapshot["charset"],
            "collation": target_snapshot["collation"],
            "alembic_current": alembic_info["output"],
            "alembic_revisions": target_revisions,
            "table_row_counts": target_snapshot["table_row_counts"],
        },
        "backup": {
            "backup_dir": str(backup_dir),
            "backup_id": manifest["backup_id"],
            "created_at": manifest["created_at"],
            "git_head": manifest["git"]["head"],
            "git_dirty": manifest["git"]["dirty"],
            **backup_verified,
        },
        "verification": {
            "manifest_verified": True,
            "dump_sha256_match": True,
            "attachment_hashes_match": True,
            "attachment_metadata_match": True,
            "attachment_count": len(final_storage["files"]),
            "attachment_directory_count": len(final_storage["directories"]),
            "attachment_total_bytes": sum(
                item["size_bytes"] for item in final_storage["files"]
            ),
            "schema_objects_match": True,
            "table_row_counts_match": True,
            "table_checksums_match": True,
            "alembic_revision_match": True,
            "database_attachments_match": True,
        },
        "elapsed_seconds": round(time.perf_counter() - started, 3),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def add_mysql_transport_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--mysql-bin", help="Directory containing mysql and mysqldump.")
    parser.add_argument("--docker-container", help="Container containing MySQL client tools.")
    parser.add_argument(
        "--docker-via-wsl",
        action="store_true",
        help="Run docker through wsl.exe -e docker on Windows.",
    )
    parser.add_argument(
        "--docker-mysql-host",
        help="MySQL host as seen inside the Docker client container.",
    )
    parser.add_argument(
        "--docker-mysql-port",
        type=int,
        default=0,
        help="MySQL port as seen inside the Docker client container.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=3600,
        help="Timeout for dump, restore, and Alembic commands.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    backup_parser = subparsers.add_parser("backup", help="Create a verified backup.")
    backup_parser.add_argument("--env-file", required=True)
    backup_parser.add_argument("--backup-dir", required=True)
    add_mysql_transport_arguments(backup_parser)
    restore_parser = subparsers.add_parser(
        "restore", help="Restore a backup into a new database and empty directory."
    )
    restore_parser.add_argument("--backup-dir", required=True)
    restore_parser.add_argument("--env-file", required=True)
    restore_parser.add_argument("--target-database", required=True)
    restore_parser.add_argument("--target-storage-dir", required=True)
    add_mysql_transport_arguments(restore_parser)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.command == "backup":
            return backup(args)
        if args.command == "restore":
            return restore(args)
        parser.error(f"Unknown command: {args.command}")
    except RecoveryError as exc:
        print(f"EasyHub recovery error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("EasyHub recovery interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
