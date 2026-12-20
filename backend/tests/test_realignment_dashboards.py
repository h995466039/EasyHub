"""RA-04 and RA-06 dashboards: versions, feedback, flows, operations, apps and platform."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import event

from app.models import (
    AppRequestLog,
    Application,
    ApplicationGrant,
    Approval,
    Assignment,
    ReviewRevision,
    Role,
    ScoreEntry,
    Tool,
    Transfer,
    UsageConflict,
    UsageFact,
)
from app.seed import NOW as SEED_NOW
from app.timeutil import local, now_utc


def _bounds(app, before: int = 7, after: int = 1) -> tuple[str, str]:
    today = local(SEED_NOW, app.state.settings.time_zone).date()
    return (
        (today - timedelta(days=before)).isoformat(),
        (today + timedelta(days=after)).isoformat(),
    )


def _period_params(app, **extra) -> dict:
    start, end = _bounds(app)
    return {
        "period_mode": "custom",
        "from": start,
        "to": end,
        **extra,
    }


def _fact(
    *,
    fact_id: str,
    execution_id: str,
    tool_id: str = "t_sheet",
    version_id: str = "v_12",
    person_id: str = "p_zhou",
    provider_dept_id: str = "dep_dev",
    consumer_dept_id: str = "dep_ops",
    status: str = "accepted",
    occurred_at=None,
) -> UsageFact:
    return UsageFact(
        id=fact_id,
        org_id="org_1",
        execution_id=execution_id,
        type="USE_SUCCEEDED",
        tool_id=tool_id,
        version_id=version_id,
        person_id=person_id,
        channel="REST",
        occurred_at=occurred_at or (now_utc() - timedelta(minutes=20)),
        provider_dept_id=provider_dept_id,
        consumer_dept_id=consumer_dept_id,
        status=status,
    )


def test_creator_dashboard_versions_feedback_history_and_scope(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            ReviewRevision(
                id="rvh_dashboard_counterexample",
                review_id="rv_t_sheet_p_zhou",
                score=4,
                text="修订后的使用反馈",
                state="ACTIVE",
                version_id="v_12",
                actor_id="p_zhou",
                created_at=now_utc() - timedelta(minutes=10),
            )
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_lin")
    headers = {"X-Assignment-Id": "a_lin_creator"}
    response = api.get(
        "/dashboards/creator",
        params=_period_params(
            app, tool_id="t_sheet", version_id="v_12"
        ),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["selected_tool_id"] == "t_sheet"
    assert body["selected_version_id"] == "v_12"
    assert body["outcome"]["performance"]["scope"] == "version"
    assert {"v_12", "v_report", "v_code"} <= {
        row["id"] for row in body["versions"]
    }
    assert all(
        {"id", "tool_id", "semver", "state"} <= set(row)
        for row in body["versions"]
    )

    feedback = body["feedback"]
    assert feedback["received_total"] == len(feedback["received"])
    assert feedback["sent_total"] == len(feedback["sent"])
    assert "rv_t_sheet_p_zhou" in {
        row["id"] for row in feedback["received"]
    }
    received = next(
        row
        for row in feedback["received"]
        if row["id"] == "rv_t_sheet_p_zhou"
    )
    assert received["can_manage"] is True
    assert received["read_only"] is False
    assert received["maintainer"]["id"] == "p_lin"
    assert {entry["id"] for entry in received["history"]} >= {
        "rvh_t_sheet_p_zhou_1",
        "rvh_dashboard_counterexample",
    }
    assert {
        entry["review_id"] for entry in feedback["history"]
    } >= {"rv_t_sheet_p_zhou"}

    sent = next(
        row
        for row in feedback["sent"]
        if row["id"] == "rv_t_figma_p_lin"
    )
    assert sent["can_manage"] is False
    assert sent["read_only"] is True
    assert sent["maintainer"]["id"] == "p_liang"
    assert "history" not in sent

    only_version = api.get(
        "/dashboards/creator",
        params=_period_params(app, version_id="v_report"),
        headers=headers,
    )
    assert only_version.status_code == 200, only_version.text
    assert only_version.json()["selected_tool_id"] == "t_report"

    mismatch = api.get(
        "/dashboards/creator",
        params=_period_params(
            app, tool_id="t_sheet", version_id="v_report"
        ),
        headers=headers,
    )
    assert mismatch.status_code == 422

    out_of_scope = api.get(
        "/dashboards/creator",
        params=_period_params(
            app, tool_id="t_figma", version_id="v_figma"
        ),
        headers=headers,
    )
    assert out_of_scope.status_code == 422


def test_organization_flow_suppression_and_directory_minimum(api, app):
    session = app.state.session_factory()
    try:
        for index, person_id in enumerate(["p_xu", "p_s1", "p_s2"]):
            session.add(
                _fact(
                    fact_id=f"f_org_cross_{index}",
                    execution_id=f"org_flow_cross_{index}",
                    person_id=person_id,
                )
            )
        session.add(
            _fact(
                fact_id="f_org_fin_small",
                execution_id="org_flow_fin_small",
                tool_id="t_figma",
                version_id="v_figma",
                person_id="p_d1",
                consumer_dept_id="dep_fin",
            )
        )
        session.add(
            _fact(
                fact_id="f_org_internal",
                execution_id="org_flow_internal",
                tool_id="t_excel",
                version_id="v_excel",
                person_id="p_zhou",
                provider_dept_id="dep_ops",
                consumer_dept_id="dep_ops",
            )
        )
        report = session.get(Tool, "t_report")
        assert report is not None
        report.maintainer_id = "p_missing"
        session.add(
            Transfer(
                id="tr_dashboard_pending",
                org_id="org_1",
                tool_id="t_report",
                from_dept_id="dep_dev",
                to_dept_id="dep_ops",
                from_maintainer_id="p_lin",
                to_maintainer_id="p_sun",
                audience_mode="OWNER_ONLY",
                audience_department_ids=[],
                reason="补齐维护交接",
                state="PENDING_CONFIRM",
                created_by_id="p_shen",
                tool_revision_at_start=report.revision,
            )
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}
    params = _period_params(app, direction="provider")
    response = api.get(
        "/dashboards/organization", params=params, headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    flow = body["flow"]
    assert flow["cross_department_only"] is True
    assert flow["breakdown_status"] == "partial"
    assert flow["value"] is None and flow["active_users"] is None
    assert flow["data_status"] == "suppressed"
    assert "低样本" in flow["reason"]
    cross_ok = next(
        row
        for row in flow["rows"]
        if row["provider_department"]["id"] == "dep_dev"
        and row["consumer_department"]["id"] == "dep_ops"
    )
    assert cross_ok["data_status"] == "ok"
    assert cross_ok["value"] == 8
    assert cross_ok["sample_size"] == 5
    assert cross_ok["cross_department"] is True
    assert cross_ok["cross_label"] == "仅跨部门"
    suppressed = next(
        row
        for row in flow["rows"]
        if row["consumer_department"]["id"] == "dep_fin"
    )
    assert suppressed["data_status"] == "suppressed"
    assert suppressed["value"] is None and suppressed["sample_size"] is None
    assert not any(
        row["provider_department"]["id"] == "dep_ops"
        and row["consumer_department"]["id"] == "dep_ops"
        for row in flow["rows"]
    )

    maintenance = body["maintenance"]
    assert maintenance["has_directory_read"] is True
    assert maintenance["count"] == 1
    assert maintenance["pending_transfers"] == 1
    missing = next(
        row
        for row in maintenance["items"]
        if row["tool_id"] == "t_report"
    )
    assert missing["owner_department"]["id"] == "dep_dev"
    assert missing["pending_transfer"] is True
    assert maintenance["pending_transfer_items"][0]["tool_id"] == "t_report"
    assert maintenance["pending_transfer_items"][0]["to_maintainer"]["id"] == "p_sun"
    assert "tools.transfer" in missing["actions"]

    session = app.state.session_factory()
    try:
        role = session.get(Role, "r_admin")
        assert role is not None
        role.permission_keys = [
            key for key in role.permission_keys if key != "directory.read"
        ]
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    restricted = api.get(
        "/dashboards/organization", params=params, headers=headers
    )
    assert restricted.status_code == 200, restricted.text
    hidden = restricted.json()["maintenance"]
    assert hidden["has_directory_read"] is False
    assert hidden["count"] == 1
    assert hidden["pending_transfers"] == 1
    assert hidden["items"] == []
    assert hidden["pending_transfer_items"] == []
    assert hidden["breakdown_status"] == "partial"
    assert "不返回资源名称" in hidden["reason"]
    serialized = json.dumps(hidden, ensure_ascii=False)
    assert "t_report" not in serialized
    assert "智能周报助手" not in serialized


def test_operations_overdue_unknown_and_read_only_returned_tasks(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            Approval(
                id="ap_dashboard_unassigned",
                org_id="org_1",
                subject_type="VERSION",
                tool_id="t_pending",
                version_id="v_pending",
                submitted_by_id="p_sun",
                scope_kind="ROOT",
                scope_id="dep_root",
                scope_label="全组织",
                state="UNASSIGNED",
                revision=1,
            )
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_xu")
    headers = {"X-Assignment-Id": "a_xu_review"}
    response = api.get(
        "/dashboards/operations", headers=headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    metrics = {row["key"]: row for row in body["metrics"]}
    assert metrics["pending_approvals"]["value"] == 1
    assert metrics["unassigned_approvals"]["value"] == 1
    assert metrics["pending_transfers"]["value"] == 0
    assert metrics["overdue_approvals"]["value"] == 0
    assert metrics["overdue_approvals"]["data_status"] == "ok"
    approval_task = next(
        task for task in body["tasks"] if task["target_id"] == "ap_19"
    )
    assert approval_task["reviewer_status"] == "READY"
    assert approval_task["responsible_scope"] == "全组织"
    assert "approvals.decision" in approval_task["actions"]
    unassigned_task = next(
        task
        for task in body["tasks"]
        if task["target_id"] == "ap_dashboard_unassigned"
    )
    assert unassigned_task["type"] == "UNASSIGNED"
    assert unassigned_task["reviewer_status"] == "UNASSIGNED"
    assert unassigned_task["responsible_group"] == "全组织"
    assert unassigned_task["actions"] == []
    assert unassigned_task["reason"]
    returned_task = next(
        task
        for task in body["tasks"]
        if task["type"] == "RETURNED_VERSION"
        and task["target_id"] == "v_code_next"
    )
    assert returned_task["read_only"] is True
    assert returned_task["actions"] == []
    assert "只读" in returned_task["reason"]

    session = app.state.session_factory()
    try:
        approval = session.get(Approval, "ap_19")
        assert approval is not None
        approval.due_at = None
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    unknown_overdue = api.get(
        "/dashboards/operations", headers=headers
    )
    assert unknown_overdue.status_code == 200, unknown_overdue.text
    overdue = {
        row["key"]: row
        for row in unknown_overdue.json()["metrics"]
    }["overdue_approvals"]
    assert overdue["value"] is None
    assert overdue["data_status"] == "not_applicable"
    assert "未设置受理时限" in overdue["reason"]
    unknown_body = unknown_overdue.json()
    tracking = unknown_body["operations"]["deadline_tracking"]
    assert tracking["data_status"] == "not_applicable"
    assert tracking["with_deadline"] == 0
    assert tracking["overdue"] is None
    assert "未设置受理时限" in tracking["reason"]
    assert unknown_body["operations"]["overdue_count"] is None

    overdue_only = api.get(
        "/dashboards/operations",
        params={"ops_status": "overdue", "deadline": "overdue"},
        headers=headers,
    )
    assert overdue_only.status_code == 200, overdue_only.text
    overdue_payload = overdue_only.json()
    assert overdue_payload["tasks"] == []
    assert overdue_payload["operations"]["filters"]["status"] == "overdue"
    assert overdue_payload["operations"]["filters"]["deadline"] == "overdue"
    assert overdue_payload["operations"]["total_tasks"] > 0
    assert overdue_payload["operations"]["filtered_tasks"] == 0


def test_creator_adoption_current_contribution_and_maintainer_scope(api, app):
    api.login("p_lin")
    headers = {"X-Assignment-Id": "a_lin_creator"}
    params = _period_params(app)

    def dashboard(**extra):
        response = api.get(
            "/dashboards/creator",
            params={**params, **extra},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    all_works = dashboard()
    sheet = dashboard(tool_id="t_sheet")
    version = dashboard(tool_id="t_sheet", version_id="v_12")
    assert all_works["outcome"]["personal_contribution"]["value"] == (
        sheet["outcome"]["personal_contribution"]["value"]
    )
    assert version["outcome"]["personal_contribution"]["value"] == (
        sheet["outcome"]["personal_contribution"]["value"]
    )

    performance = version["outcome"]["performance"]
    assert performance["scope"] == "version"
    assert performance["data_status"] == "ok"
    assert performance["effective_runs"] == 3
    assert performance["active_users"] == 2
    adoption = version["outcome"]["adoption"]
    assert adoption["scope"] == "version"
    assert len(adoption["rows"]) == 1
    row = adoption["rows"][0]
    assert row["version_id"] == "v_12"
    assert row["tool_id"] == "t_sheet"
    assert row["is_current"] is True
    assert row["effective_runs"] == 3
    assert row["active_users"] == 2
    assert row["downloads"] == 3
    assert row["data_status"] == "ok"
    adoption_text = json.dumps(adoption, ensure_ascii=False)
    assert "p_zhou" not in adoption_text
    assert "p_sun" not in adoption_text

    tool_adoption = sheet["outcome"]["adoption"]
    assert tool_adoption["scope"] == "tool"
    assert all(
        item["tool_id"] == "t_sheet" for item in tool_adoption["rows"]
    )
    assert any(
        item["version_id"] == "v_12" for item in tool_adoption["rows"]
    )

    tool_contribution = sheet["outcome"]["tool_contribution"]
    assert tool_contribution["basis"] == "period"
    assert tool_contribution["current_basis"] == "current"
    assert tool_contribution["current_scope"] == "listed_tools"
    assert tool_contribution["current_value"] > tool_contribution["value"]

    unconnected = dashboard(tool_id="t_code")
    assert unconnected["outcome"]["performance"]["data_status"] == "not_connected"
    assert unconnected["outcome"]["performance"]["effective_runs"] is None
    unconnected_adoption = unconnected["outcome"]["adoption"]
    assert unconnected_adoption["data_status"] == "not_connected"
    code_row = next(
        item
        for item in unconnected_adoption["rows"]
        if item["version_id"] == "v_code"
    )
    assert code_row["effective_runs"] is None
    assert code_row["active_users"] is None
    assert code_row["data_status"] == "not_connected"
    assert "未观察到可验证使用回传" in code_row["reason"]

    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_sheet")
        assert tool is not None
        tool.status = "ARCHIVED"
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    archived = dashboard(tool_id="t_sheet")
    archived_contribution = archived["outcome"]["tool_contribution"]
    assert archived_contribution["value"] > 0
    assert archived_contribution["current_value"] == 0
    assert "不在架" in archived_contribution["current_reason"]
    assert archived_contribution["current_scope"] == "listed_tools"

    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_sheet")
        assert tool is not None
        tool.status = "LISTED"
        session.add(
            Assignment(
                id="a_sun_creator",
                org_id="org_1",
                person_id="p_sun",
                role_id="r_creator",
                scope_kind="SELF",
                scope_id="p_sun",
                scope_label="本人",
                valid_from=now_utc() - timedelta(days=10),
            )
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_sun")
    maintainer_headers = {"X-Assignment-Id": "a_sun_creator"}
    baseline = api.get(
        "/dashboards/creator",
        params=params,
        headers=maintainer_headers,
    )
    assert baseline.status_code == 200, baseline.text
    personal_before = baseline.json()["outcome"]["personal_contribution"]["value"]

    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_sheet")
        assert tool is not None
        tool.maintainer_id = "p_sun"
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    maintained = api.get(
        "/dashboards/creator",
        params={**params, "tool_id": "t_sheet"},
        headers=maintainer_headers,
    )
    assert maintained.status_code == 200, maintained.text
    maintained_body = maintained.json()
    assert maintained_body["outcome"]["tool_contribution"]["value"] == (
        tool_contribution["value"]
    )
    assert maintained_body["outcome"]["personal_contribution"]["value"] == (
        personal_before
    )
    assert maintained_body["outcome"]["performance"]["effective_runs"] == 3


def test_operations_status_deadline_filters_and_missing_maintainer(api, app):
    session = app.state.session_factory()
    try:
        report = session.get(Tool, "t_report")
        json_tool = session.get(Tool, "t_json")
        assert report is not None and json_tool is not None
        report.maintainer_id = "p_missing"
        session.add_all(
            [
                Approval(
                    id="ap_dash_overdue",
                    org_id="org_1",
                    subject_type="VERSION",
                    tool_id="t_pending",
                    version_id="v_pending",
                    submitted_by_id="p_sun",
                    scope_kind="ROOT",
                    scope_id="dep_root",
                    scope_label="全组织",
                    state="OPEN",
                    due_at=now_utc() - timedelta(hours=2),
                    revision=1,
                ),
                Approval(
                    id="ap_dash_nodue",
                    org_id="org_1",
                    subject_type="VERSION",
                    tool_id="t_report",
                    version_id="v_report",
                    submitted_by_id="p_lin",
                    scope_kind="ROOT",
                    scope_id="dep_root",
                    scope_label="全组织",
                    state="OPEN",
                    due_at=None,
                    revision=1,
                ),
                Approval(
                    id="ap_dash_unassigned",
                    org_id="org_1",
                    subject_type="VERSION",
                    tool_id="t_pending",
                    version_id="v_pending",
                    submitted_by_id="p_sun",
                    scope_kind="ROOT",
                    scope_id="dep_root",
                    scope_label="全组织",
                    state="UNASSIGNED",
                    due_at=None,
                    revision=1,
                ),
                Transfer(
                    id="tr_dash_filter",
                    org_id="org_1",
                    tool_id="t_json",
                    from_dept_id="dep_dev",
                    to_dept_id="dep_ops",
                    from_maintainer_id="p_qi",
                    to_maintainer_id="p_sun",
                    audience_mode="OWNER_TREE",
                    audience_department_ids=[],
                    reason="运营接手",
                    state="PENDING_CONFIRM",
                    created_by_id="p_shen",
                    tool_revision_at_start=json_tool.revision,
                ),
            ]
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}

    def operations(**extra):
        response = api.get(
            "/dashboards/operations",
            params=extra or None,
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    body = operations()
    metric_map = {row["key"]: row for row in body["metrics"]}
    assert metric_map["pending_approvals"]["value"] == 3
    assert metric_map["unassigned_approvals"]["value"] == 1
    assert metric_map["overdue_approvals"]["value"] == 1
    assert metric_map["missing_maintainers"]["value"] == 1
    ops = body["operations"]
    assert ops["total_tasks"] == 7
    assert ops["filtered_tasks"] == 7
    assert ops["missing_maintainers"] == 1
    assert ops["overdue_known"] is True
    assert ops["deadline_tracking"] == {
        "total": 4,
        "with_deadline": 2,
        "without_deadline": 2,
        "overdue": 1,
        "data_status": "ok",
        "reason": None,
    }
    tasks_by_target = {task["target_id"]: task for task in body["tasks"]}
    future_task = tasks_by_target["ap_19"]
    assert future_task["overdue"] is False
    assert future_task["deadline_status"] == "OPEN"
    assert "pending" in future_task["status_groups"]
    assert future_task["status_group"] == "pending"
    assert future_task["responsible_group"] == "全组织"
    overdue_task = tasks_by_target["ap_dash_overdue"]
    assert overdue_task["overdue"] is True
    assert overdue_task["deadline_status"] == "OVERDUE"
    assert {"pending", "overdue"} <= set(overdue_task["status_groups"])
    no_due_task = tasks_by_target["ap_dash_nodue"]
    assert no_due_task["due_at"] is None
    assert no_due_task["overdue"] is None
    assert no_due_task["deadline_status"] == "NO_DEADLINE"
    unassigned_task = tasks_by_target["ap_dash_unassigned"]
    assert "unassigned" in unassigned_task["status_groups"]
    assert unassigned_task["responsible_group"] == "全组织"
    missing_task = tasks_by_target["t_report"]
    assert missing_task["type"] == "MISSING_MAINTAINER"
    assert missing_task["missing_maintainer"] is True
    assert missing_task["owner_department"]["id"] == "dep_dev"
    assert missing_task["responsible_group"] == "路由器维护部"
    assert "tools.transfer" in missing_task["actions"]

    pending_body = operations(ops_status="pending")
    assert {
        task["target_id"] for task in pending_body["tasks"]
    } == {"ap_19", "ap_dash_overdue", "ap_dash_nodue"}
    assert all(
        "pending" in task["status_groups"] for task in pending_body["tasks"]
    )
    assert pending_body["operations"]["filtered_tasks"] == 3
    assert pending_body["operations"]["total_tasks"] == 7
    assert {
        row["key"]: row["value"] for row in pending_body["metrics"]
    }["pending_approvals"] == 3

    unassigned_body = operations(ops_status="unassigned")
    assert [task["target_id"] for task in unassigned_body["tasks"]] == [
        "ap_dash_unassigned"
    ]
    overdue_body = operations(ops_status="overdue")
    assert [task["target_id"] for task in overdue_body["tasks"]] == [
        "ap_dash_overdue"
    ]
    returned_body = operations(ops_status="returned")
    assert {
        task["target_id"] for task in returned_body["tasks"]
    } == {"v_code_next"}
    transfer_body = operations(ops_status="transfer")
    assert [task["target_id"] for task in transfer_body["tasks"]] == [
        "tr_dash_filter"
    ]
    missing_body = operations(ops_status="missing_maintainer")
    assert [task["target_id"] for task in missing_body["tasks"]] == [
        "t_report"
    ]
    has_due_body = operations(deadline="has_due")
    assert {
        task["target_id"] for task in has_due_body["tasks"]
    } == {"ap_19", "ap_dash_overdue"}
    no_due_body = operations(deadline="no_due")
    assert len(no_due_body["tasks"]) == 5
    assert all(task["due_at"] is None for task in no_due_body["tasks"])
    intersection = operations(
        ops_status="unassigned",
        deadline="has_due",
    )
    assert intersection["tasks"] == []
    assert intersection["operations"]["filtered_tasks"] == 0
    assert intersection["operations"]["total_tasks"] == 7

    invalid = api.get(
        "/dashboards/operations",
        params={"ops_status": "unknown"},
        headers=headers,
    )
    assert invalid.status_code == 422


def test_operations_missing_maintainer_directory_redaction(api, app):
    session = app.state.session_factory()
    try:
        report = session.get(Tool, "t_report")
        assert report is not None
        report.maintainer_id = "p_missing"
        session.add_all(
            [
                Approval(
                    id="ap_dash_hidden_missing",
                    org_id="org_1",
                    subject_type="VERSION",
                    tool_id="t_report",
                    version_id="v_report",
                    submitted_by_id="p_lin",
                    scope_kind="ROOT",
                    scope_id="dep_root",
                    scope_label="全组织",
                    state="OPEN",
                    due_at=now_utc() + timedelta(days=1),
                    revision=1,
                ),
                Transfer(
                    id="tr_dash_hidden_missing",
                    org_id="org_1",
                    tool_id="t_report",
                    from_dept_id="dep_dev",
                    to_dept_id="dep_ops",
                    from_maintainer_id="p_lin",
                    to_maintainer_id="p_sun",
                    audience_mode="OWNER_ONLY",
                    audience_department_ids=[],
                    reason="补齐维护",
                    state="PENDING_CONFIRM",
                    created_by_id="p_shen",
                    tool_revision_at_start=report.revision,
                ),
            ]
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}
    visible = api.get(
        "/dashboards/operations",
        params={"ops_status": "missing_maintainer"},
        headers=headers,
    )
    assert visible.status_code == 200, visible.text
    visible_body = visible.json()
    missing_task = next(
        task
        for task in visible_body["tasks"]
        if task["type"] == "MISSING_MAINTAINER"
    )
    assert missing_task["tool_id"] == "t_report"
    assert "智能周报助手" in missing_task["title"]
    assert "tools.transfer" in missing_task["actions"]
    assert visible_body["operations"]["missing_maintainer_data"][
        "has_directory_read"
    ] is True

    session = app.state.session_factory()
    try:
        role = session.get(Role, "r_admin")
        assert role is not None
        role.permission_keys = [
            key for key in role.permission_keys if key != "directory.read"
        ]
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    restricted = api.get(
        "/dashboards/operations",
        headers=headers,
    )
    assert restricted.status_code == 200, restricted.text
    restricted_body = restricted.json()
    missing_data = restricted_body["operations"]["missing_maintainer_data"]
    assert missing_data["count"] == 1
    assert missing_data["has_directory_read"] is False
    assert missing_data["detail_status"] == "redacted"
    assert missing_data["breakdown_status"] == "partial"
    assert "不返回资源名称" in missing_data["reason"]
    assert {
        row["key"]: row["value"] for row in restricted_body["metrics"]
    }["missing_maintainers"] == 1
    serialized = json.dumps(restricted_body, ensure_ascii=False)
    assert "t_report" not in serialized
    assert "智能周报助手" not in serialized
    assert "ap_dash_hidden_missing" not in serialized
    assert "tr_dash_hidden_missing" not in serialized

    filtered = api.get(
        "/dashboards/operations",
        params={"ops_status": "missing_maintainer"},
        headers=headers,
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["tasks"] == []


def test_application_dashboard_filters_failures_and_ownership(api, app):
    api.login("p_he")
    headers = {"X-Assignment-Id": "a_he_app"}
    params = _period_params(app)

    def dashboard(**extra):
        response = api.get(
            "/dashboards/application",
            params={**params, **extra},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    no_sample = dashboard()
    metrics = {row["key"]: row for row in no_sample["metrics"]}
    assert metrics["app_requests"]["value"] == 0
    assert metrics["success_rate"]["value"] is None
    assert metrics["p95_ms"]["value"] is None
    assert metrics["active_apps"]["value"] == 1
    assert no_sample["data_status"] == "ok"
    assert no_sample["applications_total"] == 1
    app_row = no_sample["applications"][0]
    assert app_row["id"] == "app_1"
    assert app_row["connected"] is True
    assert app_row["request_count"] == 0
    assert app_row["success_rate"] is None
    assert app_row["p95_ms"] is None
    assert {row["channel"] for row in app_row["channels"]} == {"REST", "MCP"}
    assert all(
        row["request_count"] == 0 and row["success_rate"] is None
        for row in app_row["channels"]
    )

    session = app.state.session_factory()
    try:
        session.add_all(
            [
                AppRequestLog(
                    id="arl_dashboard_rest_ok",
                    org_id="org_1",
                    app_id="app_1",
                    method="GET",
                    path="/api/v1/tools",
                    channel="REST",
                    status_code=200,
                    success=True,
                    duration_ms=10,
                    created_at=now_utc() - timedelta(minutes=5),
                ),
                AppRequestLog(
                    id="arl_dashboard_mcp_fail",
                    org_id="org_1",
                    app_id="app_1",
                    method="POST",
                    path="/mcp",
                    channel="MCP",
                    status_code=200,
                    success=False,
                    duration_ms=200,
                    created_at=now_utc() - timedelta(minutes=4),
                ),
            ]
        )
        other = Application(
            id="app_dashboard_other",
            org_id="org_1",
            owner_id="p_sun",
            department_id="dep_ops",
            name="他人的应用",
            purpose="不可被何川读取",
            status="ACTIVE",
            api_key_hash="dashboard_other_hash",
            scopes=["tools.read"],
        )
        pending = Application(
            id="app_dashboard_pending",
            org_id="org_1",
            owner_id="p_he",
            department_id="dep_dev",
            name="待批准应用",
            purpose="待批期间不得计入连接请求",
            status="PENDING",
            api_key_hash="dashboard_pending_hash",
            scopes=["tools.read"],
        )
        session.add_all([other, pending])
        session.flush()
        session.add_all(
            [
                ApplicationGrant(
                    id="ag_dashboard_other",
                    org_id="org_1",
                    app_id=other.id,
                    scopes=["tools.read"],
                    audience_mode="OWNER_TREE",
                    audience_department_ids=[],
                    delegation_mode="NONE",
                    status="ACTIVE",
                ),
                ApplicationGrant(
                    id="ag_dashboard_pending",
                    org_id="org_1",
                    app_id=pending.id,
                    scopes=["tools.read"],
                    audience_mode="OWNER_TREE",
                    audience_department_ids=[],
                    delegation_mode="NONE",
                    status="ACTIVE",
                ),
                AppRequestLog(
                    id="arl_dashboard_other",
                    org_id="org_1",
                    app_id=other.id,
                    method="GET",
                    path="/api/v1/tools",
                    channel="REST",
                    status_code=200,
                    success=True,
                    duration_ms=30,
                    created_at=now_utc() - timedelta(minutes=3),
                ),
                AppRequestLog(
                    id="arl_dashboard_pending",
                    org_id="org_1",
                    app_id=pending.id,
                    method="GET",
                    path="/api/v1/tools",
                    channel="REST",
                    status_code=500,
                    success=False,
                    duration_ms=500,
                    created_at=now_utc() - timedelta(minutes=2),
                ),
            ]
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    active = dashboard()
    metrics = {row["key"]: row for row in active["metrics"]}
    assert metrics["app_requests"]["value"] == 2
    assert metrics["success_rate"]["value"] == 0.5
    assert metrics["p95_ms"]["value"] == 200
    assert metrics["active_apps"]["value"] == 1
    assert {row["id"] for row in active["applications"]} == {
        "app_1",
        "app_dashboard_pending",
    }
    active_app = next(
        row for row in active["applications"] if row["id"] == "app_1"
    )
    assert active_app["connected"] is True
    assert active_app["request_count"] == 2
    assert active_app["failure_count"] == 1
    assert active_app["failure_summary"] == [
        {"reason": "MCP 业务拒绝", "count": 1}
    ]
    assert active_app["recent_failures"][0]["path"] == "/mcp"
    assert active_app["recent_failures"][0]["channel"] == "MCP"
    channels = {row["channel"]: row for row in active_app["channels"]}
    assert channels["REST"]["request_count"] == 1
    assert channels["REST"]["success_rate"] == 1
    assert channels["MCP"]["request_count"] == 1
    assert channels["MCP"]["success_rate"] == 0
    assert channels["MCP"]["p95_ms"] == 200
    assert channels["MCP"]["failure_count"] == 1
    pending_row = next(
        row
        for row in active["applications"]
        if row["id"] == "app_dashboard_pending"
    )
    assert pending_row["connected"] is False
    assert pending_row["request_count"] is None
    assert pending_row["expiry_status"] == "PENDING"
    assert pending_row["connected_reason"] == "应用尚未完成独立批准"

    mcp_only = dashboard(channel="MCP")
    mcp_metrics = {row["key"]: row for row in mcp_only["metrics"]}
    assert mcp_metrics["app_requests"]["value"] == 1
    assert mcp_metrics["success_rate"]["value"] == 0
    mcp_app = next(
        row for row in mcp_only["applications"] if row["id"] == "app_1"
    )
    assert mcp_app["request_count"] == 1
    assert {row["channel"] for row in mcp_app["channels"]} == {"MCP"}
    assert mcp_only["channels"][0]["channel"] == "MCP"

    success_only = dashboard(result="success")
    assert {
        row["key"]: row["value"]
        for row in success_only["metrics"]
    }["app_requests"] == 1
    success_app = next(
        row
        for row in success_only["applications"]
        if row["id"] == "app_1"
    )
    assert success_app["failure_count"] == 0
    assert success_app["failure_summary"] == []

    expiry_active = dashboard(expiry="active")
    assert [row["id"] for row in expiry_active["applications"]] == ["app_1"]
    expiry_expiring = dashboard(expiry="expiring")
    assert expiry_expiring["applications"] == []
    assert expiry_expiring["applications_total"] == 0
    pending_only = dashboard(application_status="PENDING")
    assert [row["id"] for row in pending_only["applications"]] == [
        "app_dashboard_pending"
    ]
    own_app = dashboard(app_id="app_1")
    assert own_app["applications_total"] == 1
    assert own_app["applications"][0]["id"] == "app_1"
    denied_app = api.get(
        "/dashboards/application",
        params={**params, "app_id": "app_dashboard_other"},
        headers=headers,
    )
    assert denied_app.status_code == 422

    session = app.state.session_factory()
    try:
        application = session.get(Application, "app_1")
        assert application is not None
        application.status = "PAUSED"
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()
    paused = dashboard()
    assert paused["data_status"] == "not_connected"
    assert {
        row["key"]: row
        for row in paused["metrics"]
    }["app_requests"]["value"] is None
    paused_app = next(
        row for row in paused["applications"] if row["id"] == "app_1"
    )
    assert paused_app["connected"] is False
    assert paused_app["request_count"] is None
    assert paused_app["connected_reason"] == "应用已暂停"
    assert paused_app["expiry_status"] == "PAUSED"

    session = app.state.session_factory()
    try:
        application = session.get(Application, "app_1")
        grant = session.get(ApplicationGrant, "ag_1")
        assert application is not None and grant is not None
        application.status = "ACTIVE"
        grant.valid_to = now_utc() - timedelta(minutes=1)
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()
    expired = dashboard(expiry="expired")
    assert expired["data_status"] == "not_connected"
    assert [row["id"] for row in expired["applications"]] == ["app_1"]
    expired_app = expired["applications"][0]
    assert expired_app["connected"] is False
    assert expired_app["expired"] is True
    assert expired_app["expiry_status"] == "EXPIRED"
    assert "到期" in expired_app["renewal_hint"]
    assert expired_app["connected_reason"] == "应用或授权已到期"


def test_platform_pending_review_sources_and_audit_split(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            _fact(
                fact_id="f_platform_existing",
                execution_id="platform_existing_execution",
            )
        )
        session.add(
            _fact(
                fact_id="f_platform_pending",
                execution_id="platform_pending_execution",
                status="pending_review",
            )
        )
        session.add(
            UsageConflict(
                id="uc_platform_pending",
                org_id="org_1",
                app_id="app_1",
                event_id="evt_platform_conflict",
                execution_id="platform_conflict_execution",
                tool_id="t_sheet",
                version_id="v_12",
                person_id="p_zhou",
                type="USE_SUCCEEDED",
                occurred_at=now_utc() - timedelta(minutes=15),
                existing_fact_id="f_platform_existing",
                conflict_kind="EXECUTION_CONFLICT",
                payload={},
                status="pending_review",
            )
        )
        role = session.get(Role, "r_platform")
        assert role is not None
        role.permission_keys = [
            key for key in role.permission_keys if key != "audit.read"
        ]
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_zhao")
    headers = {"X-Assignment-Id": "a_zhao_platform"}
    response = api.get("/dashboards/platform", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    metrics = {row["key"]: row for row in body["metrics"]}
    assert metrics["pending_exceptions"]["value"] == 1
    assert metrics["pending_conflicts"]["value"] == 1
    assert metrics["pending_exceptions"]["data_status"] == "ok"
    assert metrics["service_status"]["value"] is None
    assert metrics["service_status"]["data_status"] == "not_connected"
    platform = body["platform"]
    assert platform["audit_access"] is False
    assert platform["can_resolve_exceptions"] is True
    assert platform["pending_exceptions"] == 1
    assert platform["pending_conflicts"] == 1
    sources = {row["key"]: row for row in platform["sources"]}
    assert sources["service"]["status"] == "not_connected"
    assert sources["service"]["value"] is None
    assert sources["usage_exceptions"]["value"] == 1
    assert sources["usage_conflicts"]["value"] == 1
    assert sources["tracked_tools"]["value"] > 0
    assert body["monitoring"]["status"] == "not_connected"

    queue = api.get("/usage-exceptions", headers=headers)
    assert queue.status_code == 200, queue.text
    payload = queue.json()
    assert payload["pending_fact_total"] == 1
    assert payload["pending_conflict_total"] == 1
    assert "f_platform_pending" in {
        row["id"] for row in payload["items"]
    }
    assert "uc_platform_pending" in {
        row["id"] for row in payload["conflicts"]
    }


def test_dashboard_drill_targets_inherit_filters_and_require_statistics(api, app):
    api.login("p_zhou")
    headers = {"X-Assignment-Id": "a_zhou_ops"}
    response = api.get(
        "/dashboards/department",
        params=_period_params(
            app,
            direction="consumer",
            tool_id="t_sheet",
            version_id="v_12",
            domain_id="domain_data",
        ),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    metrics = {row["key"]: row for row in body["metrics"]}
    target = metrics["effective_runs"]["drill_target"]
    assert target["view"] == "statistics"
    assert target["metric"] == "effective_runs"
    assert target["group_by"] == "tool"
    assert target["direction"] == "consumer"
    assert target["from"] == body["from"]
    assert target["to"] == body["to"]
    assert target["time_zone"] == body["time_zone"]
    assert target["filters"] == {
        "tool_id": "t_sheet",
        "version_id": "v_12",
        "domain_id": "domain_data",
    }
    assert metrics["coverage"]["drill_target"]["filters"] == target["filters"]
    assert "drill_target" not in metrics["contribution"]

    provider_response = api.get(
        "/dashboards/department",
        params=_period_params(
            app,
            direction="provider",
            tool_id="t_sheet",
            version_id="v_12",
            domain_id="domain_data",
        ),
        headers=headers,
    )
    assert provider_response.status_code == 200, provider_response.text
    provider_metrics = {
        row["key"]: row for row in provider_response.json()["metrics"]
    }
    assert (
        provider_metrics["contribution"]["drill_target"]["group_by"]
        == "department"
    )

    # Inconsistent filter combinations are rejected instead of silently ignored.
    bad = api.get(
        "/dashboards/department",
        params=_period_params(
            app,
            direction="consumer",
            tool_id="t_sheet",
            version_id="v_report",
        ),
        headers=headers,
    )
    assert bad.status_code == 422, bad.text
    bad_domain = api.get(
        "/dashboards/department",
        params=_period_params(
            app,
            direction="consumer",
            tool_id="t_code",
            domain_id="domain_data",
        ),
        headers=headers,
    )
    assert bad_domain.status_code == 422, bad_domain.text

    personal = api.get(
        "/dashboards/personal",
        params=_period_params(app),
        headers={"X-Assignment-Id": "a_self_p_zhou"},
    )
    assert personal.status_code == 200, personal.text
    personal_metrics = {row["key"]: row for row in personal.json()["metrics"]}
    assert personal_metrics["contribution"]["drill_target"]["view"] == "me_contributions"
    assert personal_metrics["favorites"]["drill_target"] == {
        "view": "workspace",
        "section": "favorites",
    }
    assert personal_metrics["reviews_given"]["drill_target"] == {
        "view": "workspace",
        "section": "reviews",
    }

    api.login("p_lin")
    creator = api.get(
        "/dashboards/creator",
        params=_period_params(app, tool_id="t_sheet"),
        headers={"X-Assignment-Id": "a_lin_creator"},
    )
    assert creator.status_code == 200, creator.text
    creator_body = creator.json()
    creator_metrics = {row["key"]: row for row in creator_body["metrics"]}
    creator_target = creator_metrics["contribution"]["drill_target"]
    assert creator_target == {
        "view": "me_contributions",
        "from": creator_body["from"],
        "to": creator_body["to"],
        "time_zone": creator_body["time_zone"],
    }

    api.login("p_zhou")
    session = app.state.session_factory()
    try:
        role = session.get(Role, "r_lead")
        assert role is not None
        role.permission_keys = [
            key for key in role.permission_keys if key != "statistics.read"
        ]
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()
    without_permission = api.get(
        "/dashboards/department",
        params=_period_params(app, direction="consumer"),
        headers=headers,
    )
    assert without_permission.status_code == 200, without_permission.text
    assert all(
        "drill_target" not in metric
        for metric in without_permission.json()["metrics"]
    )

    api.login("p_he")
    application = api.get(
        "/dashboards/application",
        params=_period_params(app),
        headers={"X-Assignment-Id": "a_he_app"},
    )
    assert application.status_code == 200, application.text
    assert all(
        "drill_target" not in metric
        for metric in application.json()["metrics"]
    )


def test_platform_distribution_anomalies_only_counts_server_delivery_failures(api, app):
    session = app.state.session_factory()
    try:
        base = now_utc() - timedelta(minutes=30)
        session.add_all(
            [
                AppRequestLog(
                    id="arl_dist_download_500",
                    org_id="org_1",
                    app_id="app_1",
                    method="GET",
                    path="/api/v1/downloads/dl_missing/content",
                    channel="REST",
                    status_code=500,
                    success=False,
                    duration_ms=18,
                    person_id="p_zhou",
                    created_at=base,
                ),
                AppRequestLog(
                    id="arl_dist_link_503",
                    org_id="org_1",
                    app_id="app_1",
                    method="POST",
                    path="/api/v1/tools/t_sheet/link-opens",
                    channel="REST",
                    status_code=503,
                    success=False,
                    duration_ms=22,
                    person_id="p_zhou",
                    created_at=base + timedelta(minutes=1),
                ),
                AppRequestLog(
                    id="arl_non_distribution_500",
                    org_id="org_1",
                    app_id="app_1",
                    method="GET",
                    path="/api/v1/tools",
                    channel="REST",
                    status_code=500,
                    success=False,
                    duration_ms=12,
                    created_at=base + timedelta(minutes=2),
                ),
                AppRequestLog(
                    id="arl_distribution_403",
                    org_id="org_1",
                    app_id="app_1",
                    method="GET",
                    path="/api/v1/downloads/dl_denied/content",
                    channel="MCP",
                    status_code=403,
                    success=False,
                    duration_ms=8,
                    created_at=base + timedelta(minutes=3),
                ),
            ]
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_zhao")
    response = api.get(
        "/dashboards/platform",
        params=_period_params(app),
        headers={"X-Assignment-Id": "a_zhao_platform"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    platform = body["platform"]
    sources = {row["key"]: row for row in platform["sources"]}
    card = sources["distribution_anomalies"]
    assert card["status"] == "partial"
    assert card["value"] == 2
    assert card["sampled_at"] is not None
    assert "REST/MCP" in card["source"]
    block = platform["distribution_anomalies"]
    assert block["count"] == 2
    assert block["data_status"] == "partial"
    assert block["covered_channels"] == ["REST", "MCP"]
    assert block["uncovered_channels"] == ["WEB"]
    assert block["window_from"] == body["from"]
    assert block["window_to"] == body["to"]
    assert body["monitoring"]["status"] == "not_connected"


def test_statistics_monitor_metrics_and_tracked_tools_are_explicit(api, app):
    api.login("p_zhou")
    headers = {"X-Assignment-Id": "a_zhou_ops"}
    expected_reasons = {
        "stats_delay_minutes": "统计投影延迟",
        "queue_depth": "队列",
        "service_status": "服务健康",
    }
    for metric, reason_fragment in expected_reasons.items():
        response = api.get(
            "/statistics",
            params=_period_params(app, metric=metric),
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["value"] is None
        assert body["data_status"] == "not_connected"
        assert reason_fragment in body["reason"]

    summary = api.get(
        "/statistics",
        params=_period_params(app, metric="tracked_tools"),
        headers=headers,
    )
    assert summary.status_code == 200, summary.text
    summary_body = summary.json()
    assert summary_body["data_status"] == "ok"
    assert summary_body["value"] > 0
    assert summary_body["numerator"] == summary_body["value"]
    assert summary_body["sample_size"] == summary_body["value"]

    by_tool = api.get(
        "/statistics",
        params=_period_params(app, metric="tracked_tools", group_by="tool"),
        headers=headers,
    )
    assert by_tool.status_code == 200, by_tool.text
    rows = by_tool.json()["rows"]
    assert len(rows) == summary_body["value"]
    assert all(row["value"] == 1 and row["data_status"] == "ok" for row in rows)

    by_domain = api.get(
        "/statistics",
        params=_period_params(app, metric="tracked_tools", group_by="domain"),
        headers=headers,
    )
    assert by_domain.status_code == 200, by_domain.text
    assert sum(row["value"] for row in by_domain.json()["rows"]) == summary_body["value"]

    filtered_domain = api.get(
        "/statistics",
        params=_period_params(
            app,
            metric="tracked_tools",
            domain_id="domain_data",
        ),
        headers=headers,
    )
    assert filtered_domain.status_code == 200, filtered_domain.text
    filtered_body = filtered_domain.json()
    assert filtered_body["data_status"] == "ok"
    assert filtered_body["value"] == 1
    assert sum(
        row["value"]
        for row in api.get(
            "/statistics",
            params=_period_params(
                app,
                metric="tracked_tools",
                group_by="domain",
                domain_id="domain_data",
            ),
            headers=headers,
        ).json()["rows"]
    ) == filtered_body["value"]

    for group_by in ("day", "flow"):
        invalid_group = api.get(
            "/statistics",
            params=_period_params(
                app,
                metric="tracked_tools",
                group_by=group_by,
            ),
            headers=headers,
        )
        assert invalid_group.status_code == 422, invalid_group.text

    personal_only = api.get(
        "/statistics",
        params=_period_params(app, metric="favorites"),
        headers=headers,
    )
    assert personal_only.status_code == 422, personal_only.text


def test_filtered_dashboard_sql_is_bounded_and_uses_version_snapshot_domain(
    api, app
):
    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}
    params = _period_params(
        app,
        direction="provider",
        tool_id="t_sheet",
        version_id="v_12",
        domain_id="domain_data",
    )

    def counted_response():
        app.state.cache.clear()
        statements: list[str] = []

        def capture(_conn, _cursor, statement, _params, _context, _executemany):
            statements.append(statement)

        event.listen(app.state.engine, "before_cursor_execute", capture)
        try:
            response = api.get(
                "/dashboards/organization",
                params=params,
                headers=headers,
            )
        finally:
            event.remove(app.state.engine, "before_cursor_execute", capture)
        assert response.status_code == 200, response.text
        metrics = {
            row["key"]: row for row in response.json()["metrics"]
        }
        return metrics, statements

    before, before_statements = counted_response()
    before_runs = before["effective_runs"]["value"]
    before_contribution = before["contribution"]["value"]

    occurred_at = now_utc() - timedelta(minutes=15)
    session = app.state.session_factory()
    try:
        for index in range(20):
            session.add(
                _fact(
                    fact_id=f"f_filtered_batch_{index}",
                    execution_id=f"filtered_batch_{index}",
                    occurred_at=occurred_at,
                )
            )
            session.add(
                ScoreEntry(
                    id=f"sc_filtered_batch_{index}",
                    org_id="org_1",
                    person_id="p_zhou",
                    tool_id="t_sheet",
                    department_id="dep_dev",
                    department_path_ids=["dep_root", "dep_dev"],
                    reason="FAVORITE",
                    delta=1,
                    cause_id=f"filtered_batch_{index}",
                    occurred_at=occurred_at,
                )
            )
        session.commit()
    finally:
        session.close()

    after, after_statements = counted_response()
    assert after["effective_runs"]["value"] == before_runs + 20
    assert after["contribution"]["value"] == before_contribution + 20
    assert len(after_statements) == len(before_statements)
    assert len(after_statements) < 80
