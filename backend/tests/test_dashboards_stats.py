"""Dashboards, rankings and statistics share one metric basis."""

from __future__ import annotations


def test_personal_and_creator_dashboards(api):
    api.login("p_lin")
    personal = api.get(
        "/dashboards/personal", headers={"X-Assignment-Id": "a_self_p_lin"}
    )
    assert personal.status_code == 200, personal.text
    body = personal.json()
    metrics = {item["key"]: item for item in body["metrics"]}
    assert metrics["effective_runs"]["value"] == 3
    assert metrics["active_days"]["value"] == 2
    assert metrics["contribution"]["value"] > 0
    assert body["scope"]["label"] == "本人"
    assert body["role"]["display_name"] == "员工"
    assert len(body["trend"]) == 7
    assert body["trend"][0]["previous_date"]
    assert body["components"]

    creator = api.get(
        "/dashboards/creator", headers={"X-Assignment-Id": "a_lin_creator"}
    )
    assert creator.status_code == 200, creator.text
    creator_metrics = {item["key"]: item for item in creator.json()["metrics"]}
    assert creator_metrics["listed_tools"]["value"] == 3
    assert creator_metrics["effective_runs"]["value"] > 0
    assert creator_metrics["rating_avg"]["value"] == 5.0
    assert any(task["type"] == "RETURNED_VERSION" for task in creator.json()["tasks"])

    mismatch = api.get(
        "/dashboards/department", headers={"X-Assignment-Id": "a_self_p_lin"}
    )
    assert mismatch.status_code == 403


def test_department_dashboard_directions(api):
    api.login("p_zhou")
    consumer = api.get(
        "/dashboards/department?direction=consumer",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    ).json()
    metrics = {item["key"]: item for item in consumer["metrics"]}
    assert metrics["effective_runs"]["value"] == 5
    assert metrics["active_users"]["value"] == 2
    assert metrics["adopted_tools"]["value"] == 2
    assert metrics["coverage"]["value"] == 0.3333
    assert metrics["downloads"]["value"] == 3
    assert metrics["downloaders"]["value"] == 2
    assert metrics["contribution"]["value"] is None
    assert metrics["cross_dept_rate"]["data_status"] == "not_applicable"
    assert consumer["scope"]["label"] == "维护系统部及下级"

    provider = api.get(
        "/dashboards/department?direction=provider",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    ).json()
    provider_metrics = {item["key"]: item for item in provider["metrics"]}
    assert provider_metrics["effective_runs"]["value"] == 0
    # Coverage is a consumer-side ratio; provider direction marks it not applicable.
    assert provider_metrics["coverage"]["value"] is None
    assert provider_metrics["coverage"]["data_status"] == "not_applicable"


def test_organization_operations_and_platform(api):
    api.login("p_shen")
    organization = api.get(
        "/dashboards/organization", headers={"X-Assignment-Id": "a_shen_admin"}
    ).json()
    assert organization["scope"]["kind"] == "ROOT"
    compare_rows = organization["department_compare"]
    assert len(compare_rows) == 3
    # Provider-side sample is the number of distinct contributors, not users.
    # The seed fixture has 4 contributors in 路由器维护部 (below threshold 5).
    dev_row = next(row for row in compare_rows if row["department"]["id"] == "dep_dev")
    assert dev_row["data_status"] == "suppressed"
    assert dev_row["sample_size"] is None
    assert organization["metrics"][0]["value"] >= 5

    api.login("p_xu")
    operations = api.get(
        "/dashboards/operations", headers={"X-Assignment-Id": "a_xu_review"}
    ).json()
    operation_metrics = {item["key"]: item for item in operations["metrics"]}
    assert operation_metrics["pending_approvals"]["value"] == 1
    assert any(task["type"] == "APPROVAL" for task in operations["tasks"])

    api.login("p_zhao")
    platform = api.get(
        "/dashboards/platform", headers={"X-Assignment-Id": "a_zhao_platform"}
    )
    assert platform.status_code == 200
    platform_metrics = {row["key"]: row for row in platform.json()["metrics"]}
    assert platform_metrics["stats_delay_minutes"]["data_status"] == "not_connected"
    assert platform_metrics["service_status"]["data_status"] == "not_connected"
    assert platform_metrics["service_status"]["value"] is None
    assert platform_metrics["tracked_tools"]["value"] > 0


def test_rankings_rating_ties_and_suppression(api):
    api.login("p_zhou")
    rating = api.get(
        "/rankings?entity=tool&metric=rating_avg&period_mode=current"
    ).json()
    assert rating["items"]
    assert rating["items"][0]["tool"]["id"] == "t_figma"
    assert rating["items"][0]["value"] == 4.6
    assert rating["items"][0]["rank"] == 1
    assert all(item["review_count"] >= 5 for item in rating["items"])

    contribution = api.get(
        "/rankings?entity=tool&metric=contribution&period_mode=current"
    ).json()
    assert contribution["items"][0]["rank"] == 1
    values = [item["value"] for item in contribution["items"]]
    assert values == sorted(values, reverse=True)

    departments = api.get(
        "/rankings?entity=department&metric=coverage&period_mode=period"
    ).json()
    assert departments["items"]
    assert all(
        item["value"] is None
        and item["rank"] is None
        and item["data_status"] == "suppressed"
        for item in departments["items"]
    )


def test_rankings_require_permission(api):
    api.login("p_lin")
    denied = api.get("/rankings?entity=tool&metric=contribution")
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN"


def test_rankings_department_filter_respects_assignment_scope(api):
    api.login("p_zhou")
    allowed = api.get(
        "/rankings?entity=department&metric=contribution&department_id=dep_ops",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert allowed.status_code == 200, allowed.text
    denied = api.get(
        "/rankings?entity=department&metric=contribution&department_id=dep_dev",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "OUT_OF_SCOPE"


def test_statistics_components_and_scope(api):
    api.login("p_shen")
    response = api.get(
        "/statistics?metric=effective_runs&group_by=department",
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["value"] == body["numerator"]
    assert body["definition"]
    assert body["scope"]["kind"] == "ROOT"
    assert body["rows"]
    assert all("department" in row for row in body["rows"])
    assert body["data_status"] == "ok"

    missing = api.get("/statistics?metric=effective_runs")
    assert missing.status_code == 400
    assert missing.json()["code"] == "ASSIGNMENT_REQUIRED"

    unknown = api.get(
        "/statistics?metric=nope", headers={"X-Assignment-Id": "a_shen_admin"}
    )
    assert unknown.status_code == 422

    api.login("p_zhou")
    out_of_scope = api.get(
        "/statistics?metric=effective_runs&department_id=dep_dev",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert out_of_scope.status_code == 403
    assert out_of_scope.json()["code"] == "OUT_OF_SCOPE"


def test_openapi_is_published(api):
    response = api.client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/tools" in paths
    assert "/api/v1/dashboards/{template_key}" in paths
    assert "/api/v1/approvals/{approval_id}/decision" in paths
    assert len(paths) >= 50
