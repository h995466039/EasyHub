"""Download grants, expiry and revocation."""

from __future__ import annotations

from datetime import timedelta

from tests.utils import download_rows, etag

from app.models import Download
from app.timeutil import now_utc


def test_download_counts_once(api):
    api.login("p_lin")
    before = api.get("/tools/t_sheet").json()["stats"]
    assert before["downloads"] == 3
    assert before["downloaders"] == 2

    api.login("p_zhou")
    grant = api.post("/tools/t_sheet/downloads", json={"version_id": "v_12"}).json()
    first = api.client.get(grant["content_path"])
    assert first.status_code == 200
    assert first.headers["x-content-sha256"] == grant["sha256"]
    assert len(first.content) == grant["size_bytes"]
    second = api.client.get(grant["content_path"])
    assert second.status_code == 200

    api.login("p_lin")
    after = api.get("/tools/t_sheet").json()["stats"]
    assert after["downloads"] == 4
    assert after["downloaders"] == 2


def test_download_grant_expires(api, app):
    api.login("p_zhou")
    grant = api.post("/tools/t_sheet/downloads", json={"version_id": "v_12"}).json()
    session = app.state.session_factory()
    try:
        row = session.get(Download, grant["download_id"])
        row.expires_at = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    response = api.client.get(grant["content_path"])
    assert response.status_code == 410
    assert response.json()["code"] == "DOWNLOAD_EXPIRED"


def test_download_grant_is_bound_to_person(api):
    api.login("p_zhou")
    grant = api.post("/tools/t_sheet/downloads", json={"version_id": "v_12"}).json()
    api.login("p_sun")
    assert api.client.get(grant["content_path"]).status_code == 404


def test_url_tool_is_not_a_file(api):
    api.login("p_zhou")
    response = api.post("/tools/t_figma/downloads", json={"version_id": "v_figma"})
    assert response.status_code == 409
    assert response.json()["code"] == "NOT_A_FILE"


def test_suspension_invalidates_grant(api, app):
    api.login("p_zhou")
    grant = api.post("/tools/t_sheet/downloads", json={"version_id": "v_12"}).json()
    api.login("p_shen")
    suspended = api.post(
        "/tools/t_sheet/suspend",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={"reason": "安全复核"},
    )
    assert suspended.status_code == 200
    assert suspended.json()["status"] == "SUSPENDED"
    api.login("p_zhou")
    response = api.client.get(grant["content_path"])
    assert response.status_code == 403
    assert response.json()["code"] == "DOWNLOAD_REVOKED"
    assert api.get("/tools/t_sheet").status_code == 404
    rows = download_rows(app, id=grant["download_id"])
    assert rows[0].status == "REVOKED"
