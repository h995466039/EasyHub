"""Scale/correctness regressions for the 200-concurrent pilot hardening."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import init_db
from app.main import create_app
from app.models import Assignment, ScoreCause, ScoreEntry, Tool
from app.seed import seed_all
from app.services import score
from app.timeutil import now_utc
from tests.utils import Api, etag


def _app_client(tmp_path, **overrides):
    settings = Settings(
        db_url=f"sqlite:///{(tmp_path / 'scale.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        seed_on_start=True,
        dev_mode=True,
        **overrides,
    )
    return create_app(settings), settings


def test_domain_visible_count_is_opt_in(api):
    api.login("p_zhou")
    plain = api.get("/domains").json()
    assert plain["items"]
    assert all("visible_count" not in item for item in plain["items"])
    counted = api.get("/domains", params={"include_counts": "true"}).json()
    assert all("visible_count" in item for item in counted["items"])


def test_download_grant_is_bound_to_assignment(api, app):
    api.login("p_zhou")
    grant = api.post(
        "/tools/t_sheet/downloads",
        headers={"X-Assignment-Id": "a_zhou_ops"},
        json={"version_id": "v_12"},
    )
    assert grant.status_code == 201, grant.text
    content_path = grant.json()["content_path"]
    assert api.client.get(content_path).status_code == 200

    session = app.state.session_factory()
    try:
        assignment = session.get(Assignment, "a_zhou_ops")
        assignment.revoked_at = now_utc()
        assignment.valid_to = now_utc()
        session.commit()
    finally:
        session.close()

    denied = api.client.get(content_path)
    assert denied.status_code == 403
    assert denied.json()["code"] == "DOWNLOAD_FORBIDDEN"


def test_audit_is_scoped_to_assignment(api):
    api.login("p_shen")
    granted = api.post(
        "/assignments",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={
            "person_id": "p_chen",
            "role_id": "r_admin",
            "scope_kind": "DEPARTMENT",
            "scope_id": "dep_dev",
            "include_descendants": True,
        },
    )
    assert granted.status_code == 201, granted.text
    branch_assignment = granted.json()["id"]

    api.login("p_chen")
    created = api.post(
        "/departments",
        headers={"X-Assignment-Id": branch_assignment},
        json={"parent_id": "dep_dev", "name": "审计测试组", "code": "AUDIT"},
    )
    assert created.status_code == 201, created.text

    api.login("p_shen")
    domain = api.post(
        "/domains",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={"display_name": "审计外领域", "icon_key": "layers"},
    )
    assert domain.status_code == 201, domain.text

    api.login("p_chen")
    audits = api.get(
        "/audits", headers={"X-Assignment-Id": branch_assignment}
    ).json()
    actions = {item["action"] for item in audits["items"]}
    assert "department.created" in actions
    assert "domain.created" not in actions


def test_scope_label_follows_department_rename(api):
    api.login("p_shen")
    renamed = api.patch(
        "/departments/dep_dev",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={"name": "路由器维护中心"},
    )
    assert renamed.status_code == 200, renamed.text

    api.login("p_chen")
    view = next(
        item
        for item in api.get("/me/views").json()["items"]
        if item["assignment_id"] == "a_chen_review"
    )
    assert view["scope_label"] == "路由器维护中心"


def test_department_ranking_uses_correct_current_denominator(tmp_path):
    app, _settings = _app_client(tmp_path, low_sample_threshold=1)
    with TestClient(app) as client:
        api = Api(client)
        api.login("p_shen")
        current = api.get(
            "/rankings",
            params={
                "entity": "department",
                "metric": "per_capita",
                "period_mode": "current",
            },
        ).json()
        period = api.get(
            "/rankings",
            params={
                "entity": "department",
                "metric": "per_capita",
                "period_mode": "period",
            },
        ).json()
        current_map = {
            item["department"]["id"]: item["value"] for item in current["items"]
        }
        period_map = {
            item["department"]["id"]: item["value"] for item in period["items"]
        }
        assert current_map["dep_dev"] == period_map["dep_dev"]
        assert current_map["dep_dev"] is not None

        coverage = api.get(
            "/rankings",
            params={
                "entity": "department",
                "metric": "coverage",
                "period_mode": "period",
            },
        ).json()
        ops = next(
            item for item in coverage["items"] if item["department"]["id"] == "dep_ops"
        )
        assert ops["value"] == 0.3333, coverage
        assert ops["sample_size"] >= 2


def test_ready_endpoint(api):
    response = api.client.get("/api/v1/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_score_cause_is_atomic_and_reopens(app):
    init_db(app.state.engine)
    session = app.state.session_factory()
    try:
        seed_all(session, app.state.settings)
        tool = session.get(Tool, "t_sheet")
        assert tool is not None
        moment = now_utc()
        first = score.award(
            session,
            tool=tool,
            reason="FAVORITE",
            cause_id="concurrency:test",
            occurred_at=moment,
        )
        assert first is not None
        duplicate = score.award(
            session,
            tool=tool,
            reason="FAVORITE",
            cause_id="concurrency:test",
            occurred_at=moment,
        )
        assert duplicate is None
        session.commit()

        cause = session.query(ScoreCause).filter_by(cause_id="concurrency:test").one()
        assert cause.state == "OPEN"
        original = score.open_entry(
            session,
            tool_id="t_sheet",
            reason="FAVORITE",
            cause_id="concurrency:test",
        )
        assert original is not None
        reversal = score.reverse(session, original=original, occurred_at=moment)
        assert reversal is not None
        assert score.reverse(session, original=original, occurred_at=moment) is None
        session.commit()
        assert session.get(ScoreCause, cause.id).state == "REVERSED"

        reopened = score.award(
            session,
            tool=tool,
            reason="FAVORITE",
            cause_id="concurrency:test",
            occurred_at=moment,
        )
        assert reopened is not None
        session.commit()
        positives = (
            session.query(ScoreEntry)
            .filter_by(tool_id="t_sheet", reason="FAVORITE", cause_id="concurrency:test")
            .filter(ScoreEntry.delta > 0)
            .count()
        )
        assert positives == 2
        assert session.get(ScoreCause, cause.id).state == "OPEN"
    finally:
        session.close()


def test_production_configuration_is_guarded(tmp_path):
    unsafe = Settings(
        db_url=f"sqlite:///{(tmp_path / 'prod.db').as_posix()}",
        environment="production",
        dev_mode=True,
        cookie_secure=False,
        seed_on_start=True,
    )
    with pytest.raises(RuntimeError) as excinfo:
        unsafe.validate()
    assert "EASYHUB_DEV_MODE" in str(excinfo.value)

    safe = Settings(
        db_url="mysql+pymysql://easyhub:secret@db:3306/easyhub?charset=utf8mb4",
        environment="production",
        dev_mode=False,
        cookie_secure=True,
        seed_on_start=False,
        auto_create=False,
        file_check_level="CONTENT",
        redis_url="redis://127.0.0.1:6379/0",
    )
    safe.validate()


def test_json_body_limit(tmp_path):
    app, _settings = _app_client(tmp_path, max_json_bytes=64)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/tools",
            headers={"Idempotency-Key": "body-limit"},
            json={"kind": "SKILL", "name": "x" * 200},
        )
    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_login_rate_limit(tmp_path):
    app, _settings = _app_client(
        tmp_path, rate_limit_enabled=True, rate_limit_login_per_minute=2
    )
    with TestClient(app) as client:
        first = client.post(
            "/api/v1/auth/dev-login", json={"person_id": "p_zhou"}
        )
        second = client.post(
            "/api/v1/auth/dev-login", json={"person_id": "p_zhou"}
        )
        third = client.post(
            "/api/v1/auth/dev-login", json={"person_id": "p_zhou"}
        )
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.json()["code"] == "RATE_LIMITED"
    assert third.headers.get("retry-after")
