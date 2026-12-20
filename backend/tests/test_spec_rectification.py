"""Regression coverage for the 2026-12-19 product-review rectification."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

from tests.utils import etag


def _assignment_root_reviewer(api) -> str:
    api.login("p_shen")
    created = api.post(
        "/assignments",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={
            "person_id": "p_chen",
            "role_id": "r_reviewer",
            "scope_kind": "ROOT",
            "scope_id": "dep_root",
            "include_descendants": True,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_dual_assignment_review_queue_detail_decision_and_audit(api, app):
    root_assignment = _assignment_root_reviewer(api)
    api.login("p_chen")
    me = api.get("/me").json()
    contexts = {item["assignment_id"]: item for item in me["contexts"]}
    assert "a_chen_review" in contexts and root_assignment in contexts
    assert contexts[root_assignment]["scope_kind"] == "ROOT"
    assert "release.review" in contexts[root_assignment]["capabilities"]

    # ap_19 is a ROOT-scope submission; the department assignment cannot see it.
    department_queue = api.get(
        "/approvals?state=OPEN", headers={"X-Assignment-Id": "a_chen_review"}
    )
    assert department_queue.status_code == 200
    assert "ap_19" not in [item["id"] for item in department_queue.json()["items"]]

    root_queue = api.get(
        "/approvals?state=OPEN", headers={"X-Assignment-Id": root_assignment}
    )
    assert root_queue.status_code == 200, root_queue.text
    assert "ap_19" in [item["id"] for item in root_queue.json()["items"]]
    detail = api.get(
        "/approvals/ap_19", headers={"X-Assignment-Id": root_assignment}
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["review_assignment"]["id"] == root_assignment
    assert detail.json()["assignment_id"] == root_assignment

    denied_detail = api.get(
        "/approvals/ap_19", headers={"X-Assignment-Id": "a_chen_review"}
    )
    assert denied_detail.status_code == 403
    denied_decision = api.post(
        "/approvals/ap_19/decision",
        headers={"X-Assignment-Id": "a_chen_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert denied_decision.status_code == 403

    approved = api.post(
        "/approvals/ap_19/decision",
        headers={"X-Assignment-Id": root_assignment, "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["assignment_id"] == root_assignment
    assert body["subject_type"] == "VERSION"
    assert body["decided_at"]

    session = app.state.session_factory()
    try:
        from app.models import Audit

        audit_row = (
            session.query(Audit)
            .filter(Audit.action == "approval.approve")
            .order_by(Audit.occurred_at.desc())
            .first()
        )
        assert audit_row is not None
        assert audit_row.assignment_id == root_assignment
        assert audit_row.actor_snapshot.get("id") == "p_chen"
    finally:
        session.close()


def test_audience_summary_reports_strict_policy_without_inherited_readers(api):
    api.login("p_zhou")
    detail = api.get("/tools/t_sheet").json()
    summary = detail["audience"]["summary"]
    assert summary["mode"] == "SELECTED"
    direct_ids = {item["id"] for item in summary["direct_departments"]}
    inherited_ids = {item["id"] for item in summary["inherited_departments"]}
    assert direct_ids == {"dep_dev", "dep_ops"}
    assert inherited_ids == set()
    assert "dep_fin" not in direct_ids | inherited_ids
    assert summary["policy_version"] == "D1-strict-v1"
    assert summary["inheritance_policy"] == "strict"
    assert summary["has_inherited_readers"] is False
    assert summary["inherited_label"] == ""
    assert summary["approval_scope"]["kind"] == "ROOT"

    card = next(
        item for item in api.get("/tools", params={"limit": 100}).json()["items"]
        if item["id"] == "t_sheet"
    )
    assert card["audience_summary"]["direct_departments"]


def test_tool_list_compacts_org_audience_while_detail_keeps_full_lists(api):
    api.login("p_zhou")
    card = next(
        item
        for item in api.get("/tools", params={"limit": 100}).json()["items"]
        if item["id"] == "t_figma"
    )
    summary = card["audience_summary"]
    assert summary["mode"] == "ORG"
    assert summary["direct_label"] == "全组织"
    assert summary["approval_scope"]["kind"] == "ROOT"
    assert "direct_departments" not in summary
    assert "inherited_departments" not in summary

    detail = api.get("/tools/t_figma").json()
    detail_summary = detail["audience"]["summary"]
    assert detail_summary["mode"] == "ORG"
    assert detail_summary["direct_label"] == "全组织"
    assert "direct_departments" not in detail_summary
    assert "inherited_departments" not in detail_summary
    assert detail["audience"]["departments"]


def test_version_draft_does_not_mutate_listed_snapshot_until_approval(api):
    api.login("p_lin")
    created = api.post(
        "/tools/t_sheet/versions",
        json={"semver": "1.1.0", "name": "草稿中的新名称", "summary": "草稿中的新简介"},
    )
    assert created.status_code == 201, created.text
    version_id = created.json()["version_id"]

    # Another reader still sees the approved snapshot unchanged.
    api.login("p_zhou")
    listed = api.get("/tools/t_sheet").json()
    assert listed["name"] == "表格合并助手"
    assert listed["current_version"]["semver"] == "1.0.0"

    # Author sees the draft declaration and the submission list separately.
    api.login("p_lin")
    draft = api.get(f"/versions/{version_id}").json()
    assert draft["name"] == "草稿中的新名称"
    mine = api.get("/me/tools", params={"relation": "maintainer"}).json()["items"]
    sheet = next(item for item in mine if item["id"] == "t_sheet")
    assert any(s["id"] == version_id and s["state"] == "DRAFT" for s in sheet["submissions"])
    assert "maintainer" in sheet["relations"]

    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is False
    assert {"CHANGE_NOTE_REQUIRED", "SOURCE_CONFIRMATION_REQUIRED"} <= {
        blocker["code"] for blocker in preview["blockers"]
    }
    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "confirm_inherited_source": True,
            "change_note": "更新名称与摘要",
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]
    changed_fields = {change["field"] for change in preview["changes"]}
    assert {"name", "summary", "change_note"} <= changed_fields
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text
    approval_id = submitted.json()["approval"]["id"]

    api.login("p_xu")
    detail = api.get(
        f"/approvals/{approval_id}", headers={"X-Assignment-Id": "a_xu_review"}
    ).json()
    assert detail["declaration"]["name"] == "草稿中的新名称"
    assert detail["declaration"]["summary"] == "草稿中的新简介"
    assert detail["current_version"]["semver"] == "1.0.0"
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text

    api.login("p_zhou")
    updated = api.get("/tools/t_sheet").json()
    assert updated["name"] == "草稿中的新名称"
    assert updated["summary"] == "草稿中的新简介"
    assert updated["current_version"]["semver"] == "1.1.0"


def test_artifact_check_summary_is_honest_basic_level(api):
    api.login("p_lin")
    uploaded = api.post(
        "/artifacts",
        files={"file": ("guide.txt", io.BytesIO(b"hello"), "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    body = uploaded.json()
    summary = body["check_summary"]
    assert summary["level"] == "BASIC"
    assert summary["state"] == "PASSED"
    assert "未做内容扫描" in summary["reason"]
    assert summary["policy_revision"]

    detail = api.get("/tools/t_sheet").json()
    assert detail["check_summary"]["level"] == "BASIC"
    assert detail["check_summary"]["state"] == "PASSED"


def test_review_retraction_returns_etag_and_can_be_restored(api):
    api.login("p_zhou")
    removed = api.delete(
        "/tools/t_sheet/reviews/me", headers={"If-Match": etag(1)}
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["my_review"] is None
    assert body["my_review_state"] == "RETRACTED"
    assert body["my_review_etag"] == etag(2)

    listing = api.get("/tools/t_sheet/reviews").json()
    assert listing["my_review"] is None
    assert listing["my_review_state"] == "RETRACTED"
    assert listing["my_review_etag"] == etag(2)

    restored = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(2)},
        json={"version_id": "v_12", "score": 4, "text": "恢复评价"},
    )
    assert restored.status_code == 200, restored.text
    restored_body = restored.json()
    assert restored_body["my_review_state"] == "ACTIVE"
    assert restored_body["my_review"]["score"] == 4
    assert restored_body["my_review"]["etag"] == etag(3)
    assert api.get("/tools/t_sheet/reviews").json()["total"] == 1


def test_draft_patch_clears_fields_and_keeps_returned_opinion(api):
    api.login("p_lin")
    before = api.get("/versions/v_code_next").json()
    assert before["returned_reason"] == "请补充工具读取的文件范围。"
    patched = api.patch(
        "/versions/v_code_next",
        headers={"If-Match": etag(2)},
        json={"summary": "", "tags": [], "source": None},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["name"] == "配置核查助手"
    assert body["summary"] == ""
    assert body["tags"] == []
    assert body["source"]["type"] is None
    assert body["state"] == "DRAFT"
    assert body["returned_reason"] == "请补充工具读取的文件范围。"
    reopened = api.get("/versions/v_code_next").json()
    assert reopened["summary"] == ""
    assert reopened["source"]["type"] is None
    assert reopened["returned_reason"] == "请补充工具读取的文件范围。"


def test_ownership_change_preview_requires_explicit_confirmation(api):
    api.login("p_lin")
    created = api.post(
        "/tools",
        json={
            "kind": "UTILITY",
            "name": "换岗测试工具",
            "summary": "换岗前创建",
            "instructions": "打开使用",
            "semver": "1.0.0",
            "manifest": {
                "environment": "Windows 11",
                "data_access": "只读所选文件",
                "platform": "Windows",
                "entrypoint": "打开",
            },
            "source": {"type": "URL", "https_url": "https://example.org/tool"},
            "audience": {"mode": "OWNER_ONLY"},
        },
    )
    assert created.status_code == 201, created.text
    version_id = created.json()["version_id"]

    api.login("p_shen")
    effective_at = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat()
    preview_transfer = api.post(
        "/memberships/m_p_lin/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={"new_department_id": "dep_ops", "effective_at": effective_at},
    ).json()
    decisions = [
        {"kind": item["kind"], "id": item["id"], "action": "RETAIN"}
        for item in preview_transfer["items"]
    ]
    moved = api.post(
        "/memberships/m_p_lin/transfer",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={
            "preview_id": preview_transfer["preview_id"],
            "new_department_id": "dep_ops",
            "effective_at": preview_transfer["effective_at"],
            "decisions": decisions,
            "reason": "测试换岗",
        },
    )
    assert moved.status_code == 200, moved.text

    api.login("p_lin")
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["ownership_changed"] is True
    assert preview["previous_owner_department"]["id"] == "dep_dev"
    assert preview["owner_department"]["id"] == "dep_ops"
    assert any(change["field"] == "owner_department" for change in preview["changes"])
    missing_confirm = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(1)},
        json={"preview_id": preview["preview_id"], "confirm_ownership": False},
    )
    assert missing_confirm.status_code == 409
    assert missing_confirm.json()["code"] == "OWNERSHIP_CONFIRMATION_REQUIRED"

    preview_again = api.post(f"/versions/{version_id}/submit-preview").json()
    confirmed = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(1)},
        json={"preview_id": preview_again["preview_id"], "confirm_ownership": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["approval"]["state"] in {"OPEN", "UNASSIGNED"}


def test_transfer_return_marks_transfer_returned_and_notifies(api):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "OWNER_ONLY"},
        "reason": "测试移交退回",
    }
    preview = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert preview.status_code == 200, preview.text
    created_response = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview.json()["preview_id"]},
    )
    assert created_response.status_code == 201, created_response.text
    created = created_response.json()
    transfer_id = created["id"]
    api.login("p_lin")
    sender = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": created["etag"]},
    )
    assert sender.status_code == 200, sender.text
    api.login("p_sun")
    confirmed = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": sender.json()["etag"]},
    ).json()
    approval_id = confirmed["approval"]["approval_id"]
    api.login("p_xu")
    returned = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "return", "reason": "维护计划不清晰"},
    )
    assert returned.status_code == 200, returned.text
    body = returned.json()
    assert body["transfer_state"] == "RETURNED"
    assert body["subject_type"] == "TRANSFER"

    api.login("p_sun")
    notifications = api.get("/me/notifications").json()["items"]
    assert any(item["type"] == "transfer.returned" for item in notifications)
    # Tool ownership remains unchanged after a returned transfer.
    detail = api.get("/tools/t_sheet").json()
    assert detail["owner_department"]["id"] == "dep_dev"


def test_department_rankings_direction_and_low_sample_suppression(api):
    api.login("p_shen")
    provider = api.get(
        "/rankings?entity=department&metric=contribution&period_mode=current",
        headers={"X-Assignment-Id": "a_shen_admin"},
    ).json()
    assert provider["direction"] == "provider"
    dev_row = next(row for row in provider["items"] if row["department"]["id"] == "dep_dev")
    assert dev_row["data_status"] == "suppressed"
    assert dev_row["value"] is None
    assert dev_row["rank"] is None

    mismatch = api.get(
        "/rankings?entity=department&metric=contribution&direction=consumer",
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert mismatch.status_code == 422

    consumer = api.get(
        "/rankings?entity=department&metric=active_users&period_mode=period&direction=consumer",
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert consumer.status_code == 200, consumer.text
    assert consumer.json()["direction"] == "consumer"


def test_domain_distribution_empty_and_uncategorized(api, app):
    from app.models import Tool, ToolVersion, UsageFact

    api.login("p_zhou")
    provider = api.get(
        "/dashboards/department?direction=provider",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    ).json()
    assert provider["domain_mix"] == []

    session = app.state.session_factory()
    try:
        # Add one uncategorized listed tool in 维护系统部 and one valid use.
        session.add(
            Tool(
                id="t_uncat",
                org_id="org_1",
                kind="UTILITY",
                name="未分类工具",
                summary="测试未分类",
                instructions="测试",
                domain_id=None,
                creator_id="p_sun",
                origin_dept_id="dep_ops",
                owner_dept_id="dep_ops",
                maintainer_id="p_sun",
                status="LISTED",
                first_listed_at=datetime.utcnow(),
            )
        )
        session.flush()
        session.add(
            ToolVersion(
                id="v_uncat",
                tool_id="t_uncat",
                semver="1.0.0",
                kind="UTILITY",
                name="未分类工具",
                summary="测试未分类",
                instructions="测试",
                state="APPROVED",
                manifest={},
                published_at=datetime.utcnow(),
            )
        )
        session.add(
            UsageFact(
                org_id="org_1",
                type="USE_SUCCEEDED",
                execution_id="run_uncat_seed",
                tool_id="t_uncat",
                person_id="p_zhou",
                channel="REST",
                occurred_at=datetime.utcnow() - timedelta(hours=1),
                provider_dept_id="dep_ops",
                consumer_dept_id="dep_ops",
            )
        )
        session.commit()
    finally:
        session.close()

    provider_after = api.get(
        "/dashboards/department?direction=provider&compare=none",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    ).json()
    mix = provider_after["domain_mix"]
    assert len(mix) == 1
    assert mix[0]["display_name"] == "未分类"
    assert mix[0]["tool_count"] == 1
    assert mix[0]["ratio"] == 1.0


def test_transfer_list_detail_and_double_confirmation_visibility(api):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "OWNER_ONLY"},
        "reason": "列表接口验证",
    }
    preview = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert preview.status_code == 200, preview.text
    created = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview.json()["preview_id"]},
    )
    assert created.status_code == 201, created.text
    transfer_id = created.json()["id"]

    api.login("p_lin")
    listing = api.get("/transfers")
    assert listing.status_code == 200, listing.text
    row = next(item for item in listing.json()["items"] if item["id"] == transfer_id)
    assert row["state"] == "PENDING_CONFIRM"
    assert "transfer.confirm_sender" in row["actions"]
    detail = api.get(f"/transfers/{transfer_id}").json()
    assert detail["tool"]["id"] == "t_sheet"
    assert api.post(f"/transfers/{transfer_id}/confirm").status_code == 428
    confirmed = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": detail["etag"]},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["sender_confirmed"] is True

    # An unrelated employee cannot see or confirm the transfer.
    api.login("p_wang")
    assert api.get(f"/transfers/{transfer_id}").status_code == 404
    assert api.post(f"/transfers/{transfer_id}/confirm").status_code == 404

    api.login("p_sun")
    stale = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": detail["etag"]},
    )
    assert stale.status_code == 412
    receipt = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": confirmed.json()["etag"]},
    ).json()
    assert receipt["state"] == "PENDING_APPROVAL"
    detail = api.get(f"/transfers/{transfer_id}").json()
    assert detail["approval_id"]
    assert detail["receiver_confirmed"] is True


def test_application_owner_cannot_self_expand_grant_scope_or_audience(api):
    api.login("p_he")
    pending = api.post(
        "/applications/app_1/grant-requests",
        json={
            "scopes": ["tools.read", "statistics.read"],
            "audience": {"mode": "OWNER_ONLY"},
            "purpose": "申请扩大范围",
        },
    )
    assert pending.status_code == 201, pending.text
    assert pending.json()["state"] == "PENDING"
    self_decision = api.post(
        "/applications/app_1/grants",
        headers={
            "X-Assignment-Id": "a_he_app",
            "If-Match": pending.json()["etag"],
        },
        json={"request_id": pending.json()["id"]},
    )
    assert self_decision.status_code == 403
    assert self_decision.json()["code"] == "APP_GRANT_APPROVAL_FORBIDDEN"
    grants = api.get("/applications/app_1/grants").json()["items"]
    assert all(
        not (
            row["status"] == "ACTIVE"
            and "statistics.read" in row["scopes"]
        )
        for row in grants
    )


def test_usage_exception_queue_and_resolution(api, app):
    from tests.utils import score_entries

    api.logout()
    delayed_body = {
        "event_id": "evt_delayed_review",
        "execution_id": "run_delayed_review",
        "tool_id": "t_sheet",
        "version_id": "v_12",
        "type": "USE_SUCCEEDED",
        "occurred_at": (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
    }
    created = api.client.post(
        "/api/v1/usage-events",
        headers={
            "X-App-Key": "eh_demo_app_key_1",
            "X-Delegated-Person": "p_new",
        },
        json=delayed_body,
    )
    assert created.status_code == 202
    assert created.json()["status"] == "pending_review"
    fact_id = created.json()["fact_id"]

    api.login("p_xu")
    queue = api.get("/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"})
    assert queue.status_code == 200, queue.text
    item = next(row for row in queue.json()["items"] if row["id"] == fact_id)
    assert item["status"] == "pending_review"
    assert item["reason"]

    # Rejection requires a reason; acceptance re-verifies event-time identity.
    no_reason = api.post(
        f"/usage-exceptions/{fact_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "reject"},
    )
    assert no_reason.status_code == 422
    accepted = api.post(
        f"/usage-exceptions/{fact_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "线下确认任务完成"},
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["status"] == "accepted"
    assert body["consumer_dept_id"] == "dep_dev"
    assert body["scored"] is True
    caused = [
        entry for entry in score_entries(app, tool_id="t_sheet", reason="FIRST_USE")
        if entry.cause_id == "first_use:t_sheet:p_new"
    ]
    assert len(caused) == 1
    assert caused[0].department_id == "dep_dev"

    repeat = api.post(
        f"/usage-exceptions/{fact_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == "USAGE_FACT_RESOLVED"


def test_mcp_business_error_is_logged_as_failed_channel_request(api, app):
    from app.models import AppRequestLog

    api.login("p_zhou")
    response = api.client.post(
        "/mcp",
        headers={
            "X-App-Key": "eh_demo_app_key_1",
            "Idempotency-Key": api.key(),
        },
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "search_tools", "arguments": {"nope": 1}},
        },
    )
    assert response.status_code == 200
    assert response.headers.get("x-mcp-business-error") == "1"
    assert response.json()["result"]["isError"] is True

    session = app.state.session_factory()
    try:
        row = (
            session.query(AppRequestLog)
            .filter(AppRequestLog.path == "/mcp")
            .order_by(AppRequestLog.created_at.desc())
            .first()
        )
        assert row is not None
        assert row.channel == "MCP"
        assert row.success is False
    finally:
        session.close()


def test_creator_dashboard_version_filter_and_mcp_capability_listing(api):
    api.login("p_lin")
    creator = api.get(
        "/dashboards/creator?version_id=v_report",
        headers={"X-Assignment-Id": "a_lin_creator"},
    )
    assert creator.status_code == 200, creator.text
    body = creator.json()
    metrics = {item["key"]: item for item in body["metrics"]}
    assert body["selected_version_id"] == "v_report"
    assert any(item["id"] == "v_report" for item in body["versions"])
    assert metrics["effective_runs"]["value"] == 1
    unknown = api.get(
        "/dashboards/creator?version_id=v_12",
        headers={"X-Assignment-Id": "a_lin_creator"},
    )
    assert unknown.status_code == 200
    assert {item["key"]: item for item in unknown.json()["metrics"]}["effective_runs"]["value"] == 3

    tools = api.client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 21, "method": "tools/list"}
    ).json()["result"]["tools"]
    names = {item["name"] for item in tools}
    assert {"search_tools", "get_tool_detail", "list_tool_versions", "get_download_link"} <= names
    assert "get_rankings" not in names and "list_departments" not in names

    api.login("p_zhou")
    tools = api.client.post(
        "/mcp", json={"jsonrpc": "2.0", "id": 22, "method": "tools/list"}
    ).json()["result"]["tools"]
    assert len({item["name"] for item in tools}) == 7


def test_department_ranking_direction_and_platform_exception_endpoint_permissions(api):
    api.login("p_lin")
    denied = api.get("/usage-exceptions")
    assert denied.status_code == 403
    api.login("p_xu")
    allowed = api.get(
        "/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"}
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["items"] == []


def test_application_dashboard_no_requests_is_zero_not_disconnected(api):
    api.login("p_he")
    dashboard = api.get(
        "/dashboards/application", headers={"X-Assignment-Id": "a_he_app"}
    )
    assert dashboard.status_code == 200, dashboard.text
    body = dashboard.json()
    metrics = {item["key"]: item for item in body["metrics"]}
    assert metrics["app_requests"]["value"] == 0
    assert metrics["app_requests"]["data_status"] == "ok"
    assert metrics["success_rate"]["value"] is None
    assert metrics["success_rate"]["data_status"] == "ok"
    assert metrics["p95_ms"]["value"] is None
    assert body["applications"][0]["request_count"] == 0
    assert body["applications"][0]["connected"] is True


def test_admin_role_policy_round_trip_accepts_app_manage_permission(api):
    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}
    roles = api.get("/roles", headers=headers).json()["items"]
    admin = next(row for row in roles if row["id"] == "r_admin")
    assert "app.manage" in admin["permission_keys"]
    updated = api.put(
        "/roles/r_admin/policy",
        headers={**headers, "If-Match": admin["etag"]},
        json={
            "permission_keys": admin["permission_keys"],
            "template_keys": admin["template_keys"],
        },
    )
    assert updated.status_code == 200, updated.text
    assert "app.manage" in updated.json()["permission_keys"]
    assert updated.json()["revision"] == admin["revision"] + 1

    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": "ETag 审计测试应用", "purpose": "验证应用生命周期写操作审计与 ETag"},
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    assert created.json()["revision"] == 1
    assert api.post(f"/applications/{app_id}/pause").status_code == 428
    not_approved = api.post(
        f"/applications/{app_id}/pause",
        headers={"If-Match": created.json()["etag"]},
    )
    assert not_approved.status_code == 409
    request = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["tools.read"],
            "audience": {"mode": "OWNER_ONLY"},
            "purpose": "生命周期回归",
        },
    )
    assert request.status_code == 201, request.text
    api.login("p_shen")
    approved = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": request.json()["etag"],
        },
        json={"request_id": request.json()["id"]},
    )
    assert approved.status_code == 201, approved.text
    assert approved.json()["application_revision"] == 2
    api.login("p_he")
    paused = api.post(
        f"/applications/{app_id}/pause",
        headers={"If-Match": approved.json()["application_etag"]},
    )
    assert paused.status_code == 200 and paused.json()["revision"] == 3
    stale = api.post(
        f"/applications/{app_id}/resume",
        headers={"If-Match": approved.json()["application_etag"]},
    )
    assert stale.status_code == 412
