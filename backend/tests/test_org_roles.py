"""Organization tree, memberships and role rename."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.utils import etag

ADMIN = {"X-Assignment-Id": "a_shen_admin"}


def test_role_rename_keeps_scope_and_audit(api):
    api.login("p_shen")
    renamed = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"display_name": "事业群负责人"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["display_name"] == "事业群负责人"
    assert renamed.json()["revision"] == 2

    api.login("p_zhou")
    department_view = next(
        view
        for view in api.get("/me/views").json()["items"]
        if view["template_key"] == "department"
    )
    assert department_view["display_name"] == "事业群负责人"
    assert department_view["scope_label"] == "维护系统部及下级"
    assert "stats.department" in department_view["actions"]

    api.login("p_shen")
    audits = api.get("/audits", headers=ADMIN).json()["items"]
    rename_audit = next(item for item in audits if item["action"] == "role.renamed")
    assert rename_audit["before"]["display_name"] == "部长"
    assert rename_audit["after"]["display_name"] == "事业群负责人"


def test_role_rename_validation_preconditions_and_conflict(api):
    api.login("p_shen")
    missing = api.patch(
        "/roles/r_lead/display-name", headers=ADMIN, json={"display_name": "新名称"}
    )
    assert missing.status_code == 428

    blank = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"display_name": "   "},
    )
    assert blank.status_code == 422
    assert blank.json()["code"] == "INVALID_ROLE_NAME"

    duplicate = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"display_name": "员工"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "ROLE_NAME_TAKEN"

    stale = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(99)},
        json={"display_name": "新名称"},
    )
    assert stale.status_code == 412

    extra = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"display_name": "新名称", "permission_keys": []},
    )
    assert extra.status_code == 422

    first = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"display_name": "新名称"},
    )
    assert first.status_code == 200
    second = api.patch(
        "/roles/r_lead/display-name",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"display_name": "另一个名称"},
    )
    assert second.status_code == 412


def test_department_create_move_and_dependencies(api):
    api.login("p_shen")
    created = api.post(
        "/departments",
        headers=ADMIN,
        json={"parent_id": "dep_dev", "name": "测试组", "code": "TEST"},
    )
    assert created.status_code == 201, created.text
    department = created.json()
    assert department["path_ids"] == ["dep_root", "dep_dev", department["id"]]

    duplicate_code = api.post(
        "/departments",
        headers=ADMIN,
        json={"parent_id": "dep_dev", "name": "另一个组", "code": "TEST"},
    )
    assert duplicate_code.status_code == 409
    assert duplicate_code.json()["code"] == "DEPARTMENT_CODE_TAKEN"

    duplicate_name = api.post(
        "/departments",
        headers=ADMIN,
        json={"parent_id": "dep_dev", "name": "测试组", "code": "TEST2"},
    )
    assert duplicate_name.status_code == 409
    assert duplicate_name.json()["code"] == "DEPARTMENT_NAME_TAKEN"

    cycle = api.post(
        "/departments/dep_dev/move-preview",
        headers=ADMIN,
        json={"new_parent_id": department["id"]},
    )
    assert cycle.status_code == 409
    assert cycle.json()["code"] == "DEPARTMENT_CYCLE"

    preview = api.post(
        f"/departments/{department['id']}/move-preview",
        headers=ADMIN,
        json={"new_parent_id": "dep_ops"},
    ).json()
    assert preview["can_execute"] is True
    moved = api.post(
        f"/departments/{department['id']}/move",
        headers={**ADMIN, "If-Match": etag(1)},
        json={
            "new_parent_id": "dep_ops",
            "preview_id": preview["preview_id"],
            "reason": "组织调整",
        },
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["path_ids"] == ["dep_root", "dep_ops", department["id"]]

    blocked = api.post(
        "/departments/dep_dev/deactivate",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"reason": "尝试停用"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "DEPENDENCIES_REMAIN"
    assert blocked.json()["details"]["blockers"]["active_members"] >= 1


def test_department_rename_precondition(api):
    api.login("p_shen")
    missing = api.patch(
        "/departments/dep_dev", headers=ADMIN, json={"name": "研发中心"}
    )
    assert missing.status_code == 428
    renamed = api.patch(
        "/departments/dep_dev",
        headers={**ADMIN, "If-Match": etag(1)},
        json={"name": "研发中心"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "研发中心"
    assert renamed.json()["revision"] == 2


def test_membership_transfer_with_decisions(api):
    api.login("p_shen")
    effective_at = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    preview_response = api.post(
        "/memberships/m_p_zhou/transfer-preview",
        headers=ADMIN,
        json={"new_department_id": "dep_dev", "effective_at": effective_at},
    )
    assert preview_response.status_code == 200, preview_response.text
    preview = preview_response.json()
    assert preview["from_department"]["name"] == "维护系统部"
    assert preview["to_department"]["name"] == "路由器维护部"
    kinds = {item["kind"] for item in preview["items"]}
    assert "ASSIGNMENT" in kinds
    decisions = [
        {"kind": item["kind"], "id": item["id"], "action": "RETAIN"}
        for item in preview["items"]
    ]
    body = {
        "preview_id": preview["preview_id"],
        "new_department_id": "dep_dev",
        "effective_at": preview["effective_at"],
        "decisions": decisions,
        "reason": "团队调整",
    }
    incomplete = api.post(
        "/memberships/m_p_zhou/transfer",
        headers={**ADMIN, "If-Match": etag(1)},
        json={**body, "decisions": []},
    )
    assert incomplete.status_code == 422

    done = api.post(
        "/memberships/m_p_zhou/transfer",
        headers={**ADMIN, "If-Match": etag(1)},
        json=body,
    )
    assert done.status_code == 200, done.text
    assert done.json()["membership"]["department"]["id"] == "dep_dev"

    api.login("p_zhou")
    me = api.get("/me").json()
    assert me["department"]["id"] == "dep_dev"
    views = api.get("/me/views").json()["items"]
    assert any(view["scope_label"] == "维护系统部及下级" for view in views)


def test_assignments_listing_and_last_admin_path(api):
    api.login("p_shen")
    listing = api.get("/assignments", headers=ADMIN).json()
    assert listing["total"] >= 9
    assert any(item["person"]["id"] == "p_zhou" for item in listing["items"])

    revoke = api.post(
        "/assignments/a_shen_admin/revoke",
        headers={**ADMIN, "If-Match": etag(1)},
    )
    assert revoke.status_code == 409
    assert revoke.json()["code"] == "LAST_ADMIN_PATH"
