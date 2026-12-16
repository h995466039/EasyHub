"""Department-tree permission hierarchy and dashboard views."""

from __future__ import annotations

from tests.utils import etag


def test_minister_role_has_full_department_permissions(api):
    api.login("p_shen")
    roles = {item["id"]: item for item in api.get("/roles", headers={"X-Assignment-Id": "a_shen_admin"}).json()["items"]}
    lead = roles["r_lead"]
    admin = roles["r_admin"]
    assert lead["display_name"] == admin["display_name"] == "部长"
    assert set(lead["permission_keys"]) == set(admin["permission_keys"])
    for key in ("release.review", "ops.department", "tools.archive", "tools.suspend", "tools.transfer", "memberships.manage", "departments.manage"):
        assert key in lead["permission_keys"]

    api.login("p_zhou")
    views = api.get("/me/views").json()["items"]
    templates = {view["template_key"] for view in views}
    assert {"personal", "department", "operations"} <= templates
    assert "organization" not in templates
    department = next(view for view in views if view["template_key"] == "department")
    assert department["scope_label"] == "维护系统部及下级"
    assert "ops.department" in department["actions"]
    assert "release.review" in department["actions"]


def test_all_roles_have_a_dashboard_view(api):
    expectations = {
        "p_lin": {"personal", "creator"},
        "p_zhou": {"personal", "department", "operations"},
        "p_shen": {"personal", "organization", "operations"},
        "p_chen": {"personal", "operations"},
        "p_zhao": {"personal", "platform"},
        "p_he": {"personal", "application"},
    }
    for person_id, expected in expectations.items():
        api.login(person_id)
        views = api.get("/me/views").json()["items"]
        templates = {view["template_key"] for view in views}
        assert expected <= templates, (person_id, templates)
        first = next(view for view in views if view["template_key"] != "personal")
        response = api.get(
            f"/dashboards/{first['template_key']}",
            headers={"X-Assignment-Id": first["assignment_id"]},
        )
        assert response.status_code == 200, (person_id, first["template_key"], response.text)


def test_subdepartment_minister_operations_dashboard_and_scope(api):
    api.login("p_zhou")
    consumer = api.get(
        "/dashboards/department?direction=consumer",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert consumer.status_code == 200, consumer.text
    operations = api.get(
        "/dashboards/operations",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert operations.status_code == 200, operations.text
    assert operations.json()["scope"]["label"] == "维护系统部及下级"

    # 子部门部长可以看到本部门范围内的待审任务（跨部门/全组织范围仍需根部门部长或全组织审核员）。
    api.login("p_xu")
    pending = api.get("/approvals", headers={"X-Assignment-Id": "a_xu_review"}).json()["items"]
    assert pending

    # 子部门部长不能使用 ROOT 专属的组织驾驶舱，也不能改全局角色/领域配置。
    api.login("p_zhou")
    forbidden = api.get(
        "/dashboards/organization",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert forbidden.status_code == 403
    role_rename = api.patch(
        "/roles/r_lead/display-name",
        headers={"X-Assignment-Id": "a_zhou_ops", "If-Match": etag(1)},
        json={"display_name": "其他名称"},
    )
    assert role_rename.status_code == 403
    assert role_rename.json()["code"] == "OUT_OF_SCOPE"


def test_subdepartment_minister_manages_only_own_department_subtree(api):
    api.login("p_zhou")
    created = api.post(
        "/departments",
        headers={"X-Assignment-Id": "a_zhou_ops"},
        json={"parent_id": "dep_ops", "name": "维护系统部值班组", "code": "SYS_OPS_TEAM"},
    )
    assert created.status_code == 201, created.text
    child = created.json()
    assert child["path_ids"] == ["dep_root", "dep_ops", child["id"]]

    foreign = api.post(
        "/departments",
        headers={"X-Assignment-Id": "a_zhou_ops"},
        json={"parent_id": "dep_dev", "name": "越权小组", "code": "OUT_OF_SCOPE"},
    )
    assert foreign.status_code == 403
    assert foreign.json()["code"] == "OUT_OF_SCOPE"

    # 子部门部长可以查看本部门及下级成员，但不能查看其他部门成员。
    allowed = api.get(
        f"/departments/{child['id']}/members",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert allowed.status_code == 200, allowed.text
    denied = api.get(
        "/departments/dep_dev/members",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert denied.status_code == 403

    # 调岗目标也必须在自己的部门树范围内。
    outside = api.post(
        "/memberships/m_p_sun/transfer-preview",
        headers={"X-Assignment-Id": "a_zhou_ops"},
        json={"new_department_id": "dep_dev", "effective_at": "2026-12-16T10:00:00+08:00"},
    )
    assert outside.status_code == 403
    assert outside.json()["code"] == "OUT_OF_SCOPE"


def test_root_minister_keeps_organization_scope(api):
    api.login("p_shen")
    views = api.get("/me/views").json()["items"]
    templates = {view["template_key"] for view in views}
    assert {"personal", "organization", "operations"} <= templates
    assert "department" not in templates
    organization = api.get(
        "/dashboards/organization",
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert organization.status_code == 200, organization.text
    assert organization.json()["scope"]["kind"] == "ROOT"
