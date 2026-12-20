"""Publishing, approval decisions, lifecycle and idempotency."""

from __future__ import annotations

import io

from tests.utils import etag


def _draft_and_submit(api, name: str = "测试合并工具") -> tuple[str, str, dict]:
    created = api.post(
        "/tools",
        json={"kind": "UTILITY", "name": name, "summary": "测试用途", "domain_id": "domain_data"},
    ).json()
    tool_id, version_id = created["tool_id"], created["version_id"]
    uploaded = api.post(
        "/artifacts",
        files={"file": ("tool.zip", io.BytesIO(b"PK test"), "application/zip")},
    )
    assert uploaded.status_code == 201
    artifact_id = uploaded.json()["id"]
    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "name": name,
            "summary": "测试用途",
            "instructions": "打开后选择文件。",
            "semver": "1.0.0",
            "domain_id": "domain_data",
            "tags": ["测试"],
            "source": {"type": "FILE", "artifact_id": artifact_id},
            "manifest": {
                "environment": "Windows 11",
                "data_access": "只读所选文件",
                "platform": "Windows",
                "entrypoint": "打开工具",
            },
            "audience": {"mode": "OWNER_ONLY"},
            "step": "audience",
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"], "confirm_ownership": False},
    )
    assert submitted.status_code == 200, submitted.text
    body = submitted.json()
    assert body["state"] == "PENDING"
    return tool_id, version_id, body


def test_full_publish_and_approval(api):
    api.login("p_lin")
    tool_id, version_id, submitted = _draft_and_submit(api)
    approval_id = submitted["approval"]["id"]
    assert submitted["approval"]["state"] == "OPEN"

    api.login("p_chen")
    queue = api.get("/approvals", headers={"X-Assignment-Id": "a_chen_review"}).json()
    assert approval_id in [item["id"] for item in queue["items"]]
    detail = api.get(
        f"/approvals/{approval_id}", headers={"X-Assignment-Id": "a_chen_review"}
    ).json()
    assert detail["declaration"]["name"] == "测试合并工具"
    assert detail["declaration"]["source"]["artifact"]["check_state"] == "PASSED"

    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_chen_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200
    assert approved.json()["version_state"] == "APPROVED"

    api.login("p_liang")
    detail = api.get(f"/tools/{tool_id}")
    assert detail.status_code == 200
    assert detail.json()["current_version"]["id"] == version_id
    assert detail.json()["current_version"]["semver"] == "1.0.0"
    assert "tools.download" in detail.json()["actions"]

    api.login("p_lin")
    mine = api.get("/me/tools").json()["items"]
    assert any(item["id"] == tool_id and item["status"] == "LISTED" for item in mine)


def test_incomplete_draft_blocks_submission(api):
    api.login("p_lin")
    created = api.post(
        "/tools", json={"kind": "SKILL", "name": "残缺草稿"}
    ).json()
    preview = api.post(f"/versions/{created['version_id']}/submit-preview").json()
    assert preview["can_submit"] is False
    paths = {blocker["path"] for blocker in preview["blockers"]}
    assert {"summary", "instructions", "semver", "source", "manifest.environment"} <= paths
    response = api.post(
        f"/versions/{created['version_id']}/submit",
        headers={"If-Match": etag(1)},
        json={"preview_id": preview["preview_id"]},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INCOMPLETE_VERSION"


def test_submission_requires_preview(api):
    api.login("p_lin")
    created = api.post("/tools", json={"kind": "UTILITY"}).json()
    response = api.post(
        f"/versions/{created['version_id']}/submit",
        headers={"If-Match": etag(1)},
        json={},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_return_requires_reason_and_is_final(api):
    api.login("p_xu")
    without_reason = api.post(
        "/approvals/ap_19/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "return"},
    )
    assert without_reason.status_code == 422
    returned = api.post(
        "/approvals/ap_19/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "return", "reason": "请补充工具读取的文件范围。"},
    )
    assert returned.status_code == 200
    assert returned.json()["state"] == "RETURNED"
    assert returned.json()["version_state"] == "RETURNED"
    second = api.post(
        "/approvals/ap_19/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(2)},
        json={"decision": "approve"},
    )
    assert second.status_code == 409
    assert second.json()["code"] == "APPROVAL_ALREADY_DECIDED"


def test_self_review_is_excluded(api):
    api.login("p_shen")
    granted = api.post(
        "/assignments",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={
            "person_id": "p_lin",
            "role_id": "r_reviewer",
            "scope_kind": "DEPARTMENT",
            "scope_id": "dep_dev",
            "include_descendants": True,
        },
    )
    assert granted.status_code == 201, granted.text
    reviewer_assignment = granted.json()["id"]

    api.login("p_lin")
    tool_id, _version_id, submitted = _draft_and_submit(api, name="自审测试工具")
    approval_id = submitted["approval"]["id"]
    own_queue = api.get(
        "/approvals", headers={"X-Assignment-Id": reviewer_assignment}
    ).json()
    assert all(item["tool_id"] != tool_id for item in own_queue["items"])
    decision = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": reviewer_assignment, "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert decision.status_code == 403

    api.login("p_chen")
    queue = api.get("/approvals", headers={"X-Assignment-Id": "a_chen_review"}).json()
    assert tool_id in [item["tool_id"] for item in queue["items"]]


def test_idempotency_replay_and_conflict(api):
    api.login("p_lin")
    first = api.post("/tools", json={"kind": "UTILITY", "name": "幂等工具"}, key="same-key")
    second = api.post("/tools", json={"kind": "UTILITY", "name": "幂等工具"}, key="same-key")
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["tool_id"] == second.json()["tool_id"]
    assert second.headers.get("idempotency-replayed") == "true"
    conflict = api.post("/tools", json={"kind": "SKILL", "name": "其他工具"}, key="same-key")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    missing = api.client.post("/api/v1/tools", json={"kind": "SKILL"})
    assert missing.status_code == 400
    assert missing.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_archive_removes_tool_from_market(api):
    api.login("p_shen")
    archived = api.post(
        "/tools/t_sheet/archive",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={"reason": "内容过期"},
    )
    assert archived.status_code == 200
    assert archived.json()["status"] == "ARCHIVED"
    api.login("p_zhou")
    assert api.get("/tools/t_sheet").status_code == 404
    assert "t_sheet" not in [
        item["id"] for item in api.get("/tools", params={"limit": 100}).json()["items"]
    ]
    api.login("p_shen")
    again = api.post(
        "/tools/t_sheet/archive",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(2)},
        json={"reason": "重复"},
    )
    assert again.status_code == 409


def test_artifact_type_rejected(api):
    api.login("p_lin")
    response = api.post(
        "/artifacts",
        files={"file": ("bad.exe", io.BytesIO(b"x"), "application/octet-stream")},
    )
    assert response.status_code == 415


def test_transfer_requires_both_confirmations_and_review(api):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "OWNER_ONLY"},
        "reason": "团队重组",
    }
    preview = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_submit"] is True
    created = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview.json()["preview_id"]},
    )
    assert created.status_code == 201, created.text
    transfer = created.json()
    assert transfer["state"] == "PENDING_CONFIRM"

    api.login("p_lin")
    assert api.post(f"/transfers/{transfer['id']}/confirm").status_code == 428
    sender = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": transfer["etag"]},
    )
    assert sender.status_code == 200, sender.text
    assert sender.json()["sender_confirmed"] is True
    assert sender.json()["receiver_confirmed"] is False
    assert sender.json()["etag"] == '"2"'

    api.login("p_sun")
    stale = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": transfer["etag"]},
    )
    assert stale.status_code == 412
    receiver = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": sender.json()["etag"]},
    )
    assert receiver.status_code == 200, receiver.text
    assert receiver.json()["sender_confirmed"] is True
    assert receiver.json()["receiver_confirmed"] is True
    assert receiver.json()["state"] == "PENDING_APPROVAL"
    approval_id = receiver.json()["approval"]["approval_id"]

    api.login("p_xu")
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "APPROVED"

    api.login("p_sun")
    detail = api.get("/tools/t_sheet").json()
    assert detail["owner_department"]["id"] == "dep_ops"
    assert detail["maintainer"]["id"] == "p_sun"
    assert detail["audience"]["mode"] == "OWNER_ONLY"

    api.login("p_lin")
    assert api.get("/tools/t_sheet").status_code == 404
