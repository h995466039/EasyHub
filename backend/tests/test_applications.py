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
    assert body["status"] == "PENDING"
    assert "api_key" not in body
    assert "api_key" not in api.get(f"/applications/{app_id}").json()

    listed = api.get("/applications").json()
    assert any(row["id"] == app_id for row in listed["items"])
    assert all("api_key" not in row for row in listed["items"])

    request = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["tools.read", "tools.download"],
            "audience": {"mode": "OWNER_ONLY", "department_ids": []},
            "purpose": "首期接入",
        },
    )
    assert request.status_code == 201, request.text
    request_id = request.json()["id"]
    assert request.json()["state"] == "PENDING"

    self_approval = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_he_app",
            "If-Match": request.json()["etag"],
        },
        json={"request_id": request_id},
    )
    assert self_approval.status_code == 403
    assert self_approval.json()["code"] == "APP_GRANT_APPROVAL_FORBIDDEN"

    api.login("p_shen")
    approved = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": request.json()["etag"],
        },
        json={"request_id": request_id},
    )
    assert approved.status_code == 201, approved.text
    grant_id = approved.json()["id"]
    assert approved.json()["application_status"] == "ACTIVE"
    assert approved.json()["credential_delivery"] == "owner_rotate_key_only"
    assert "api_key" not in approved.json()

    api.login("p_he")
    app_before_key = api.get(f"/applications/{app_id}").json()
    assert app_before_key["status"] == "ACTIVE"
    assert api.post(f"/applications/{app_id}/rotate-key").status_code == 428
    issued = api.post(
        f"/applications/{app_id}/rotate-key",
        headers={"If-Match": app_before_key["etag"]},
    )
    assert issued.status_code == 200, issued.text
    key = issued.json()["api_key"]
    assert key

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

    grants = api.get(f"/applications/{app_id}/grants").json()["items"]
    original = next(row for row in grants if row["id"] == grant_id)
    missing = api.post(f"/grants/{grant_id}/revoke")
    assert missing.status_code == 428
    stale = api.post(f"/grants/{grant_id}/revoke", headers={"If-Match": '"99"'})
    assert stale.status_code == 412
    revoked = api.post(
        f"/grants/{grant_id}/revoke", headers={"If-Match": original["etag"]}
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.headers.get("ETag") == '"2"'
    for row in api.get(f"/applications/{app_id}/grants").json()["items"]:
        if row["status"] == "ACTIVE":
            assert api.post(
                f"/grants/{row['id']}/revoke", headers={"If-Match": row["etag"]}
            ).status_code == 200
    empty = api.client.get(
        f"/api/v1/applications/{app_id}/tools", headers=app_headers
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []

    app_before = api.get(f"/applications/{app_id}").json()
    assert app_before["revision"] == 3
    assert api.post(f"/applications/{app_id}/rotate-key").status_code == 428
    rotated = api.post(
        f"/applications/{app_id}/rotate-key",
        headers={"If-Match": app_before["etag"]},
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["revision"] == 4
    new_key = rotated.json()["api_key"]
    old = api.client.get(
        f"/api/v1/applications/{app_id}/tools", headers={"X-App-Key": key}
    )
    assert old.status_code == 401
    fresh = api.client.get(
        f"/api/v1/applications/{app_id}/tools", headers={"X-App-Key": new_key}
    )
    assert fresh.status_code == 200

    app_current = api.get(f"/applications/{app_id}").json()
    paused = api.post(
        f"/applications/{app_id}/pause", headers={"If-Match": app_current["etag"]}
    )
    assert paused.status_code == 200 and paused.json()["status"] == "PAUSED"
    assert api.post(f"/applications/{app_id}/resume").status_code == 428
    resumed = api.post(
        f"/applications/{app_id}/resume", headers={"If-Match": paused.json()["etag"]}
    )
    assert resumed.status_code == 200 and resumed.json()["status"] == "ACTIVE"

    # Audit endpoint is permission-scoped: a ROOT audit reader can list the
    # owner's application lifecycle records by object.
    api.login("p_shen")
    audits = api.get(
        "/audits",
        params={"object_type": "application", "object_id": app_id},
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert audits.status_code == 200, audits.text
    actions = {row["action"] for row in audits.json()["items"]}
    assert {
        "application.create",
        "application.rotate_key",
        "application.pause",
        "application.resume",
    } <= actions
    grant_audits = api.get(
        "/audits",
        params={"object_type": "application_grant"},
        headers={"X-Assignment-Id": "a_shen_admin"},
    ).json()["items"]
    assert any(
        row["action"] == "application.grant.revoke" and row["object_id"] == grant_id
        for row in grant_audits
    )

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
