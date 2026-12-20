"""RA-07 application registration, approval queue and pagination contracts."""

from __future__ import annotations


def test_application_and_grant_request_require_purpose(api):
    api.login("p_he")
    missing_app_purpose = api.post("/applications", json={"name": "缺少用途应用"})
    assert missing_app_purpose.status_code == 422

    blank_app_purpose = api.post(
        "/applications",
        json={"name": "空白用途应用", "purpose": "   "},
    )
    assert blank_app_purpose.status_code == 422

    created = api.post(
        "/applications",
        json={"name": "授权用途校验应用", "purpose": "验证授权申请契约"},
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]

    missing_request_purpose = api.post(
        f"/applications/{app_id}/grant-requests",
        json={"scopes": ["tools.read"]},
    )
    assert missing_request_purpose.status_code == 422

    accepted = api.post(
        f"/applications/{app_id}/grant-requests",
        json={"scopes": ["tools.read"], "purpose": "首期只读接入"},
    )
    assert accepted.status_code == 201, accepted.text
    recipient = accepted.json()["recipient"]
    assert recipient["available"] is True
    assert recipient["kind"] == "independent_app_admin"
    assert recipient["candidate_count"] >= 1


def test_application_grants_and_requests_paginate_with_bound_cursor(api):
    api.login("p_he")
    app_rows = []
    for index in range(3):
        created = api.post(
            "/applications",
            json={
                "name": f"分页应用 {index}",
                "purpose": "验证应用列表分页",
            },
        )
        assert created.status_code == 201, created.text
        app_rows.append(created.json())
    app_id = app_rows[0]["id"]

    for index in range(3):
        response = api.post(
            f"/applications/{app_id}/grant-requests",
            json={
                "scopes": ["tools.read"],
                "purpose": f"分页授权申请 {index}",
            },
        )
        assert response.status_code == 201, response.text

    first_apps = api.get("/applications", params={"limit": 2})
    assert first_apps.status_code == 200, first_apps.text
    first_app_page = first_apps.json()
    assert len(first_app_page["items"]) == 2
    assert first_app_page["next_cursor"]
    second_apps = api.get(
        "/applications",
        params={"limit": 2, "cursor": first_app_page["next_cursor"]},
    )
    assert second_apps.status_code == 200, second_apps.text
    assert len(second_apps.json()["items"]) >= 1
    seen_apps = {
        row["id"]
        for row in [*first_app_page["items"], *second_apps.json()["items"]]
    }
    assert {row["id"] for row in app_rows} <= seen_apps

    first_requests = api.get(
        f"/applications/{app_id}/grant-requests",
        params={"limit": 2},
    )
    assert first_requests.status_code == 200, first_requests.text
    first_request_page = first_requests.json()
    assert len(first_request_page["items"]) == 2
    assert first_request_page["next_cursor"]
    assert first_request_page["items"][0]["recipient"]["available"] is True

    second_requests = api.get(
        f"/applications/{app_id}/grant-requests",
        params={"limit": 2, "cursor": first_request_page["next_cursor"]},
    )
    assert second_requests.status_code == 200, second_requests.text
    assert len(second_requests.json()["items"]) == 1

    tampered = api.get(
        f"/applications/{app_id}/grant-requests",
        params={"limit": 2, "cursor": first_request_page["next_cursor"], "state": "RETURNED"},
    )
    assert tampered.status_code == 422
    assert tampered.json()["code"] == "INVALID_CURSOR"
