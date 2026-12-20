"""Runtime configuration for the Easy Hub backend.

The defaults target a local pilot with SQLite. Every value can be overridden
through EASYHUB_* environment variables so the same code can run behind the
corporate gateway in a later phase.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    db_url: str = ""
    storage_dir: Path = field(default_factory=lambda: BASE_DIR / "var" / "storage")
    environment: str = "development"
    dev_mode: bool = True
    demo_login_code: str | None = None
    time_zone: str = "Asia/Shanghai"
    cookie_name: str = "easyhub_session"
    cookie_secure: bool = False
    session_ttl_hours: int = 12
    download_ttl_seconds: int = 300
    preview_ttl_seconds: int = 600
    delegation_token_ttl_seconds: int = 3600
    idempotency_ttl_hours: int = 24
    max_upload_bytes: int = 10 * 1024 * 1024
    max_json_bytes: int = 1024 * 1024
    allowed_extensions: tuple[str, ...] = (
        ".zip",
        ".md",
        ".txt",
        ".json",
        ".py",
        ".js",
        ".yml",
        ".yaml",
    )
    low_sample_threshold: int = 5
    audience_inheritance_policy: str = "strict"
    score_rule_version: str = "v1"
    # BASIC: extension/size/non-empty/sha256 only (never claim content scan).
    # CONTENT: require a real content scanner; unverified uploads stay unlisted.
    file_check_level: str = "BASIC"
    file_check_policy_revision: int = 1
    cors_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    )
    seed_on_start: bool = True
    auto_create: bool = True
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_recycle: int = 1800
    rate_limit_enabled: bool = False
    rate_limit_login_per_minute: int = 30
    rate_limit_write_per_minute: int = 240
    rate_limit_read_per_minute: int = 1200
    log_requests: bool = False
    allow_sqlite_production: bool = False
    cache_ttl_seconds: int = 15
    statistics_cache_ttl_seconds: int = 300
    cache_max_entries: int = 500
    cache_namespace: str = "easyhub"
    redis_url: str | None = None
    redis_timeout: float = 0.5
    threadpool_tokens: int = 100

    @property
    def resolved_db_url(self) -> str:
        if self.db_url:
            return self.db_url
        return f"sqlite:///{(BASE_DIR / 'var' / 'easyhub.db').as_posix()}"

    @property
    def production(self) -> bool:
        return self.environment.strip().lower() in {"production", "prod"}

    def validate(self) -> None:
        """Fail fast on configurations that are unsafe in production."""
        if not self.production:
            return
        problems: list[str] = []
        if self.dev_mode:
            problems.append("EASYHUB_DEV_MODE must be false in production")
        if not self.cookie_secure:
            problems.append("EASYHUB_COOKIE_SECURE must be true in production")
        if self.resolved_db_url.startswith("sqlite") and not self.allow_sqlite_production:
            problems.append(
                "SQLite is not supported for 200+ concurrent production writes; "
                "set a PostgreSQL EASYHUB_DB_URL (or EASYHUB_ALLOW_SQLITE_PRODUCTION=true for a read-only pilot)"
            )
        if self.seed_on_start:
            problems.append("EASYHUB_SEED_ON_START must be false in production")
        if self.auto_create:
            problems.append(
                "EASYHUB_AUTO_CREATE must be false in production; run alembic upgrade head"
            )
        if "*" in self.cors_origins:
            problems.append("wildcard CORS is not allowed in production")
        if not self.time_zone.strip():
            problems.append("EASYHUB_TIME_ZONE must be set")
        if self.file_check_level.strip().upper() != "CONTENT":
            problems.append(
                "EASYHUB_FILE_CHECK_LEVEL must be CONTENT in production; "
                "BASIC only performs format checks and cannot release production artifacts"
            )
        if problems:
            raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))

    @classmethod
    def from_env(cls) -> "Settings":
        allowed = os.environ.get("EASYHUB_ALLOWED_EXTENSIONS")
        extensions = (
            tuple(item.strip().lower() for item in allowed.split(",") if item.strip())
            if allowed
            else cls.__dataclass_fields__["allowed_extensions"].default
        )
        origins = os.environ.get("EASYHUB_CORS_ORIGINS")
        cors = (
            tuple(item.strip() for item in origins.split(",") if item.strip())
            if origins
            else cls.__dataclass_fields__["cors_origins"].default
        )
        storage = os.environ.get("EASYHUB_STORAGE_DIR")
        environment = os.environ.get("EASYHUB_ENV", "development")
        production = environment.strip().lower() in {"production", "prod"}
        return cls(
            db_url=os.environ.get("EASYHUB_DB_URL", ""),
            storage_dir=Path(storage) if storage else BASE_DIR / "var" / "storage",
            environment=environment,
            dev_mode=_bool("EASYHUB_DEV_MODE", not production),
            demo_login_code=os.getenv("EASYHUB_DEMO_LOGIN_CODE") or None,
            time_zone=os.environ.get("EASYHUB_TIME_ZONE", "Asia/Shanghai"),
            cookie_name=os.environ.get("EASYHUB_COOKIE_NAME", "easyhub_session"),
            cookie_secure=_bool("EASYHUB_COOKIE_SECURE", production),
            session_ttl_hours=_int("EASYHUB_SESSION_TTL_HOURS", 12),
            download_ttl_seconds=_int("EASYHUB_DOWNLOAD_TTL_SECONDS", 300),
            preview_ttl_seconds=_int("EASYHUB_PREVIEW_TTL_SECONDS", 600),
            delegation_token_ttl_seconds=_int(
                "EASYHUB_DELEGATION_TOKEN_TTL_SECONDS", 3600
            ),
            idempotency_ttl_hours=_int("EASYHUB_IDEMPOTENCY_TTL_HOURS", 24),
            max_upload_bytes=_int("EASYHUB_MAX_UPLOAD_BYTES", 10 * 1024 * 1024),
            max_json_bytes=_int("EASYHUB_MAX_JSON_BYTES", 1024 * 1024),
            allowed_extensions=extensions,
            low_sample_threshold=_int("EASYHUB_LOW_SAMPLE_THRESHOLD", 5),
            audience_inheritance_policy=os.environ.get(
                "EASYHUB_AUDIENCE_INHERITANCE_POLICY", "strict"
            ).strip().lower() or "strict",
            score_rule_version=os.environ.get("EASYHUB_SCORE_RULE_VERSION", "v1"),
            file_check_level=os.environ.get("EASYHUB_FILE_CHECK_LEVEL", "BASIC").strip().upper() or "BASIC",
            file_check_policy_revision=_int("EASYHUB_FILE_CHECK_POLICY_REVISION", 1),
            cors_origins=cors,
            seed_on_start=_bool("EASYHUB_SEED_ON_START", not production),
            auto_create=_bool("EASYHUB_AUTO_CREATE", not production),
            db_pool_size=_int("EASYHUB_DB_POOL_SIZE", 10),
            db_max_overflow=_int("EASYHUB_DB_MAX_OVERFLOW", 20),
            db_pool_recycle=_int("EASYHUB_DB_POOL_RECYCLE", 1800),
            rate_limit_enabled=_bool("EASYHUB_RATE_LIMIT_ENABLED", production),
            rate_limit_login_per_minute=_int("EASYHUB_RATE_LIMIT_LOGIN_PER_MINUTE", 30),
            rate_limit_write_per_minute=_int("EASYHUB_RATE_LIMIT_WRITE_PER_MINUTE", 240),
            rate_limit_read_per_minute=_int("EASYHUB_RATE_LIMIT_READ_PER_MINUTE", 1200),
            log_requests=_bool("EASYHUB_LOG_REQUESTS", production),
            allow_sqlite_production=_bool("EASYHUB_ALLOW_SQLITE_PRODUCTION", False),
            cache_ttl_seconds=_int("EASYHUB_CACHE_TTL_SECONDS", 15),
            statistics_cache_ttl_seconds=_int(
                "EASYHUB_STATISTICS_CACHE_TTL_SECONDS", 300
            ),
            cache_max_entries=_int("EASYHUB_CACHE_MAX_ENTRIES", 500),
            cache_namespace=os.getenv("EASYHUB_CACHE_NAMESPACE", "easyhub"),
            redis_url=os.getenv("EASYHUB_REDIS_URL") or None,
            redis_timeout=float(os.getenv("EASYHUB_REDIS_TIMEOUT", "0.5")),
            threadpool_tokens=_int("EASYHUB_THREADPOOL_TOKENS", 100),
        )
