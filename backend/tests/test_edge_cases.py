"""Malformed timestamps must be 422, never an internal error."""

from __future__ import annotations

APP_KEY = {"X-App-Key": "eh_demo_app_key_1"}


def test_read_all_rejects_invalid_through(api):
    api.login("p_lin")
    response = api.post(
        "/me/notifications/read-all", json={"through": "string"}
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_contributions_reject_invalid_period(api):
    api.login("p_lin")
    response = api.get("/me/contributions", params={"from": "not-a-date"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_audits_reject_invalid_period(api):
    api.login("p_shen")
    response = api.get(
        "/audits",
        headers={"X-Assignment-Id": "a_shen_admin"},
        params={"from": "not-a-date"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_usage_rejects_invalid_occurred_at(api):
    api.logout()
    response = api.client.post(
        "/api/v1/usage-events",
        headers=APP_KEY,
        json={
            "event_id": "evt-bad-time",
            "execution_id": "run-bad-time",
            "tool_id": "t_sheet",
            "version_id": "v_12",
            "type": "USE_SUCCEEDED",
            "occurred_at": "string",
            "person_id": "p_zhou",
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_transfer_preview_rejects_invalid_effective_at(api):
    api.login("p_shen")
    response = api.post(
        "/memberships/m_p_zhou/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={"new_department_id": "dep_dev", "effective_at": "string"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
