"""Usage event dedupe, scoring and the MCP read-only entrance."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.utils import score_entries

APP_KEY = {"X-App-Key": "eh_demo_app_key_1"}
HUMAN_HEADERS = {**APP_KEY, "X-Delegated-Person": "p_liang"}


def _event(**overrides) -> dict:
    body = {
        "event_id": "evt_test_1",
        "execution_id": "run_test_1",
        "tool_id": "t_sheet",
        "version_id": "v_12",
        "type": "USE_SUCCEEDED",
        "occurred_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    }
    body.update(overrides)
    return body


def test_usage_event_dedupe_and_first_use(api, app):
    api.logout()
    facts_before = len(score_entries(app, tool_id="t_sheet", reason="FIRST_USE"))
    body = _event()
    first = api.client.post(
        "/api/v1/usage-events", headers=HUMAN_HEADERS, json=body
    )
    assert first.status_code == 201, first.text
    assert first.json()["duplicate"] is False

    replay = api.client.post(
        "/api/v1/usage-events", headers=HUMAN_HEADERS, json=body
    )
    assert replay.status_code == 200
    assert replay.json()["duplicate"] is True
    assert replay.json()["fact_id"] == first.json()["fact_id"]

    conflict = api.client.post(
        "/api/v1/usage-events",
        headers=HUMAN_HEADERS,
        json={**body, "version_id": "v_code"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "EVENT_CONFLICT"

    execution_conflict = api.client.post(
        "/api/v1/usage-events",
        headers={**APP_KEY, "X-Delegated-Person": "p_new"},
        json={**body, "event_id": "evt_test_2"},
    )
    assert execution_conflict.status_code == 409
    assert execution_conflict.json()["code"] == "EXECUTION_CONFLICT"

    entries = score_entries(
        app, tool_id="t_sheet", reason="FIRST_USE", person_id="p_lin"
    )
    caused = [entry for entry in entries if entry.cause_id == "first_use:t_sheet:p_liang"]
    assert len(caused) == 1 and caused[0].delta == 1
    assert len(score_entries(app, tool_id="t_sheet", reason="FIRST_USE")) == facts_before + 1


def test_usage_event_audience_and_delay(api, app):
    api.logout()
    denied = api.client.post(
        "/api/v1/usage-events",
        headers={**APP_KEY, "X-Delegated-Person": "p_wang"},
        json=_event(),
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "OUT_OF_AUDIENCE"

    automation = api.client.post(
        "/api/v1/usage-events",
        headers=APP_KEY,
        json=_event(
            event_id="evt_auto_1",
            execution_id="run_auto_1",
            type="AUTOMATION_RUN",
        ),
    )
    assert automation.status_code == 201
    assert automation.json()["status"] == "accepted"

    delayed = api.client.post(
        "/api/v1/usage-events",
        headers={**APP_KEY, "X-Delegated-Person": "p_new"},
        json=_event(
            event_id="evt_delayed",
            execution_id="run_delayed",
            occurred_at=(datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
        ),
    )
    assert delayed.status_code == 202
    assert delayed.json()["status"] == "pending_review"
    assert not score_entries(
        app, tool_id="t_sheet", reason="FIRST_USE", person_id="p_lin"
    ) or all(
        entry.cause_id != "first_use:t_sheet:p_new"
        for entry in score_entries(app, tool_id="t_sheet", reason="FIRST_USE")
    )

    invalid_key = api.client.post(
        "/api/v1/usage-events",
        headers={"X-App-Key": "wrong", "X-Delegated-Person": "p_liang"},
        json=_event(),
    )
    assert invalid_key.status_code == 401


def test_mcp_initialize_list_and_call(api):
    api.login("p_zhou")
    initialized = api.client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    ).json()
    assert initialized["result"]["protocolVersion"] == "2025-03-26"

    tools = api.client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    ).json()["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert {
        "search_tools",
        "get_tool_detail",
        "list_tool_versions",
        "get_download_link",
        "list_departments",
        "get_rankings",
        "get_statistics",
    } <= names

    search = api.client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_tools", "arguments": {"q": "表格"}},
        },
    ).json()
    items = search["result"]["structuredContent"]["items"]
    assert "t_sheet" in [item["id"] for item in items]

    link = api.client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "get_download_link",
                "arguments": {"tool_id": "t_sheet", "version_id": "v_12"},
            },
        },
    ).json()
    assert link["result"]["structuredContent"]["download_id"]

    unknown_argument = api.client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "search_tools", "arguments": {"nope": 1}},
        },
    ).json()
    assert unknown_argument["result"]["isError"] is True

    api.logout()
    unauthorized = api.client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {"name": "search_tools", "arguments": {}},
        },
    ).json()
    assert unauthorized["result"]["isError"] is True


def test_mcp_list_departments_enforces_permission_and_scope(api):
    def call_departments(headers=None):
        return api.client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_departments", "arguments": {}},
            },
        ).json()["result"]

    api.login("p_lin")
    denied = call_departments()
    assert denied["isError"] is True
    assert denied["structuredContent"]["code"] == "FORBIDDEN"

    api.login("p_zhou")
    lead = call_departments()
    assert "isError" not in lead
    assert {item["id"] for item in lead["structuredContent"]["items"]} == {"dep_ops"}
    foreign_assignment = call_departments({"X-Assignment-Id": "a_shen_admin"})
    assert foreign_assignment["isError"] is True
    assert foreign_assignment["structuredContent"]["code"] == "ASSIGNMENT_INVALID"

    api.login("p_chen")
    reviewer = call_departments()
    assert "isError" not in reviewer
    assert {item["id"] for item in reviewer["structuredContent"]["items"]} == {"dep_dev"}

    api.login("p_xu")
    root_reviewer = call_departments()
    assert "isError" not in root_reviewer
    assert {"dep_root", "dep_dev", "dep_ops", "dep_fin"} <= {
        item["id"] for item in root_reviewer["structuredContent"]["items"]
    }
