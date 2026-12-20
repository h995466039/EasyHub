"""Acceptance-gap regressions: policy, pagination, unassigned queues, preconditions.

These cases close gaps recorded in docs/product-review/03-整改实施与验证记录.md
without relying on the earlier legacy E2E fixture.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app.config import Settings
from app.main import create_app
from app.models import Artifact, Notification
from app.timeutil import now_utc
from tests.utils import Api, etag


def _client(tmp_path, **overrides):
    settings = Settings(
        db_url=f"sqlite:///{(tmp_path / 'gaps.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        seed_on_start=True,
        dev_mode=True,
        **overrides,
    )
    return create_app(settings), settings


def test_content_policy_blocks_basic_artifact_until_content_check_passes(tmp_path):
    app, _settings = _client(
        tmp_path, file_check_level="CONTENT", file_check_policy_revision=7
    )
    with TestClient(app) as client:
        api = Api(client)
        api.login("p_he")
        basic_download = api.post(
            "/tools/t_sheet/downloads", json={"version_id": "v_12"}
        )
        assert basic_download.status_code == 409
        assert basic_download.json()["code"] == "ARTIFACT_NOT_READY"

        api.login("p_lin")
        uploaded = api.post(
            "/artifacts",
            files={"file": ("guide.txt", b"content-check fixture", "text/plain")},
        )
        assert uploaded.status_code == 201, uploaded.text
        artifact = uploaded.json()
        assert artifact["check_level"] == "CONTENT"
        assert artifact["check_state"] == "NOT_CONNECTED"
        assert artifact["check_summary"]["state"] == "NOT_CONNECTED"
        assert artifact["check_summary"]["policy_revision"] == 7

        created = api.post(
            "/tools", json={"kind": "UTILITY", "name": "内容检查策略测试"}
        ).json()
        version_id = created["version_id"]
        patched = api.patch(
            f"/versions/{version_id}",
            headers={"If-Match": etag(1)},
            json={
                "name": "内容检查策略测试",
                "summary": "验证 CONTENT 策略未接入检查时阻断提交",
                "instructions": "打开后按说明操作。",
                "semver": "1.0.0",
                "domain_id": "domain_data",
                "tags": ["策略"],
                "source": {"type": "FILE", "artifact_id": artifact["id"]},
                "manifest": {
                    "environment": "Windows 11",
                    "data_access": "只读所选文件",
                    "platform": "Windows",
                    "entrypoint": "打开工具",
                },
                "audience": {"mode": "OWNER_ONLY"},
                "step": "audience",
            },
        )
        assert patched.status_code == 200, patched.text
        preview = api.post(f"/versions/{version_id}/submit-preview")
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        assert preview_body["can_submit"] is False
        assert preview_body["check_summary"]["state"] == "NOT_CONNECTED"
        assert preview_body["check_summary"]["policy_revision"] == 7
        assert any(
            blocker["path"] == "source.artifact_id"
            for blocker in preview_body["blockers"]
        )
        blocked = api.post(
            f"/versions/{version_id}/submit",
            headers={"If-Match": etag(patched.json()["revision"])},
            json={"preview_id": preview_body["preview_id"]},
        )
        assert blocked.status_code == 422

        # Simulate a real content scanner recording a passed content check.
        session = app.state.session_factory()
        try:
            row = session.get(Artifact, artifact["id"])
            assert row is not None
            row.check_level = "CONTENT"
            row.check_state = "PASSED"
            row.policy_revision = 7
            row.checked_at = now_utc()
            row.check_reason = "内容检查通过（测试扫描器）"
            session.commit()
        finally:
            session.close()

        ready_preview = api.post(f"/versions/{version_id}/submit-preview").json()
        assert ready_preview["can_submit"] is True
        assert ready_preview["check_summary"]["state"] == "PASSED"
        assert ready_preview["check_summary"]["level"] == "CONTENT"
        submitted = api.post(
            f"/versions/{version_id}/submit",
            headers={"If-Match": etag(ready_preview["revision"])},
            json={"preview_id": ready_preview["preview_id"]},
        )
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["state"] == "PENDING"


def test_notifications_paginate_beyond_twenty_from_server(api, app):
    api.login("p_lin")
    before = api.get("/me/notifications", params={"limit": 20}).json()
    baseline_total = before["total"]
    session = app.state.session_factory()
    try:
        started = now_utc() - timedelta(minutes=10)
        for index in range(35):
            session.add(
                Notification(
                    id=f"n_gap_{index:02d}",
                    org_id="org_1",
                    person_id="p_lin",
                    type="gap.pagination",
                    text=f"分页验证消息 {index:02d}",
                    target_type="tool",
                    target_id="t_sheet",
                    created_at=started + timedelta(seconds=index),
                )
            )
        session.commit()
    finally:
        session.close()

    first = api.get("/me/notifications", params={"limit": 20}).json()
    assert first["total"] == baseline_total + 35
    assert len(first["items"]) == 20
    assert first["next_cursor"]
    seen = [item["id"] for item in first["items"]]
    cursor = first["next_cursor"]
    pages = 1
    while cursor:
        page = api.get(
            "/me/notifications", params={"limit": 20, "cursor": cursor}
        ).json()
        assert len(page["items"]) <= 20
        pages += 1
        seen.extend(item["id"] for item in page["items"])
        cursor = page["next_cursor"]
        assert pages <= 10
    assert len(seen) == len(set(seen)) == baseline_total + 35
    assert pages >= 2
    assert first["unread_count"] == before["unread_count"] + 35

    # Marking another person's notification is a neutral 404.
    other = api.get("/me/notifications", params={"limit": 1}).json()
    assert other["items"]
    api.login("p_zhou")
    denied = api.put("/me/notifications/n_gap_00/read")
    assert denied.status_code == 404


def test_unassigned_approval_is_visible_in_ops_queue_but_not_decidable(api):
    api.login("p_shen")
    admin_headers = {"X-Assignment-Id": "a_shen_admin"}
    roles = api.get("/roles", headers=admin_headers).json()["items"]
    admin_role = next(row for row in roles if row["id"] == "r_admin")
    without_review = [
        key for key in admin_role["permission_keys"] if key != "release.review"
    ]
    removed = api.put(
        "/roles/r_admin/policy",
        headers={**admin_headers, "If-Match": admin_role["etag"]},
        json={
            "permission_keys": without_review,
            "template_keys": admin_role["template_keys"],
        },
    )
    assert removed.status_code == 200, removed.text

    api.login("p_xu")
    created = api.post(
        "/tools", json={"kind": "UTILITY", "name": "待分派审批缺口验证"}
    ).json()
    version_id = created["version_id"]
    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "name": "待分派审批缺口验证",
            "summary": "辖区暂时没有可用审核候选人",
            "instructions": "打开查看说明。",
            "semver": "1.0.0",
            "domain_id": "domain_data",
            "tags": ["待分派"],
            "source": {"type": "URL", "https_url": "https://example.org/unassigned"},
            "manifest": {
                "environment": "Windows 11",
                "data_access": "只读本地数据",
                "platform": "Windows",
                "entrypoint": "打开工具",
            },
            "audience": {"mode": "ORG"},
            "step": "audience",
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(preview["revision"])},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text
    approval = submitted.json()["approval"]
    assert approval["state"] == "UNASSIGNED"
    approval_id = approval["id"]

    api.login("p_shen")
    denied_before_restore = api.get("/approvals", headers=admin_headers)
    assert denied_before_restore.status_code == 403
    roles = api.get("/roles", headers=admin_headers).json()["items"]
    admin_role = next(row for row in roles if row["id"] == "r_admin")
    restored = api.put(
        "/roles/r_admin/policy",
        headers={**admin_headers, "If-Match": admin_role["etag"]},
        json={
            "permission_keys": [*admin_role["permission_keys"], "release.review"],
            "template_keys": admin_role["template_keys"],
        },
    )
    assert restored.status_code == 200, restored.text

    queue = api.get(
        "/approvals",
        params={"state": "UNASSIGNED"},
        headers=admin_headers,
    )
    assert queue.status_code == 200, queue.text
    row = next(item for item in queue.json()["items"] if item["id"] == approval_id)
    assert row["state"] == "UNASSIGNED"
    assert row["actions"] == []
    detail = api.get(f"/approvals/{approval_id}", headers=admin_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["state"] == "UNASSIGNED"
    blocked = api.post(
        f"/approvals/{approval_id}/decision",
        headers={**admin_headers, "If-Match": detail.json()["etag"]},
        json={"decision": "approve"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "APPROVAL_UNASSIGNED"


def test_application_error_matrix_keeps_uniform_envelope(api):
    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": "错误矩阵应用", "purpose": "验证错误体和前置条件"},
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]

    duplicate = api.post(
        "/applications",
        json={"name": "错误矩阵应用", "purpose": "重名"},
    )
    assert duplicate.status_code == 409
    body = duplicate.json()
    assert body["code"] == "APPLICATION_NAME_TAKEN"
    assert body["request_id"]

    missing = api.post(f"/applications/{app_id}/pause")
    assert missing.status_code == 428
    assert missing.json()["code"] == "PRECONDITION_REQUIRED"
    assert missing.headers.get("X-Request-Id") == missing.json()["request_id"]

    stale = api.post(
        f"/applications/{app_id}/pause",
        headers={"If-Match": '"999"'},
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "REVISION_MISMATCH"

    unknown_scope = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["not.a.scope"],
            "audience": {"mode": "OWNER_ONLY"},
            "purpose": "验证未知权限字段",
        },
    )
    assert unknown_scope.status_code == 422
    assert unknown_scope.json()["code"] == "VALIDATION_ERROR"
    assert unknown_scope.json()["fields"][0]["path"] == "scopes"

    api.login("p_lin")
    invisible = api.get(f"/applications/{app_id}")
    assert invisible.status_code == 404
    assert invisible.json()["code"] == "NOT_FOUND"


def test_migration_backfills_legacy_rows_and_round_trips(tmp_path, monkeypatch):
    db_file = tmp_path / "migration.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("EASYHUB_DB_URL", url)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))

    command.upgrade(cfg, "c3d9a1f2b8e4")
    engine = create_engine(url)
    stamp = "2026-01-01 00:00:00.000000"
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
                "manifest, state, draft_step, audience_mode, audience_department_ids, revision, "
                "created_at, updated_at) VALUES "
                "('v_legacy', 't_legacy', '1.0.0', '', 'URL', '{}', 'DRAFT', 'source', "
                "'OWNER_ONLY', '[]', 1, :stamp, :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO artifacts (id, org_id, filename, size_bytes, sha256, object_ref, "
                "check_state, check_reason, uploaded_by_id, created_at) VALUES "
                "('art_legacy', 'org_legacy', 'legacy.txt', 3, "
                "'" + "a" * 64 + "', 'artifacts/legacy.bin', 'PASSED', NULL, 'p_legacy', :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO app_request_logs (id, org_id, app_id, method, path, status_code, "
                "success, duration_ms, created_at) VALUES "
                "('arl_legacy', 'org_legacy', 'app_legacy', 'GET', '/api/v1/tools', 200, 1, 12, :stamp)"
            ),
            {"stamp": stamp},
        )
        conn.execute(
            text(
                "INSERT INTO transfers (id, org_id, tool_id, from_dept_id, to_dept_id, "
                "from_maintainer_id, to_maintainer_id, audience_mode, audience_department_ids, "
                "reason, state, created_by_id, revision, created_at) VALUES "
                "('tr_legacy', 'org_legacy', 't_legacy', 'dep_legacy', 'dep_legacy', "
                "'p_legacy', 'p_other', 'OWNER_ONLY', '[]', '', 'RETURNED', 'p_legacy', 1, :stamp)"
            ),
            {"stamp": stamp},
        )

    def assert_backfilled():
        current = create_engine(url)
        insp = inspect(current)
        role_cols = {col["name"] for col in insp.get_columns("roles")}
        assert "management_name" in role_cols
        assert "revision" in {col["name"] for col in insp.get_columns("applications")}
        with current.begin() as conn:
            role = conn.execute(
                text("SELECT management_name FROM roles WHERE id = 'r_legacy'")
            ).one()
            assert role[0] == "LEGACY"
            version = conn.execute(
                text(
                    "SELECT kind, name, summary, instructions, domain_id, tags, icon_key, "
                    "audience_revision FROM tool_versions WHERE id = 'v_legacy'"
                )
            ).one()
            assert tuple(version)[:6] == (
                "SCRIPT",
                "旧脚本",
                "旧用途",
                "旧说明",
                "domain_x",
                '["旧标签"]',
            )
            assert version.icon_key == "terminal"
            assert version.audience_revision == 1
            artifact = conn.execute(
                text(
                    "SELECT check_level, policy_revision, checked_at FROM artifacts "
                    "WHERE id = 'art_legacy'"
                )
            ).one()
            assert tuple(artifact) == ("BASIC", 1, None)
            channel = conn.execute(
                text("SELECT channel FROM app_request_logs WHERE id = 'arl_legacy'")
            ).scalar_one()
            assert channel == "REST"
            returned = conn.execute(
                text(
                    "SELECT returned_reason, returned_by_id, returned_at FROM transfers "
                    "WHERE id = 'tr_legacy'"
                )
            ).one()
            assert tuple(returned) == (None, None, None)

    command.upgrade(cfg, "head")
    assert_backfilled()
    command.downgrade(cfg, "c3d9a1f2b8e4")
    old_insp = inspect(create_engine(url))
    assert "revision" not in {col["name"] for col in old_insp.get_columns("applications")}
    assert "channel" not in {col["name"] for col in old_insp.get_columns("app_request_logs")}
    assert "management_name" not in {col["name"] for col in old_insp.get_columns("roles")}
    command.upgrade(cfg, "head")
    assert_backfilled()
