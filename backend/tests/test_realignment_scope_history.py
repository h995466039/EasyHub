from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine

from app.models import Department, Membership, Person, ToolVersion, UsageFact
from app.seed import NOW as SEED_NOW
from app.services import metrics_sql
from app.services.metrics_sql import local_date_expr


def _headers(assignment_id: str) -> dict[str, str]:
    return {"X-Assignment-Id": assignment_id}


def test_moved_in_department_old_facts_stay_with_event_time_parent(api, app):
    session = app.state.session_factory()
    try:
        for dept_id, name in (
            ("dep_parent_a", "历史父部门甲"),
            ("dep_parent_b", "历史父部门乙"),
        ):
            session.add(
                Department(
                    id=dept_id,
                    org_id="org_1",
                    code=dept_id.upper(),
                    name=name,
                    normalized_name=name,
                    parent_id="dep_root",
                    path_ids=["dep_root", dept_id],
                    status="ACTIVE",
                )
            )
        session.add(
            Department(
                id="dep_moved_child",
                org_id="org_1",
                code="MOVED_CHILD",
                name="迁移小组",
                normalized_name="迁移小组",
                parent_id="dep_parent_a",
                path_ids=["dep_root", "dep_parent_a", "dep_moved_child"],
                status="ACTIVE",
            )
        )
        session.add(
            Person(
                id="p_scope_child",
                org_id="org_1",
                display_name="迁移小组成员",
                status="ACTIVE",
            )
        )
        session.flush()
        session.add(
            Membership(
                org_id="org_1",
                person_id="p_scope_child",
                department_id="dep_moved_child",
                is_primary=True,
                valid_from=SEED_NOW - timedelta(days=400),
            )
        )
        session.add(
            UsageFact(
                id="fact_pre_move_path",
                org_id="org_1",
                execution_id="moved_scope_pre_move",
                type="USE_SUCCEEDED",
                tool_id="t_sheet",
                version_id="v_12",
                person_id="p_scope_child",
                channel="REST",
                occurred_at=datetime(2025, 1, 1, 12, 0),
                provider_dept_id="dep_dev",
                consumer_dept_id="dep_moved_child",
                provider_path_ids=["dep_root", "dep_dev"],
                consumer_path_ids=["dep_root", "dep_parent_a", "dep_moved_child"],
                status="accepted",
            )
        )
        session.flush()
        moved = session.get(Department, "dep_moved_child")
        moved.parent_id = "dep_parent_b"
        moved.path_ids = ["dep_root", "dep_parent_b", "dep_moved_child"]
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_shen")
    params = {
        "from": "2025-01-01",
        "to": "2025-01-02",
        "period_mode": "custom",
        "direction": "consumer",
        "metric": "effective_runs",
    }
    grouped = api.get(
        "/statistics",
        params={**params, "group_by": "department"},
        headers=_headers("a_shen_admin"),
    )
    assert grouped.status_code == 200, grouped.text
    rows = {
        row["department"]["id"]: row["value"]
        for row in grouped.json()["rows"]
    }
    assert rows["dep_moved_child"] == 1
    assert rows["dep_parent_a"] == 1
    assert rows["dep_parent_b"] == 0

    old_parent = api.get(
        "/statistics",
        params={**params, "department_id": "dep_parent_a"},
        headers=_headers("a_shen_admin"),
    )
    new_parent = api.get(
        "/statistics",
        params={**params, "department_id": "dep_parent_b"},
        headers=_headers("a_shen_admin"),
    )
    assert old_parent.json()["value"] == 1
    assert new_parent.json()["value"] == 0


def test_legacy_empty_paths_fall_back_to_direct_department(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            UsageFact(
                id="fact_legacy_empty_path",
                org_id="org_1",
                execution_id="legacy_empty_path",
                type="USE_SUCCEEDED",
                tool_id="t_sheet",
                version_id="v_12",
                person_id="p_zhou",
                channel="REST",
                occurred_at=datetime(2025, 1, 3, 12, 0),
                provider_dept_id="dep_dev",
                consumer_dept_id="dep_ops",
                provider_path_ids=[],
                consumer_path_ids=[],
                status="accepted",
            )
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()
    api.login("p_shen")
    response = api.get(
        "/statistics",
        params={
            "from": "2025-01-03",
            "to": "2025-01-04",
            "period_mode": "custom",
            "direction": "consumer",
            "metric": "effective_runs",
            "department_id": "dep_ops",
        },
        headers=_headers("a_shen_admin"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["value"] == 1


def test_moved_in_child_old_facts_stay_with_event_time_parent(api, app):
    session = app.state.session_factory()
    try:
        for dept_id, name in (
            ("dep_in_parent_old", "原上级部门"),
            ("dep_in_parent_new", "新上级部门"),
        ):
            session.add(
                Department(
                    id=dept_id,
                    org_id="org_1",
                    code=dept_id.upper(),
                    name=name,
                    normalized_name=name,
                    parent_id="dep_root",
                    path_ids=["dep_root", dept_id],
                    status="ACTIVE",
                )
            )
        session.add(
            Department(
                id="dep_moved_in_child",
                org_id="org_1",
                code="MOVED_IN_CHILD",
                name="迁入小组",
                normalized_name="迁入小组",
                parent_id="dep_in_parent_old",
                path_ids=[
                    "dep_root",
                    "dep_in_parent_old",
                    "dep_moved_in_child",
                ],
                status="ACTIVE",
            )
        )
        session.flush()
        session.add(
            UsageFact(
                id="fact_before_move_in",
                org_id="org_1",
                execution_id="moved_in_scope_before",
                type="USE_SUCCEEDED",
                tool_id="t_sheet",
                version_id="v_12",
                person_id="p_zhou",
                channel="REST",
                occurred_at=datetime(2025, 3, 1, 12, 0),
                provider_dept_id="dep_dev",
                consumer_dept_id="dep_moved_in_child",
                provider_path_ids=["dep_root", "dep_dev"],
                consumer_path_ids=[
                    "dep_root",
                    "dep_in_parent_old",
                    "dep_moved_in_child",
                ],
                status="accepted",
            )
        )
        session.flush()
        moved = session.get(Department, "dep_moved_in_child")
        moved.parent_id = "dep_in_parent_new"
        moved.path_ids = [
            "dep_root",
            "dep_in_parent_new",
            "dep_moved_in_child",
        ]
        session.add(
            UsageFact(
                id="fact_after_move_in",
                org_id="org_1",
                execution_id="moved_in_scope_after",
                type="USE_SUCCEEDED",
                tool_id="t_sheet",
                version_id="v_12",
                person_id="p_zhou",
                channel="REST",
                occurred_at=datetime(2025, 3, 2, 12, 0),
                provider_dept_id="dep_dev",
                consumer_dept_id="dep_moved_in_child",
                provider_path_ids=["dep_root", "dep_dev"],
                consumer_path_ids=[
                    "dep_root",
                    "dep_in_parent_new",
                    "dep_moved_in_child",
                ],
                status="accepted",
            )
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_shen")
    base = {
        "from": "2025-03-01",
        "to": "2025-03-03",
        "period_mode": "custom",
        "direction": "consumer",
        "metric": "effective_runs",
    }
    old_parent = api.get(
        "/statistics",
        params={**base, "department_id": "dep_in_parent_old"},
        headers=_headers("a_shen_admin"),
    )
    new_parent = api.get(
        "/statistics",
        params={**base, "department_id": "dep_in_parent_new"},
        headers=_headers("a_shen_admin"),
    )
    child = api.get(
        "/statistics",
        params={**base, "department_id": "dep_moved_in_child"},
        headers=_headers("a_shen_admin"),
    )
    assert old_parent.status_code == 200, old_parent.text
    assert new_parent.status_code == 200, new_parent.text
    assert child.status_code == 200, child.text
    assert old_parent.json()["value"] == 1
    assert new_parent.json()["value"] == 1
    assert child.json()["value"] == 2


def test_domain_mix_is_event_version_snapshot_not_current_domain(api, app):
    session = app.state.session_factory()
    try:
        version = session.get(ToolVersion, "v_12")
        assert version is not None
        version.domain_id = None
        session.add(
            UsageFact(
                id="fact_domain_snapshot",
                org_id="org_1",
                execution_id="domain_snapshot_use",
                type="USE_SUCCEEDED",
                tool_id="t_sheet",
                version_id="v_12",
                person_id="p_zhou",
                channel="REST",
                occurred_at=datetime(2025, 2, 1, 12, 0),
                provider_dept_id="dep_dev",
                consumer_dept_id="dep_ops",
                provider_path_ids=["dep_root", "dep_dev"],
                consumer_path_ids=["dep_root", "dep_ops"],
                status="accepted",
            )
        )
        session.commit()
        sql_mix = metrics_sql.tool_domain_mix(
            session,
            org_id="org_1",
            start=datetime(2025, 2, 1),
            end=datetime(2025, 2, 2),
            direction="consumer",
        )
    finally:
        session.close()
    assert sql_mix == [
        {
            "domain_id": None,
            "display_name": "未分类",
            "tool_count": 1,
            "ratio": 1.0,
        }
    ]
    app.state.cache.clear()
    api.login("p_zhou")
    response = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "group_by": "domain",
            "direction": "consumer",
            "from": "2025-02-01",
            "to": "2025-02-02",
            "period_mode": "custom",
            "tool_id": "t_sheet",
        },
        headers=_headers("a_zhou_ops"),
    )
    assert response.status_code == 200, response.text
    rows = response.json()["rows"]
    assert len(rows) == 1
    assert rows[0]["domain"]["id"] is None
    assert rows[0]["domain"]["display_name"] == "未分类"
    assert rows[0]["value"] == 1


def test_provider_adopted_tools_and_empty_flow_are_not_misleading(api):
    api.login("p_zhou")
    provider = api.get(
        "/dashboards/department",
        params={"direction": "provider"},
        headers=_headers("a_zhou_ops"),
    )
    assert provider.status_code == 200, provider.text
    provider_metrics = {
        item["key"]: item for item in provider.json()["metrics"]
    }
    assert provider_metrics["adopted_tools"]["data_status"] == "not_applicable"
    assert provider_metrics["adopted_tools"]["value"] is None

    api.login("p_shen")
    empty = api.get(
        "/dashboards/organization",
        params={
            "period_mode": "custom",
            "from": "2024-01-01",
            "to": "2024-01-02",
        },
        headers=_headers("a_shen_admin"),
    )
    assert empty.status_code == 200, empty.text
    flow = empty.json()["flow"]
    assert flow["value"] == 0
    assert flow["data_status"] == "ok"
    assert flow["rows"] == []
    assert flow["breakdown_status"] == "complete"


def test_local_date_expr_emits_signed_offset():
    sqlite_engine = create_engine("sqlite:///:memory:")

    class Bind:
        def get_bind(self):
            return sqlite_engine

    expression = local_date_expr(Bind(), "America/New_York")
    compiled = str(
        expression.compile(
            dialect=sqlite_engine.dialect, compile_kwargs={"literal_binds": True}
        )
    )
    offset_hours = (
        datetime.now(ZoneInfo("America/New_York")).utcoffset()
        or timedelta(0)
    ).total_seconds() / 3600
    assert f"{offset_hours:+g} hours" in compiled
    assert "+-" not in compiled
