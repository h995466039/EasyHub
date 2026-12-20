"""Real MySQL 8 migration/backfill and API smoke verification.

Runs only when ``EASYHUB_TEST_MYSQL_URL`` points at a disposable MySQL database
whose name ends in ``_test``. The test is destructive to that database's schema.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.main import create_app
from app.models import AppRequestLog, Application, ApplicationGrant, Role, ToolVersion
from app.seed import seed_all

MYSQL_URL = os.environ.get("EASYHUB_TEST_MYSQL_URL", "")
pytestmark = pytest.mark.skipif(
    not MYSQL_URL,
    reason="set EASYHUB_TEST_MYSQL_URL to a disposable MySQL database ending in _test",
)


def _assert_test_database(url: str) -> None:
    database = make_url(url).database or ""
    if not database.endswith("_test"):
        pytest.fail("EASYHUB_TEST_MYSQL_URL must point to a disposable *_test database")
    if not url.startswith("mysql"):
        pytest.fail("EASYHUB_TEST_MYSQL_URL must be a MySQL URL")


def _reset_schema(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        tables = conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = DATABASE()"
            )
        ).scalars().all()
        for table in tables:
            conn.execute(text(f"DROP TABLE IF EXISTS `{table}`"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))
    engine.dispose()


def _seed_legacy_rows(engine, stamp: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organizations (id, display_name, time_zone, created_at) "
                "VALUES ('org_legacy', 'Legacy Org', 'Asia/Shanghai', :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO roles (id, org_id, code, display_name, normalized_name, status, "
                "revision, permission_keys, template_keys, created_at, updated_at) VALUES "
                "('r_legacy', 'org_legacy', 'LEGACY', '旧角色', '旧角色', 'ACTIVE', 1, "
                "'[\"tools.read\"]', '[\"personal\"]', :stamp, :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO tools (id, org_id, kind, name, summary, instructions, domain_id, "
                "tags, icon_key, creator_id, origin_dept_id, owner_dept_id, maintainer_id, "
                "status, current_version_id, audience_mode, audience_department_ids, revision, "
                "created_at, updated_at) VALUES "
                "('t_legacy', 'org_legacy', 'SCRIPT', '旧脚本', '旧用途', '旧说明', 'domain_x', "
                "'[\"旧标签\"]', 'terminal', 'p_legacy', 'dep_legacy', 'dep_legacy', 'p_legacy', "
                "'DRAFT', NULL, 'OWNER_ONLY', '[]', 1, :stamp, :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO tool_versions (id, tool_id, semver, change_note, source_type, "
                "artifact_id, https_url, manifest, state, draft_step, audience_mode, "
                "audience_department_ids, submitted_by_id, submitted_at, published_at, "
                "returned_reason, revision, created_at, updated_at) VALUES "
                "('v_legacy', 't_legacy', '1.0.0', '', 'URL', NULL, NULL, '{}', 'DRAFT', "
                "'source', 'OWNER_ONLY', '[]', NULL, NULL, NULL, NULL, 1, :stamp, :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO artifacts (id, org_id, filename, size_bytes, sha256, object_ref, "
                "check_state, check_reason, uploaded_by_id, created_at) VALUES "
                "('art_legacy', 'org_legacy', 'legacy.txt', 3, :sha, 'artifacts/legacy.bin', "
                "'PASSED', NULL, 'p_legacy', :stamp)"
            ),
            {"sha": "a" * 64, "stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO app_request_logs (id, org_id, app_id, method, path, status_code, "
                "success, duration_ms, person_id, created_at) VALUES "
                "('arl_legacy', 'org_legacy', 'app_legacy', 'GET', '/api/v1/tools', 200, 1, 12, NULL, :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO transfers (id, org_id, tool_id, from_dept_id, to_dept_id, "
                "from_maintainer_id, to_maintainer_id, audience_mode, audience_department_ids, "
                "reason, state, created_by_id, sender_confirmed_at, receiver_confirmed_at, "
                "effective_at, revision, created_at) VALUES "
                "('tr_legacy', 'org_legacy', 't_legacy', 'dep_legacy', 'dep_legacy', "
                "'p_legacy', 'p_other', 'OWNER_ONLY', '[]', '', 'RETURNED', 'p_legacy', "
                "NULL, NULL, NULL, 1, :stamp)"
            ),
            {"stamp": stamp},
        )


def _assert_backfilled(url: str) -> None:
    engine = create_engine(url)
    try:
        insp = inspect(engine)
        assert "management_name" in {c["name"] for c in insp.get_columns("roles")}
        assert "revision" in {c["name"] for c in insp.get_columns("applications")}
        with engine.connect() as conn:
            role = conn.execute(
                text("SELECT management_name FROM roles WHERE id='r_legacy'")
            ).one()
            assert role[0] == "LEGACY"
            version = conn.execute(
                text(
                    "SELECT kind, name, summary, instructions, domain_id, tags, icon_key, "
                    "audience_revision FROM tool_versions WHERE id='v_legacy'"
                )
            ).mappings().one()
            assert version["kind"] == "SCRIPT"
            assert version["name"] == "旧脚本"
            assert version["summary"] == "旧用途"
            assert version["instructions"] == "旧说明"
            assert version["domain_id"] == "domain_x"
            tags = version["tags"]
            if isinstance(tags, str):
                tags = json.loads(tags)
            assert tags == ["旧标签"]
            assert version["icon_key"] == "terminal"
            assert version["audience_revision"] == 1
            artifact = conn.execute(
                text(
                    "SELECT check_level, policy_revision, checked_at FROM artifacts "
                    "WHERE id='art_legacy'"
                )
            ).mappings().one()
            assert artifact["check_level"] == "BASIC"
            assert artifact["policy_revision"] == 1
            assert artifact["checked_at"] is None
            channel = conn.execute(
                text("SELECT channel FROM app_request_logs WHERE id='arl_legacy'")
            ).scalar_one()
            assert channel == "REST"
            returned = conn.execute(
                text(
                    "SELECT returned_reason, returned_by_id, returned_at FROM transfers "
                    "WHERE id='tr_legacy'"
                )
            ).mappings().one()
            assert returned["returned_reason"] is None
            assert returned["returned_by_id"] is None
            assert returned["returned_at"] is None
    finally:
        engine.dispose()


def test_mysql_migration_backfill_downgrade_seed_and_api_smoke(tmp_path, monkeypatch):
    _assert_test_database(MYSQL_URL)
    monkeypatch.setenv("EASYHUB_DB_URL", MYSQL_URL)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    engine = create_engine(MYSQL_URL)
    _reset_schema(engine)

    command.upgrade(cfg, "c3d9a1f2b8e4")
    _seed_legacy_rows(engine, "2026-01-01 00:00:00")
    command.upgrade(cfg, "head")
    _assert_backfilled(MYSQL_URL)

    command.downgrade(cfg, "c3d9a1f2b8e4")
    old_insp = inspect(engine)
    assert "revision" not in {c["name"] for c in old_insp.get_columns("applications")}
    assert "channel" not in {c["name"] for c in old_insp.get_columns("app_request_logs")}
    assert "management_name" not in {c["name"] for c in old_insp.get_columns("roles")}
    command.upgrade(cfg, "head")
    _assert_backfilled(MYSQL_URL)

    # Fresh schema for full seed and runtime API smoke.
    _reset_schema(engine)
    command.upgrade(cfg, "head")
    settings = Settings(
        db_url=MYSQL_URL,
        storage_dir=tmp_path / "storage",
        dev_mode=True,
        seed_on_start=False,
        auto_create=False,
    )
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    db = session_factory()
    try:
        assert seed_all(db, settings) is True
        assert db.get(Role, "r_platform").management_name
        version = db.get(ToolVersion, "v_pending")
        assert version and version.name == "报表自动推送" and version.kind == "SCRIPT"
        application = db.get(Application, "app_1")
        assert application and application.revision == 1
        assert db.get(ApplicationGrant, "ag_1").revision == 1
        db.add(
            AppRequestLog(
                org_id="org_1",
                app_id="app_1",
                method="GET",
                path="/api/v1/tools",
                channel="MCP",
                status_code=200,
                success=True,
                duration_ms=5,
            )
        )
        db.commit()
        assert db.query(AppRequestLog).filter_by(channel="MCP").count() == 1
    finally:
        db.close()

    app = create_app(settings)
    with TestClient(app) as client:
        counter = [0]

        def call(method: str, path: str, **kwargs):
            if method != "GET":
                headers = kwargs.setdefault("headers", {})
                headers.setdefault("Idempotency-Key", f"mysql-smoke-{counter[0]}")
                counter[0] += 1
            response = client.request(method, "/api/v1" + path, **kwargs)
            assert response.status_code < 400, (method, path, response.status_code, response.text[:500])
            return response

        assert call("POST", "/auth/dev-login", json={"person_id": "p_lin"}).status_code == 200
        assert call("GET", "/me").json()["contexts"]
        tools = call("GET", "/tools", params={"limit": 5, "include_facets": "true"}).json()
        assert tools["items"] and len(tools["items"]) <= 5
        creator = call(
            "GET",
            "/dashboards/creator",
            params={"version_id": "v_report"},
            headers={"X-Assignment-Id": "a_lin_creator"},
        ).json()
        assert creator["selected_version_id"] == "v_report"
        detail = call("GET", "/tools/t_sheet").json()
        assert detail["current_version"]["id"] == "v_12"
        assert "items" in call("GET", "/tools/t_sheet/reviews").json()
        assert "items" in call("GET", "/me/notifications").json()
        call("POST", "/auth/dev-login", json={"person_id": "p_shen"})
        rankings = call(
            "GET",
            "/rankings",
            params={"entity": "person", "metric": "contribution", "period_mode": "current"},
            headers={"X-Assignment-Id": "a_shen_admin"},
        ).json()
        assert rankings["items"]
        stats = call(
            "GET",
            "/statistics",
            params={"metric": "effective_runs", "direction": "provider"},
            headers={"X-Assignment-Id": "a_shen_admin"},
        ).json()
        assert stats["data_status"] in {
            "ok",
            "not_connected",
            "suppressed",
            "not_applicable",
            "delayed",
        }
        approvals = call(
            "GET",
            "/approvals",
            params={"state": "UNASSIGNED"},
            headers={"X-Assignment-Id": "a_shen_admin"},
        ).json()
        assert "items" in approvals
        call("POST", "/auth/dev-login", json={"person_id": "p_lin"})
        created = call(
            "POST", "/tools", json={"kind": "UTILITY", "name": "MySQL 运行时冒烟工具"}
        ).json()
        assert created["version_id"]
