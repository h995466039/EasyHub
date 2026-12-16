"""Identity, visibility and catalog contract."""

from __future__ import annotations


def test_me_and_views(api):
    api.login("p_zhou")
    me = api.get("/me").json()
    assert me["display_name"] == "周禾"
    assert me["status"] == "ACTIVE"
    assert me["department"]["name"] == "维护系统部"
    assert me["organization"]["time_zone"] == "Asia/Shanghai"
    assert me["upload_policy"]["max_bytes"] > 0
    views = api.get("/me/views").json()["items"]
    assert {view["template_key"] for view in views} == {"personal", "creator", "department", "operations"}
    department_view = next(view for view in views if view["template_key"] == "department")
    assert department_view["scope_label"] == "维护系统部及下级"
    assert "ops.department" in department_view["actions"]
    assert "release.review" in department_view["actions"]
    assert "stats.department" in department_view["actions"]
    assert department_view["components"]


def test_unassigned_person_cannot_publish(api, app):
    from app.models import Person

    session = app.state.session_factory()
    try:
        session.add(
            Person(
                id="p_unassigned",
                org_id="org_1",
                display_name="待分配员工",
                status="ACTIVE",
            )
        )
        session.commit()
    finally:
        session.close()
    api.login("p_unassigned")
    me = api.get("/me").json()
    assert me["status"] == "UNASSIGNED"
    assert me["department"] is None
    response = api.post("/tools", json={"kind": "SKILL"})
    assert response.status_code == 403
    assert response.json()["code"] == "PRIMARY_MEMBERSHIP_REQUIRED"


def test_finance_cannot_discover_shared_tool(api):
    api.login("p_wang")
    listing = api.get("/tools").json()
    assert listing["total"] == 1
    assert [item["id"] for item in listing["items"]] == ["t_figma"]
    assert api.get("/tools/t_sheet").status_code == 404
    assert api.get("/tools/t_sheet/versions").status_code == 404
    assert api.get("/tools/t_sheet/reviews").status_code == 404
    assert api.get("/tools", params={"q": "表格"}).json()["total"] == 0
    assert api.get("/tools", params={"include_facets": "true"}).json()["facets"]["domains"] == [
        {"id": "domain_design", "display_name": "园区网络", "count": 1}
    ]


def test_owner_tree_visibility(api):
    api.login("p_qi")
    tool_ids = {item["id"] for item in api.get("/tools", params={"limit": 100}).json()["items"]}
    assert {"t_json", "t_log"} <= tool_ids
    assert "t_excel" not in tool_ids
    api.login("p_sun")
    tool_ids = {item["id"] for item in api.get("/tools", params={"limit": 100}).json()["items"]}
    assert "t_json" not in tool_ids
    assert "t_sheet" in tool_ids


def test_facets_and_sort(api):
    api.login("p_zhou")
    payload = api.get("/tools", params={"include_facets": "true", "limit": 100}).json()
    assert payload["total"] == 4
    assert sum(item["count"] for item in payload["facets"]["domains"]) == 4
    assert payload["facets"]["tags"]
    downloads = api.get("/tools", params={"sort": "downloads", "limit": 100}).json()["items"]
    assert downloads[0]["id"] == "t_sheet"
    assert api.get("/tools", params={"sort": "nope"}).status_code == 422


def test_cursor_is_bound_to_filters(api):
    api.login("p_zhou")
    first = api.get("/tools", params={"limit": 2}).json()
    assert first["next_cursor"]
    response = api.get(
        "/tools", params={"limit": 2, "q": "表格", "cursor": first["next_cursor"]}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_CURSOR"


def test_tool_detail_and_etag(api):
    api.login("p_zhou")
    response = api.get("/tools/t_sheet")
    assert response.status_code == 200
    assert response.headers["etag"] == '"1"'
    detail = response.json()
    assert detail["stats"]["downloads"] == 3
    assert detail["stats"]["downloaders"] == 2
    assert detail["stats"]["favorites"] == 2
    assert detail["stats"]["rating_avg"] == 5.0
    assert detail["audience"]["mode"] == "SELECTED"
    assert {department["id"] for department in detail["audience"]["departments"]} == {
        "dep_dev",
        "dep_ops",
    }
    assert "tools.download" in detail["actions"]
    assert detail["my_favorite"] is True
    assert detail["current_version"]["semver"] == "1.0.0"

    versions = api.get("/tools/t_sheet/versions").json()
    assert versions["total"] == 1
    assert versions["items"][0]["id"] == "v_12"
    assert versions["items"][0]["distributable"] is True
    assert versions["items"][0]["sha256"]
