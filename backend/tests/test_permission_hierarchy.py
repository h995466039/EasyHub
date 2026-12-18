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


def test_department_directory_requires_permission_and_respects_scope(api):
    api.login("p_lin")
    denied = api.get("/departments")
    assert denied.status_code == 403
    options = api.get("/departments/options")
    assert options.status_code == 200, options.text
    option_items = options.json()["items"]
    assert {"dep_root", "dep_dev", "dep_ops", "dep_fin"} <= {
        item["id"] for item in option_items
    }
    assert all(
        set(item) == {"id", "name", "parent_id", "path_ids"} for item in option_items
    )

    api.login("p_zhou")
    created = api.post(
        "/departments",
        headers={"X-Assignment-Id": "a_zhou_ops"},
        json={"parent_id": "dep_ops", "name": "维护系统部值班组", "code": "SYS_OPS_TEAM"},
    )
    assert created.status_code == 201, created.text
    child = created.json()

    scoped = api.get("/departments", headers={"X-Assignment-Id": "a_zhou_ops"})
    assert scoped.status_code == 200, scoped.text
    items = scoped.json()["items"]
    assert {item["id"] for item in items} == {"dep_ops", child["id"]}
    root = next(item for item in items if item["id"] == "dep_ops")
    assert root["has_children"] is True

    filtered = api.get(
        "/departments",
        params={"q": "维护系统部"},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert filtered.status_code == 200
    filtered_items = filtered.json()["items"]
    assert any(
        item["id"] == "dep_ops" and item["has_children"] is True
        for item in filtered_items
    )

    default_scope = api.get("/departments")
    assert default_scope.status_code == 200
    assert {item["id"] for item in default_scope.json()["items"]} == {
        "dep_ops",
        child["id"],
    }

    foreign = api.get("/departments", headers={"X-Assignment-Id": "a_shen_admin"})
    assert foreign.status_code == 403
    assert foreign.json()["code"] == "ASSIGNMENT_INVALID"

    api.login("p_chen")
    reviewer = api.get("/departments", headers={"X-Assignment-Id": "a_chen_review"})
    assert reviewer.status_code == 200, reviewer.text
    assert {item["id"] for item in reviewer.json()["items"]} == {"dep_dev"}

    api.login("p_xu")
    root_reviewer = api.get("/departments", headers={"X-Assignment-Id": "a_xu_review"})
    assert root_reviewer.status_code == 200, root_reviewer.text
    assert {"dep_root", "dep_dev", "dep_ops", "dep_fin", child["id"]} <= {
        item["id"] for item in root_reviewer.json()["items"]
    }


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


def test_market_visibility_is_top_down_by_department_tree(api):
    def listed(person_id: str) -> set[str]:
        api.login(person_id)
        return {
            item["id"]
            for item in api.get("/tools", params={"limit": 100}).json()["items"]
        }

    employee_dev = listed("p_lin")       # 路由器维护部员工
    minister_dev = listed("p_liang")     # 路由器维护部部长
    minister_ops = listed("p_zhou")      # 维护系统部部长
    minister_dcn = listed("p_wang")      # DCN园区维护部部长
    root_minister = listed("p_shen")     # 数据通信维护部部长（根部门）

    # 同部门内部长至少能看到本部门员工能看到的所有工具。
    assert employee_dev <= minister_dev
    # 根部门部长覆盖整棵部门树，应看到全部已上架工具（8 个夹具工具）。
    assert len(root_minister) == 8
    assert employee_dev | minister_ops | minister_dcn <= root_minister
    # 不同子部门仍按受众看到各自的工具集合。
    assert "t_excel" in minister_ops and "t_excel" not in minister_dev
    assert "t_code" in minister_dev and "t_code" not in minister_ops


def test_employee_with_published_tool_gets_personal_operations_view(api):
    # p_sun 是基础员工角色，但发布了 t_pdf 工具。
    api.login("p_sun")
    views = api.get("/me/views").json()["items"]
    creator = next(view for view in views if view["template_key"] == "creator")
    assert creator["scope_kind"] == "SELF"
    assert "tool.stats.own" in creator["actions"]
    dashboard = api.get(
        "/dashboards/creator", headers={"X-Assignment-Id": creator["assignment_id"]}
    )
    assert dashboard.status_code == 200, dashboard.text
    metrics = {item["key"]: item for item in dashboard.json()["metrics"]}
    assert metrics["listed_tools"]["value"] == 1

    # 没有发布过工具的员工不会看到个人运营视角。
    api.login("p_r1")
    plain_views = api.get("/me/views").json()["items"]
    assert {view["template_key"] for view in plain_views} == {"personal"}

    # 发布工具后自动出现个人运营视角。
    api.login("p_r1")
    created = api.post("/tools", json={"kind": "SKILL", "name": "个人运营测试工具"}).json()
    assert created["tool_id"]
    new_views = api.get("/me/views").json()["items"]
    creator_view = next(view for view in new_views if view["template_key"] == "creator")
    dashboard = api.get(
        "/dashboards/creator", headers={"X-Assignment-Id": creator_view["assignment_id"]}
    )
    assert dashboard.status_code == 200, dashboard.text


def test_global_app_and_tool_transfer_scope_are_root_only_or_subtree(api):
    # 子部门部长不能管理其他部门的开放平台应用。
    api.login("p_zhou")
    apps = api.get("/applications").json()["items"]
    assert all(item["id"] != "app_1" for item in apps)
    denied = api.post("/applications/app_1/rotate-key", headers={"Idempotency-Key": "hier-app-rotate"})
    assert denied.status_code == 404
    # 工具移交给其他部门时目标必须在当前部长管辖的部门树范围内。
    transfer = api.post(
        "/tools/t_excel/transfers",
        headers={"X-Assignment-Id": "a_zhou_ops"},
        json={
            "new_department_id": "dep_dev",
            "new_maintainer_id": "p_lin",
            "audience": {"mode": "OWNER_ONLY"},
            "reason": "越权移交测试",
        },
    )
    assert transfer.status_code == 403
    assert transfer.json()["code"] == "OUT_OF_SCOPE"

    api.login("p_shen")
    apps_root = api.get("/applications").json()["items"]
    assert any(item["id"] == "app_1" for item in apps_root)


def test_member_listing_shows_highest_role_and_job_title(api):
    api.login("p_zhou")
    response = api.get(
        "/departments/dep_ops/members",
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    zhou = next(item for item in items if item["person"]["id"] == "p_zhou")
    assert zhou["job_title"] == "维护系统部部长"
    assert zhou["roles"][0]["display_name"] == "部长"
    assert zhou["roles"][0]["scope_label"] == "维护系统部及下级"
    assert zhou["roles"][-1]["display_name"] == "员工"
    sun = next(item for item in items if item["person"]["id"] == "p_sun")
    assert sun["roles"][0]["display_name"] in {"员工", "创作者"}
    assert sun["roles"][0]["scope_kind"] == "SELF"
