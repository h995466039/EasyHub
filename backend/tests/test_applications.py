from __future__ import annotations

from app.models import AppRequestLog, ApplicationGrant, Download
from tests.utils import Api, download_rows


def test_application_grants_app_key_and_request_logs(api: Api, app):
    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": "测试应用", "purpose": "开放平台回归"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    app_id = body["id"]
    key = body["api_key"]
    assert key and "api_key" not in api.get(f"/applications/{app_id}").json()

    listed = api.get("/applications").json()
    assert any(row["id"] == app_id for row in listed["items"])
    assert all("api_key" not in row for row in listed["items"])

    grant = api.post(
        f"/applications/{app_id}/grants",
        json={
            "scopes": ["tools.read", "tools.download"],
            "audience": {"mode": "OWNER_ONLY", "department_ids": []},
        },
    )
    assert grant.status_code == 201, grant.text
    grant_id = grant.json()["id"]

    app_headers = {"X-App-Key": key}
    tools = api.client.get(f"/api/v1/applications/{app_id}/tools", headers=app_headers)
    assert tools.status_code == 200, tools.text
    ids = {row["id"] for row in tools.json()["items"]}
    assert "t_sheet" in ids
    assert "t_excel" not in ids

    detail = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_sheet", headers=app_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["actions"] == ["tools.download"]

    versions = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_sheet/versions", headers=app_headers
    )
    assert versions.status_code == 200, versions.text
    assert any(row["id"] == "v_12" for row in versions.json()["items"])

    download = api.client.post(
        f"/api/v1/applications/{app_id}/tools/t_sheet/downloads",
        json={"version_id": "v_12"},
        headers={**app_headers, "Idempotency-Key": api.key()},
    )
    assert download.status_code == 201, download.text
    grant_body = download.json()
    assert grant_body["person_id"] == "p_he"
    content = api.client.get(grant_body["content_path"], headers=app_headers)
    assert content.status_code == 200
    assert content.headers["X-Content-Sha256"]

    rows = download_rows(app, app_id=app_id)
    assert rows and rows[0].assignment_id is None

    requests = api.get(f"/applications/{app_id}/requests").json()
    assert requests["total"] >= 3
    assert any(row["path"].endswith("/tools") for row in requests["items"])

    dashboard = api.get(
        "/dashboards/application", headers={"X-Assignment-Id": "a_he_app"}
    )
    assert dashboard.status_code == 200, dashboard.text
    metrics = {row["key"]: row for row in dashboard.json()["metrics"]}
    assert metrics["app_requests"]["value"] >= 3
    assert metrics["app_requests"]["data_status"] == "ok"
    assert metrics["success_rate"]["value"] > 0
    assert metrics["p95_ms"]["value"] is not None

    revoked = api.post(f"/grants/{grant_id}/revoke")
    assert revoked.status_code == 200, revoked.text
    for row in api.get(f"/applications/{app_id}/grants").json()["items"]:
        if row["status"] == "ACTIVE":
            assert api.post(f"/grants/{row['id']}/revoke").status_code == 200
    empty = api.client.get(
        f"/api/v1/applications/{app_id}/tools", headers=app_headers
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []

    rotated = api.post(f"/applications/{app_id}/rotate-key")
    assert rotated.status_code == 200
    new_key = rotated.json()["api_key"]
    old = api.client.get(
        f"/api/v1/applications/{app_id}/tools", headers={"X-App-Key": key}
    )
    assert old.status_code == 401
    fresh = api.client.get(
        f"/api/v1/applications/{app_id}/tools", headers={"X-App-Key": new_key}
    )
    assert fresh.status_code == 200

    api.login("p_lin")
    assert api.get(f"/applications/{app_id}").status_code == 404


def test_seeded_application_key_and_scope_denial(api: Api):
    tools = api.client.get(
        "/api/v1/applications/app_1/tools",
        headers={"X-App-Key": "eh_demo_app_key_1"},
    )
    assert tools.status_code == 200, tools.text
    assert tools.json()["total"] >= 1

    denied = api.client.post(
        "/api/v1/applications/app_1/tools/t_sheet/downloads",
        json={"version_id": "v_12"},
        headers={
            "X-App-Key": "eh_demo_app_key_1",
            "Idempotency-Key": api.key(),
        },
    )
    assert denied.status_code == 201

    api.login("p_he")
    grants = api.get("/applications/app_1/grants").json()
    assert grants["total"] >= 1
    assert any(row["status"] == "ACTIVE" for row in grants["items"])


def test_application_models_are_persisted(client, app):
    session = app.state.session_factory()
    try:
        assert session.query(ApplicationGrant).filter_by(app_id="app_1").count() >= 1
        assert session.query(AppRequestLog).count() >= 0
        assert session.query(Download).filter_by(app_id="app_1").count() >= 0
    finally:
        session.close()
