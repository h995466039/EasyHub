"""RA-01 and RA-05 contract coverage for strict scope, versions and transfers."""

from __future__ import annotations

import io
import json
from datetime import timedelta

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.timeutil import now_utc
from tests.utils import Api, etag


def _listed_ids(api: Api) -> set[str]:
    return {
        item["id"]
        for item in api.get("/tools", params={"limit": 100}).json()["items"]
    }


def _remove_reviewer_directory_permissions(app) -> None:
    from app.models import Role

    session = app.state.session_factory()
    try:
        role = session.get(Role, "r_reviewer")
        assert role is not None
        role.permission_keys = [
            key
            for key in (role.permission_keys or [])
            if key not in {"directory.read", "departments.read"}
        ]
        session.commit()
    finally:
        session.close()


def test_d1_strict_readers_and_isolated_inheritance_policy(api: Api, tmp_path):
    api.login("p_zhou")
    sheet = api.get("/tools/t_sheet").json()
    summary = sheet["audience"]["summary"]
    assert summary["policy_version"] == "D1-strict-v1"
    assert summary["inheritance_policy"] == "strict"
    assert {item["id"] for item in summary["direct_departments"]} == {
        "dep_dev",
        "dep_ops",
    }
    assert summary["inherited_departments"] == []
    assert summary["has_inherited_readers"] is False
    assert summary["inherited_label"] == ""

    api.login("p_shen")
    assert api.get("/tools/t_code").status_code == 404
    assert _listed_ids(api) == {"t_figma"}

    inherit_settings = Settings(
        db_url=f"sqlite:///{(tmp_path / 'inherit.db').as_posix()}",
        storage_dir=tmp_path / "inherit-storage",
        seed_on_start=True,
        dev_mode=True,
        audience_inheritance_policy="inherit",
    )
    with TestClient(create_app(inherit_settings)) as client:
        inherited_api = Api(client)
        inherited_api.login("p_shen")
        assert inherited_api.get("/tools/t_code").status_code == 200
        assert len(_listed_ids(inherited_api)) == 8
        inherited_summary = inherited_api.get("/tools/t_sheet").json()["audience"]["summary"]
        assert inherited_summary["policy_version"] == "D1-inherit-v1"
        assert "dep_root" in {
            item["id"] for item in inherited_summary["inherited_departments"]
        }
        inherited_api.login("p_zhou")
        assert "t_sheet" in _listed_ids(inherited_api)


def test_new_version_requires_explicit_source_and_note_then_shared_diff(api: Api):
    api.login("p_lin")
    created = api.post(
        "/tools/t_sheet/versions",
        json={"semver": "1.1.0", "name": "表格合并助手 1.1"},
    )
    assert created.status_code == 201, created.text
    draft = created.json()
    version_id = draft["version_id"]
    assert draft["draft_step"] == "source"
    assert draft["source_inherited"] is True
    assert draft["requires_source_confirmation"] is True
    assert "source" in draft["inherited_fields"]

    blocked = api.post(f"/versions/{version_id}/submit-preview").json()
    assert blocked["can_submit"] is False
    assert {
        "SOURCE_CONFIRMATION_REQUIRED",
        "CHANGE_NOTE_REQUIRED",
    } <= {item["code"] for item in blocked["blockers"]}

    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "confirm_inherited_source": True,
            "change_note": "补充大表合并说明",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["source_confirmed"] is True
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]
    change_fields = {item["field"] for item in preview["changes"]}
    assert {"name", "change_note"} <= change_fields
    for change in preview["changes"]:
        assert isinstance(change["before_label"], str)
        assert isinstance(change["after_label"], str)
        assert "{" not in f"{change['before_label']}{change['after_label']}"
        assert "}" not in f"{change['before_label']}{change['after_label']}"

    api.login("p_zhou")
    assert api.get("/tools/t_sheet").json()["current_version"]["semver"] == "1.0.0"
    api.login("p_lin")
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text
    approval_id = submitted.json()["approval"]["id"]

    api.login("p_xu")
    approval = api.get(
        f"/approvals/{approval_id}", headers={"X-Assignment-Id": "a_xu_review"}
    ).json()
    assert approval["changes"] == preview["changes"]
    assert approval["declaration"]["change_note"] == "补充大表合并说明"
    assert approval["ownership"]["origin_department"]["id"] == "dep_dev"
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text

    api.login("p_zhou")
    assert api.get("/tools/t_sheet").json()["current_version"]["id"] == version_id
    versions = api.get("/tools/t_sheet/versions").json()["items"]
    assert {"v_12", version_id} <= {item["id"] for item in versions}
    old = next(item for item in versions if item["id"] == "v_12")
    assert old["available"] is True


def test_transfer_preview_explicit_audience_confirmations_and_history(api: Api):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "SELECTED", "department_ids": ["dep_dev"]},
        "reason": "移交给系统部并保留两个部门",
    }
    preview_response = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["blockers"] == [] and preview["can_submit"] is True
    assert {item["id"] for item in preview["proposed_audience"]["departments"]} == {
        "dep_dev",
        "dep_ops",
    }
    assert preview["reader_changes"]["added"] == []
    assert preview["reader_changes"]["removed"] == []
    assert {item["id"] for item in preview["reader_changes"]["retained"]} == {
        "dep_dev",
        "dep_ops",
    }
    assert preview["approval_scope"]["kind"] == "ROOT"
    assert preview["current_audience"]["summary"]["policy_version"] == "D1-strict-v1"

    wrong = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={
            **payload,
            "audience": {"mode": "OWNER_ONLY"},
            "preview_id": preview["preview_id"],
        },
    )
    assert wrong.status_code == 409
    assert wrong.json()["code"] == "PREVIEW_STALE"

    fresh = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    ).json()
    created = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": fresh["preview_id"]},
    )
    assert created.status_code == 201, created.text
    transfer = created.json()
    assert transfer["state"] == "PENDING_CONFIRM"
    assert transfer["reader_changes"]["summary"]

    api.login("p_lin")
    sender = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": transfer["etag"]},
    )
    assert sender.status_code == 200, sender.text
    api.login("p_sun")
    receiver = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": sender.json()["etag"]},
    )
    assert receiver.status_code == 200, receiver.text
    assert receiver.json()["state"] == "PENDING_APPROVAL"
    approval_id = receiver.json()["approval"]["approval_id"]
    # The asset remains with the old department until independent approval.
    api.login("p_zhou")
    before = api.get("/tools/t_sheet").json()
    assert before["owner_department"]["id"] == "dep_dev"
    assert before["maintainer"]["id"] == "p_lin"

    api.login("p_xu")
    detail = api.get(
        f"/approvals/{approval_id}",
        headers={"X-Assignment-Id": "a_xu_review"},
    )
    assert detail.status_code == 200, detail.text
    transfer_detail = detail.json()["transfer"]
    assert transfer_detail["current_audience"]["mode"] == "SELECTED"
    assert transfer_detail["proposed_audience"]["mode"] == "SELECTED"
    assert transfer_detail["reader_changes"]["redacted"] is False
    assert {
        item["id"] for item in transfer_detail["reader_changes"]["retained"]
    } == {"dep_dev", "dep_ops"}
    assert transfer_detail["reader_changes"]["added"] == []
    assert transfer_detail["reader_changes"]["removed"] == []
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["transfer_state"] == "EFFECTIVE"
    api.login("p_zhou")
    after = api.get("/tools/t_sheet").json()
    assert after["owner_department"]["id"] == "dep_ops"
    assert after["maintainer"]["id"] == "p_sun"
    assert after["origin_department"]["id"] == "dep_dev"
    assert after["creator"]["id"] == "p_lin"
    assert after["audience"]["mode"] == "SELECTED"
    api.login("p_lin")
    assert api.get("/tools/t_sheet").status_code == 200
    assert api.post(
        "/tools/t_sheet/versions", json={"semver": "2.0.0"}
    ).status_code == 404
    api.login("p_sun")
    download = api.post(
        "/tools/t_sheet/downloads", json={"version_id": "v_12"}
    )
    assert download.status_code == 201, download.text


def test_version_approval_redacts_declaration_audience_and_diff_without_directory_permission(
    api: Api, app
):
    api.login("p_lin")
    uploaded = api.post(
        "/artifacts",
        files={"file": ("guide-v11.txt", io.BytesIO(b"v1.1 guide"), "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    created = api.post("/tools/t_sheet/versions", json={"semver": "1.1.0"})
    assert created.status_code == 201, created.text
    version_id = created.json()["version_id"]
    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "source": {"type": "FILE", "artifact_id": uploaded.json()["id"]},
            "change_note": "替换附件并扩大直接共享",
            "audience": {
                "mode": "SELECTED",
                "department_ids": ["dep_ops", "dep_fin"],
            },
            "step": "audience",
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]
    by_field = {change["field"]: change for change in preview["changes"]}
    assert {"source", "change_note", "audience"} <= set(by_field)
    assert "表格合并助手.zip" in by_field["source"]["before_label"]
    assert "guide-v11.txt" in by_field["source"]["after_label"]
    assert "基础格式检查通过" in by_field["source"]["after_label"]
    assert "DCN园区维护部" in by_field["audience"]["after_label"]
    assert isinstance(by_field["audience"]["before"], dict)
    assert isinstance(by_field["audience"]["after"], dict)
    for field in ("source", "audience", "change_note"):
        labels = f"{by_field[field]['before_label']}{by_field[field]['after_label']}"
        assert "{" not in labels and "}" not in labels

    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text
    approval_id = submitted.json()["approval"]["id"]

    api.login("p_xu")
    headers = {"X-Assignment-Id": "a_xu_review"}
    full = api.get(f"/approvals/{approval_id}", headers=headers)
    assert full.status_code == 200, full.text
    assert full.json()["changes"] == preview["changes"]
    assert "DCN园区维护部" in json.dumps(
        full.json()["declaration"]["audience"], ensure_ascii=False
    )

    _remove_reviewer_directory_permissions(app)
    redacted = api.get(f"/approvals/{approval_id}", headers=headers)
    assert redacted.status_code == 200, redacted.text
    body = redacted.json()
    declaration_audience = body["declaration"]["audience"]
    assert declaration_audience["summary"]["redacted"] is True
    assert declaration_audience["summary"]["reader_count"] == 3
    assert declaration_audience["summary"]["direct_label"] == "指定部门"
    assert "departments" not in declaration_audience
    assert "direct_departments" not in declaration_audience["summary"]
    assert "inherited_departments" not in declaration_audience["summary"]
    audience_change = next(
        change for change in body["changes"] if change["field"] == "audience"
    )
    assert audience_change["before"]["redacted"] is True
    assert audience_change["after"]["redacted"] is True
    assert "direct_departments" not in audience_change["after"]
    assert "DCN园区维护部" not in json.dumps(body, ensure_ascii=False)


def test_transfer_detail_and_approval_redact_reader_lists_without_directory_permission(
    api: Api, app
):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {
            "mode": "SELECTED",
            "department_ids": ["dep_dev", "dep_fin"],
        },
        "reason": "验证受限读者摘要",
    }
    preview_response = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert {item["id"] for item in preview["reader_changes"]["added"]} == {
        "dep_fin"
    }
    created = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview["preview_id"]},
    )
    assert created.status_code == 201, created.text
    transfer = created.json()

    full = api.get(f"/transfers/{transfer['id']}")
    assert full.status_code == 200, full.text
    full_body = full.json()
    assert full_body["reader_changes"]["redacted"] is False
    assert {item["id"] for item in full_body["reader_changes"]["added"]} == {
        "dep_fin"
    }
    assert {item["id"] for item in full_body["current_audience"]["departments"]} == {
        "dep_dev",
        "dep_ops",
    }
    assert {item["id"] for item in full_body["proposed_audience"]["departments"]} == {
        "dep_dev",
        "dep_ops",
        "dep_fin",
    }

    api.login("p_lin")
    restricted_response = api.get(f"/transfers/{transfer['id']}")
    assert restricted_response.status_code == 200, restricted_response.text
    restricted = restricted_response.json()
    assert restricted["reader_changes"]["redacted"] is True
    assert restricted["reader_changes"]["added"] == []
    assert restricted["reader_changes"]["removed"] == []
    assert restricted["reader_changes"]["retained"] == []
    assert restricted["reader_changes"]["counts"]["added"] == 1
    assert restricted["current_audience"]["summary"]["redacted"] is True
    assert restricted["proposed_audience"]["summary"]["redacted"] is True
    assert "departments" not in restricted["current_audience"]
    assert "departments" not in restricted["proposed_audience"]
    assert "departments" not in restricted["audience"]
    assert "DCN园区维护部" not in json.dumps(restricted, ensure_ascii=False)

    sender = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": transfer["etag"]},
    )
    assert sender.status_code == 200, sender.text
    api.login("p_sun")
    receiver = api.post(
        f"/transfers/{transfer['id']}/confirm",
        headers={"If-Match": sender.json()["etag"]},
    )
    assert receiver.status_code == 200, receiver.text
    approval_id = receiver.json()["approval"]["approval_id"]

    _remove_reviewer_directory_permissions(app)
    api.login("p_xu")
    approval = api.get(
        f"/approvals/{approval_id}",
        headers={"X-Assignment-Id": "a_xu_review"},
    )
    assert approval.status_code == 200, approval.text
    body = approval.json()
    transfer_detail = body["transfer"]
    assert transfer_detail["reader_changes"]["redacted"] is True
    assert transfer_detail["reader_changes"]["added"] == []
    assert transfer_detail["reader_changes"]["counts"]["added"] == 1
    assert transfer_detail["current_audience"]["summary"]["redacted"] is True
    assert transfer_detail["proposed_audience"]["summary"]["redacted"] is True
    assert "departments" not in transfer_detail["current_audience"]
    assert "departments" not in transfer_detail["proposed_audience"]
    assert "departments" not in transfer_detail["audience"]
    assert "DCN园区维护部" not in json.dumps(body, ensure_ascii=False)


def test_transfer_preview_blocks_unresolved_versions(api: Api):
    api.login("p_lin")
    draft = api.post("/tools/t_sheet/versions", json={"semver": "1.1.0"}).json()
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "OWNER_ONLY"},
        "reason": "检查未决稿阻断",
    }
    preview = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    ).json()
    assert preview["can_submit"] is False
    assert {"UNRESOLVED_VERSION"} <= {
        item["code"] for item in preview["blockers"]
    }
    assert preview["reader_changes"]["removed"][0]["id"] == "dep_dev"
    assert preview["reader_changes"]["added"] == []
    assert {item["id"] for item in preview["reader_changes"]["retained"]} == {
        "dep_ops"
    }
    denied = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview["preview_id"]},
    )
    assert denied.status_code == 409
    assert denied.json()["code"] == "TRANSFER_BLOCKED"
    api.login("p_lin")
    assert api.delete(
        f"/versions/{draft['version_id']}", headers={"If-Match": etag(1)}
    ).status_code == 204


def test_suspend_and_archive_require_independent_relist_review(api: Api, app):
    api.login("p_shen")
    suspended = api.post(
        "/tools/t_sheet/suspend",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={"reason": "紧急核查"},
    )
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["status"] == "SUSPENDED"
    api.login("p_zhou")
    assert api.get("/tools/t_sheet").status_code == 404
    assert "t_sheet" not in _listed_ids(api)

    api.login("p_lin")
    relist = api.post(
        "/tools/t_sheet/relist",
        headers={"If-Match": etag(2)},
        json={"reason": "已完成安全核查，申请恢复"},
    )
    assert relist.status_code == 202, relist.text
    approval_id = relist.json()["approval_id"]
    assert api.get("/tools/t_sheet/versions").json()["total"] >= 1
    api.login("p_xu")
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["tool_state"] == "LISTED"
    api.login("p_zhou")
    assert api.get("/tools/t_sheet").json()["status"] == "LISTED"

    api.login("p_shen")
    archived = api.post(
        "/tools/t_sheet/archive",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(3)},
        json={"reason": "停止维护"},
    )
    assert archived.status_code == 200, archived.text
    api.login("p_lin")
    relist_again = api.post(
        "/tools/t_sheet/relist",
        headers={"If-Match": etag(4)},
        json={"reason": "重新启动维护，申请复核"},
    )
    assert relist_again.status_code == 202, relist_again.text
    api.login("p_xu")
    restored = api.post(
        f"/approvals/{relist_again.json()['approval_id']}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert restored.status_code == 200, restored.text

    from app.models import ScoreEntry

    session = app.state.session_factory()
    try:
        listings = (
            session.query(ScoreEntry)
            .filter(
                ScoreEntry.tool_id == "t_sheet",
                ScoreEntry.reason == "FIRST_LISTED",
            )
            .all()
        )
        assert len(listings) == 1
    finally:
        session.close()


def test_submission_preview_blocks_invalid_or_duplicate_semver(api: Api):
    api.login("p_lin")
    created = api.post(
        "/tools/t_sheet/versions",
        json={"semver": "1.1.0", "name": "版本号校验"},
    ).json()
    version_id = created["version_id"]

    lowered = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "semver": "0.9.0",
            "confirm_inherited_source": True,
            "change_note": "验证低于当前版",
        },
    )
    assert lowered.status_code == 200, lowered.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is False
    assert "SEMVER_NOT_HIGHER" in {
        item["code"] for item in preview["blockers"]
    }

    duplicate = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(2)},
        json={"semver": "1.0.0"},
    )
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["code"] == "SEMVER_TAKEN"

    fixed = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(2)},
        json={"semver": "1.2.0"},
    )
    assert fixed.status_code == 200, fixed.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]


def test_first_submission_reconfirms_changed_primary_department(api: Api, app):
    api.login("p_lin")
    uploaded = api.post(
        "/artifacts",
        files={"file": ("duty-plan.zip", io.BytesIO(b"PK duty plan"), "application/zip")},
    )
    artifact_id = uploaded.json()["id"]
    created = api.post(
        "/tools",
        json={
            "kind": "UTILITY",
            "name": "调岗首投工具",
            "summary": "验证首投归属变化确认",
            "instructions": "上传文件后按提示运行。",
            "domain_id": "domain_data",
            "semver": "1.0.0",
            "source": {"type": "FILE", "artifact_id": artifact_id},
            "manifest": {
                "environment": "Windows 11",
                "data_access": "只读所选文件",
                "platform": "Windows",
                "entrypoint": "打开工具",
            },
            "audience": {"mode": "SELECTED", "department_ids": ["dep_ops"]},
        },
    )
    assert created.status_code == 201, created.text
    tool_id = created.json()["tool_id"]
    version_id = created.json()["version_id"]

    session = app.state.session_factory()
    try:
        from app.models import Membership

        old = (
            session.query(Membership)
            .filter(
                Membership.person_id == "p_lin",
                Membership.is_primary.is_(True),
                Membership.valid_to.is_(None),
            )
            .one()
        )
        boundary = now_utc()
        old.valid_to = boundary
        session.add(
            Membership(
                id="m_realign_lin_ops",
                org_id="org_1",
                person_id="p_lin",
                department_id="dep_ops",
                is_primary=True,
                valid_from=boundary,
            )
        )
        session.commit()
    finally:
        session.close()

    blocked = api.post(f"/versions/{version_id}/submit-preview").json()
    assert blocked["ownership_changed"] is True
    assert blocked["owner_department"]["id"] == "dep_ops"
    assert "audience.department_ids" in {
        item["path"] for item in blocked["blockers"]
    }

    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "audience": {"mode": "SELECTED", "department_ids": ["dep_dev"]}
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]
    assert preview["confirm_required"] is True

    missing_confirm = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert missing_confirm.status_code == 409
    assert missing_confirm.json()["code"] == "OWNERSHIP_CONFIRMATION_REQUIRED"

    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={
            "preview_id": preview["preview_id"],
            "confirm_ownership": True,
        },
    )
    assert submitted.status_code == 200, submitted.text
    assert api.get(f"/tools/{tool_id}").json()["owner_department"]["id"] == "dep_ops"


def test_submit_preview_expires_when_audience_policy_changes(api: Api, app):
    api.login("p_lin")
    created = api.post(
        "/tools/t_sheet/versions",
        json={"semver": "1.1.0", "name": "政策切换验证"},
    ).json()
    version_id = created["version_id"]
    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "confirm_inherited_source": True,
            "change_note": "补充政策失效验证",
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]

    old_settings = app.state.settings
    inherit_settings = Settings(
        db_url=old_settings.db_url,
        storage_dir=old_settings.storage_dir,
        seed_on_start=False,
        auto_create=False,
        dev_mode=True,
        audience_inheritance_policy="inherit",
    )
    with TestClient(create_app(inherit_settings)) as inherit_client:
        inherit_api = Api(inherit_client)
        inherit_api.login("p_lin")
        stale = inherit_api.post(
            f"/versions/{version_id}/submit",
            headers={"If-Match": etag(2)},
            json={"preview_id": preview["preview_id"]},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "PREVIEW_STALE"

    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text


def test_suspended_tool_stays_stopped_when_pending_version_is_approved(api: Api):
    api.login("p_lin")
    created = api.post(
        "/tools/t_sheet/versions",
        json={"semver": "1.1.0", "name": "暂停期间新版"},
    ).json()
    version_id = created["version_id"]
    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "confirm_inherited_source": True,
            "change_note": "验证暂停审批不绕过复核",
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text
    approval_id = submitted.json()["approval"]["id"]

    api.login("p_shen")
    suspended = api.post(
        "/tools/t_sheet/suspend",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={"reason": "紧急停止"},
    )
    assert suspended.status_code == 200, suspended.text

    api.login("p_xu")
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text

    api.login("p_lin")
    stopped = api.get("/tools/t_sheet").json()
    assert stopped["status"] == "SUSPENDED"
    assert stopped["current_version"]["semver"] == "1.1.0"
    assert "tools.download" not in stopped["actions"]
    assert "tools.relist" in stopped["actions"]

    relist = api.post(
        "/tools/t_sheet/relist",
        headers={"If-Match": etag(3)},
        json={"reason": "完成新版复核，申请恢复"},
    )
    assert relist.status_code == 202, relist.text
    api.login("p_xu")
    restored = api.post(
        f"/approvals/{relist.json()['approval_id']}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["tool_state"] == "LISTED"
    api.login("p_zhou")
    detail = api.get("/tools/t_sheet").json()
    assert detail["current_version"]["semver"] == "1.1.0"
    assert "tools.download" in detail["actions"]


def test_transfer_confirmation_invalidates_when_basis_changes(api: Api, app):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "OWNER_ONLY"},
        "reason": "确认期变化验证",
    }
    preview = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    ).json()
    created = api.post(
        "/tools/t_sheet/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview["preview_id"]},
    ).json()
    transfer_id = created["id"]

    api.login("p_lin")
    sender = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": created["etag"]},
    )
    assert sender.status_code == 200, sender.text

    session = app.state.session_factory()
    try:
        from app.models import Tool

        tool = session.get(Tool, "t_sheet")
        tool.revision += 1
        session.commit()
    finally:
        session.close()

    api.login("p_sun")
    stale = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": sender.json()["etag"]},
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "TRANSFER_STALE"
    detail = api.get(f"/transfers/{transfer_id}").json()
    assert detail["state"] == "RETURNED"
    assert detail["sender_confirmed"] is False
    assert detail["receiver_confirmed"] is False
    assert detail["returned_reason"]

    api.login("p_shen")
    new_preview = api.post(
        "/tools/t_sheet/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert new_preview.status_code == 200, new_preview.text
    assert new_preview.json()["blockers"] == []


def test_out_of_scope_manager_cannot_relist_other_department_tool(api: Api):
    api.login("p_shen")
    suspended = api.post(
        "/tools/t_sheet/suspend",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(1)},
        json={"reason": "范围核验"},
    )
    assert suspended.status_code == 200, suspended.text

    api.login("p_zhou")
    missing = api.post(
        "/tools/t_sheet/relist",
        headers={"If-Match": etag(2)},
        json={"reason": "无权恢复"},
    )
    assert missing.status_code == 400
    assert missing.json()["code"] == "ASSIGNMENT_REQUIRED"
    denied = api.post(
        "/tools/t_sheet/relist",
        headers={"X-Assignment-Id": "a_zhou_ops", "If-Match": etag(2)},
        json={"reason": "越权恢复"},
    )
    assert denied.status_code == 403, denied.text


def test_transfer_keeps_historical_version_audience_and_removes_old_creator_access(
    api: Api,
):
    api.login("p_shen")
    payload = {
        "new_department_id": "dep_ops",
        "new_maintainer_id": "p_sun",
        "audience": {"mode": "OWNER_ONLY"},
        "reason": "验证旧版双重受众",
    }
    preview = api.post(
        "/tools/t_json/transfer-preview",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json=payload,
    )
    assert preview.status_code == 200, preview.text
    created = api.post(
        "/tools/t_json/transfers",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={**payload, "preview_id": preview.json()["preview_id"]},
    )
    assert created.status_code == 201, created.text
    transfer_id = created.json()["id"]

    api.login("p_qi")
    sender = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": created.json()["etag"]},
    )
    assert sender.status_code == 200, sender.text
    api.login("p_sun")
    receiver = api.post(
        f"/transfers/{transfer_id}/confirm",
        headers={"If-Match": sender.json()["etag"]},
    )
    assert receiver.status_code == 200, receiver.text
    approval_id = receiver.json()["approval"]["approval_id"]
    api.login("p_xu")
    approved = api.post(
        f"/approvals/{approval_id}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved.status_code == 200, approved.text

    api.login("p_sun")
    detail = api.get("/tools/t_json")
    assert detail.status_code == 200, detail.text
    assert "tools.download" in detail.json()["actions"]

    created_version = api.post(
        "/tools/t_json/versions",
        json={
            "semver": "3.1.0",
            "name": "JSON 格式化 3.1",
            "change_note": "移交后由新维护人发布新版",
        },
    )
    assert created_version.status_code == 201, created_version.text
    new_version_id = created_version.json()["version_id"]
    patched = api.patch(
        f"/versions/{new_version_id}",
        headers={"If-Match": etag(1)},
        json={"confirm_inherited_source": True},
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{new_version_id}/submit-preview").json()
    assert preview["can_submit"] is True, preview["blockers"]
    submitted = api.post(
        f"/versions/{new_version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text
    api.login("p_xu")
    approved_version = api.post(
        f"/approvals/{submitted.json()['approval']['id']}/decision",
        headers={"X-Assignment-Id": "a_xu_review", "If-Match": etag(1)},
        json={"decision": "approve"},
    )
    assert approved_version.status_code == 200, approved_version.text

    api.login("p_sun")
    versions = api.get("/tools/t_json/versions").json()
    assert {item["id"] for item in versions["items"]} == {new_version_id}
    download = api.post(
        "/tools/t_json/downloads", json={"version_id": "v_json"}
    )
    assert download.status_code == 404, download.text
    current_download = api.post(
        "/tools/t_json/downloads", json={"version_id": new_version_id}
    )
    assert current_download.status_code == 201, current_download.text

    api.login("p_qi")
    assert api.get("/tools/t_json").status_code == 404
