"""Cross-cutting RA-01/RA-07 REST contract coverage."""

from __future__ import annotations

from datetime import timedelta

from app.models import Department, Membership, Organization, Tool
from app.serializers import person_and_primary_department_map
from app.services.access import GLOBAL_PERMISSIONS
from app.timeutil import now_utc


def test_catalog_rest_rejects_unknown_query_parameters(api):
    api.login("p_zhou")
    response = api.get("/tools", params={"unknown_query": "1"})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["fields"] == [
        {"path": "unknown_query", "message": "不支持的查询参数。"}
    ]

    detail = api.get("/tools/t_sheet", params={"limit": "1"})
    assert detail.status_code == 422
    assert detail.json()["fields"][0]["path"] == "limit"

    versions = api.get("/tools/t_sheet/versions", params={"cursor": "x"})
    assert versions.status_code == 422
    assert versions.json()["fields"][0]["path"] == "cursor"

    reviews = api.get("/tools/t_excel/reviews", params={"bogus": "1"})
    assert reviews.status_code == 422
    assert reviews.json()["fields"][0]["path"] == "bogus"

    valid = api.get(
        "/tools",
        params={
            "q": "表格",
            "kind": "SKILL",
            "domain_id": "domain_office",
            "sort": "score",
            "limit": 2,
            "include_facets": "true",
        },
    )
    assert valid.status_code == 200, valid.text
    assert "items" in valid.json()
    assert "next_cursor" in valid.json()


def test_list_endpoints_expose_next_cursor(api):
    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}
    for path in (
        "/applications",
        "/domains",
        "/roles",
        "/departments",
        "/departments/options",
        "/assignments",
    ):
        response = api.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text)
        body = response.json()
        assert "items" in body, path
        assert "next_cursor" in body, path


def test_rest_rejects_unknown_query_on_singleton_and_metric_routes(api):
    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}
    for path in (
        "/me?nope=1",
        "/statistics?metric=effective_runs&nope=1",
        "/rankings?metric=contribution&nope=1",
        "/dashboards/organization?nope=1",
    ):
        response = api.get(path, headers=headers)
        assert response.status_code == 422, (path, response.text)
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert response.json()["fields"][0]["path"] == "nope"


def test_me_actions_hide_global_permissions_for_department_scope(api):
    api.login("p_zhou")
    department_actions = set(api.get("/me").json()["actions"])
    assert department_actions.isdisjoint(GLOBAL_PERMISSIONS)
    assert {"tools.archive", "departments.manage", "stats.department"} <= department_actions

    api.login("p_shen")
    root_actions = set(api.get("/me").json()["actions"])
    assert GLOBAL_PERMISSIONS <= root_actions


def test_marketplace_rating_sort_places_unrated_tools_last(api):
    api.login("p_zhou")
    response = api.get("/tools", params={"sort": "rating", "limit": 100})
    assert response.status_code == 200, response.text
    cards = response.json()["items"]
    assert any(card["stats"]["rating_avg"] is not None for card in cards)
    assert any(card["stats"]["rating_avg"] is None for card in cards)
    seen_unrated = False
    previous = 6.0
    for card in cards:
        average = card["stats"]["rating_avg"]
        if average is None:
            seen_unrated = True
            continue
        assert not seen_unrated, "无评分工具不应排在已评分工具之前"
        assert average <= previous
        previous = average


def test_marketplace_cursor_is_bound_to_catalog_snapshot(api, app):
    api.login("p_zhou")
    first = api.get("/tools", params={"limit": 1, "sort": "score"})
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert cursor

    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_excel")
        assert tool is not None
        tool.revision += 1
        session.commit()
    finally:
        session.close()

    stale = api.get(
        "/tools", params={"limit": 1, "sort": "score", "cursor": cursor}
    )
    assert stale.status_code == 422
    assert stale.json()["code"] == "INVALID_CURSOR"


def test_primary_department_map_ignores_cross_org_membership(app, client):
    session = app.state.session_factory()
    try:
        session.add(
            Organization(
                id="org_other",
                display_name="其他组织",
                time_zone="Asia/Shanghai",
            )
        )
        session.add(
            Department(
                id="dept_other",
                org_id="org_other",
                code="OTHER",
                name="其他部门",
                normalized_name="其他部门",
                parent_id=None,
                path_ids=["dept_other"],
            )
        )
        session.add(
            Membership(
                id="m_cross_org",
                org_id="org_other",
                person_id="p_zhou",
                department_id="dept_other",
                is_primary=True,
                valid_from=now_utc() - timedelta(seconds=1),
            )
        )
        session.commit()

        people, departments = person_and_primary_department_map(
            session, {"p_zhou"}
        )
        assert "p_zhou" in people
        assert departments["p_zhou"].id == "dep_ops"
    finally:
        session.close()
