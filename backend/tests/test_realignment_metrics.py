"""RA-02 metric scope, event-time domain and application health coverage."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from app.errors import ApiError
from app.models import (
    AppRequestLog,
    Application,
    ApplicationGrant,
    Department,
    Membership,
    OwnershipHistory,
    Person,
    Review,
    Tool,
    ToolVersion,
    UsageFact,
)
from app.routers.rankings import get_rankings
from app.routers.statistics import get_statistics
from app.seed import NOW as SEED_NOW
from app.services import metrics
from app.timeutil import local, now_utc


def _bounds(app, before: int = 10, after: int = 1) -> tuple[str, str]:
    today = local(SEED_NOW, app.state.settings.time_zone).date()
    return (
        (today - timedelta(days=before)).isoformat(),
        (today + timedelta(days=after)).isoformat(),
    )


def _add_use(
    session,
    *,
    tool_id: str,
    version_id: str,
    person_id: str,
    execution_id: str,
    occurred_at=None,
    fact_type: str = "USE_SUCCEEDED",
) -> None:
    person = session.get(Person, person_id)
    membership = (
        session.query(Membership)
        .filter_by(person_id=person_id, is_primary=True)
        .first()
    )
    assert person is not None and membership is not None
    session.add(
        UsageFact(
            org_id="org_1",
            execution_id=execution_id,
            type=fact_type,
            tool_id=tool_id,
            version_id=version_id,
            person_id=person_id if fact_type == "USE_SUCCEEDED" else None,
            channel="REST",
            occurred_at=occurred_at or (now_utc() - timedelta(hours=1)),
            provider_dept_id="dep_dev",
            consumer_dept_id=membership.department_id,
            status="accepted",
        )
    )


def _statistics_for_scope(app, session, person, context, **overrides):
    request = SimpleNamespace(
        app=app,
        headers={},
        state=SimpleNamespace(mcp_scope_context=context),
    )
    params = {
        "metric": "effective_runs",
        "from_": _bounds(app)[0],
        "to": _bounds(app)[1],
        "period_mode": "custom",
        "direction": "provider",
        "group_by": None,
        "department_id": None,
        "tool_id": None,
        "version_id": None,
        "domain_id": None,
        "flow_only": False,
        "db": session,
        "person": person,
        "settings": app.state.settings,
    }
    params.update(overrides)
    return get_statistics(request=request, **params)


def _rankings_for_scope(app, session, person, context, **overrides):
    request = SimpleNamespace(
        app=app,
        headers={},
        state=SimpleNamespace(mcp_scope_context=context),
    )
    params = {
        "entity": "department",
        "metric": "active_users",
        "from_": _bounds(app)[0],
        "to": _bounds(app)[1],
        "department_id": None,
        "domain_id": None,
        "direction": "consumer",
        "period_mode": "custom",
        "cursor": None,
        "limit": 20,
        "db": session,
        "person": person,
        "settings": app.state.settings,
    }
    params.update(overrides)
    return get_rankings(request=request, **params)


def test_app_scope_rankings_and_statistics_intersect_granted_tools(api, app):
    session = app.state.session_factory()
    try:
        for index, person_id in enumerate(["p_s1", "p_s2", "p_s3"]):
            _add_use(
                session,
                tool_id="t_sheet",
                version_id="v_12",
                person_id=person_id,
                execution_id=f"app_metric_sheet_{index}",
            )
        for index, person_id in enumerate(["p_r1", "p_r2", "p_r3"]):
            _add_use(
                session,
                tool_id="t_figma",
                version_id="v_figma",
                person_id=person_id,
                execution_id=f"app_metric_figma_{index}",
                occurred_at=now_utc() - timedelta(hours=1),
            )
        session.commit()
        person = session.get(Person, "p_he")
        assert person is not None
        assignment = SimpleNamespace(
            id="app:metrics:test",
            org_id="org_1",
            scope_kind="APPLICATION",
            scope_id="app_metrics_test",
        )
    finally:
        session.close()

    session = app.state.session_factory()
    try:
        ranking_context = {
            "resource": "rankings",
            "assignment": assignment,
            "scope_ids": {"dep_ops", "dep_dev"},
            "tool_ids": {"t_sheet"},
            "label": "应用授权榜",
        }
        sheet_ranking = _rankings_for_scope(
            app, session, person, ranking_context
        )
        rows = {row["department"]["id"]: row for row in sheet_ranking["items"]}
        assert rows["dep_ops"]["data_status"] == "ok"
        assert rows["dep_ops"]["value"] >= 5
        assert rows["dep_dev"]["data_status"] == "suppressed"
        assert rows["dep_dev"]["value"] is None

        figma_context = {
            **ranking_context,
            "tool_ids": {"t_figma"},
        }
        figma_ranking = _rankings_for_scope(
            app, session, person, figma_context
        )
        figma_rows = {
            row["department"]["id"]: row for row in figma_ranking["items"]
        }
        assert figma_rows["dep_dev"]["data_status"] == "ok"
        assert figma_rows["dep_dev"]["value"] >= 5
        assert figma_rows["dep_ops"]["data_status"] == "suppressed"

        stats_context = {
            "resource": "statistics",
            "assignment": assignment,
            "scope_ids": {"dep_ops", "dep_dev"},
            "tool_ids": {"t_sheet"},
            "label": "应用授权范围",
        }
        sheet_stats = _statistics_for_scope(
            app, session, person, stats_context
        )
        assert sheet_stats["value"] == 6
        figma_stats = _statistics_for_scope(
            app,
            session,
            person,
            {**stats_context, "tool_ids": {"t_figma"}},
        )
        assert figma_stats["value"] == 7

        domain_outside = _statistics_for_scope(
            app, session, person, stats_context, domain_id="domain_design"
        )
        assert domain_outside["value"] == 0
        with pytest.raises(ApiError) as tool_error:
            _statistics_for_scope(
                app, session, person, stats_context, tool_id="t_figma"
            )
        assert tool_error.value.status == 403
        assert tool_error.value.code == "OUT_OF_SCOPE"
        with pytest.raises(ApiError) as version_error:
            _statistics_for_scope(
                app, session, person, stats_context, version_id="v_figma"
            )
        assert version_error.value.status == 403
        assert version_error.value.code == "OUT_OF_SCOPE"
    finally:
        session.close()


def test_flow_groups_mark_internal_usage_and_protect_suppressed_totals(api, app):
    session = app.state.session_factory()
    try:
        for index, person_id in enumerate(["p_s1", "p_s2", "p_s3"]):
            _add_use(
                session,
                tool_id="t_sheet",
                version_id="v_12",
                person_id=person_id,
                execution_id=f"flow_cross_{index}",
            )
        session.commit()
    finally:
        session.close()

    api.login("p_shen")
    start, end = _bounds(app, before=7)
    headers = {"X-Assignment-Id": "a_shen_admin"}
    mixed = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "group_by": "flow",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    )
    assert mixed.status_code == 200, mixed.text
    body = mixed.json()
    assert body["flow_only"] is False
    assert "部门内" in body["flow_note"]
    assert body["data_status"] == "suppressed"
    assert body["value"] is None
    assert body["numerator"] is None
    assert body["sample_size"] is None
    assert body["breakdown_status"] == "partial"
    cross = [row for row in body["rows"] if row["cross_department"]]
    internal = [row for row in body["rows"] if not row["cross_department"]]
    assert len(cross) == 1 and cross[0]["value"] == 8
    assert cross[0]["provider_department"]["id"] == "dep_dev"
    assert cross[0]["consumer_department"]["id"] == "dep_ops"
    assert len(internal) == 1 and internal[0]["data_status"] == "suppressed"
    assert internal[0]["value"] is None and internal[0]["sample_size"] is None

    cross_only = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "group_by": "flow",
            "flow_only": "true",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    )
    assert cross_only.status_code == 200, cross_only.text
    only = cross_only.json()
    assert only["flow_only"] is True
    assert "仅跨部门" in only["flow_note"]
    assert all(row["cross_department"] for row in only["rows"])
    assert only["data_status"] == "ok"
    assert only["value"] == 8
    assert only["sample_size"] == 5
    assert only["breakdown_status"] == "complete"


def test_domain_grouping_uses_version_snapshots_and_review_version_filters(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            ToolVersion(
                id="v_sheet_dev",
                tool_id="t_sheet",
                semver="1.1.0",
                change_note="领域快照测试",
                state="APPROVED",
                source_type="FILE",
                domain_id="domain_dev",
                name="表格合并助手 1.1",
                summary="领域快照",
                instructions="领域快照",
                published_at=now_utc() - timedelta(hours=3),
            )
        )
        session.flush()
        for index, person_id in enumerate(["p_zhou", "p_sun"]):
            _add_use(
                session,
                tool_id="t_sheet",
                version_id="v_sheet_dev",
                person_id=person_id,
                execution_id=f"domain_sheet_dev_{index}",
            )
        session.add(
            Review(
                id="rv_domain_snapshot",
                org_id="org_1",
                tool_id="t_sheet",
                person_id="p_he",
                version_id="v_sheet_dev",
                score=5,
                text="版本领域快照评价",
                state="ACTIVE",
                revision=1,
                updated_at=now_utc() - timedelta(hours=2),
            )
        )
        session.commit()
    finally:
        session.close()

    api.login("p_shen")
    start, end = _bounds(app, before=7)
    headers = {"X-Assignment-Id": "a_shen_admin"}
    by_domain = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "group_by": "domain",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    ).json()
    domain_runs = {
        row["domain"]["id"]: row["value"] for row in by_domain["rows"]
    }
    assert domain_runs["domain_data"] == 3
    assert domain_runs["domain_dev"] == 4

    review_domains = api.get(
        "/statistics",
        params={
            "metric": "review_count",
            "group_by": "domain",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    ).json()
    reviews = {
        row["domain"]["id"]: row["value"] for row in review_domains["rows"]
    }
    assert reviews["domain_data"] == 1
    assert reviews["domain_dev"] == 2
    assert reviews["domain_design"] == 5

    version_reviews = api.get(
        "/statistics",
        params={
            "metric": "review_count",
            "version_id": "v_sheet_dev",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    ).json()
    assert version_reviews["value"] == 1

    historic_domain = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "tool_id": "t_sheet",
            "domain_id": "domain_dev",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    )
    assert historic_domain.status_code == 200, historic_domain.text
    assert historic_domain.json()["value"] == 2


def test_first_releases_filters_and_automation_excluded_from_human_metrics(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            ToolVersion(
                id="v_code_release_test",
                tool_id="t_code",
                semver="2.2.1",
                change_note="后续版本不增加首发",
                state="APPROVED",
                source_type="FILE",
                domain_id="domain_dev",
                name="配置核查助手 2.2",
                summary="后续版本",
                instructions="后续版本",
                published_at=now_utc() - timedelta(hours=1),
            )
        )
        session.commit()
    finally:
        session.close()

    api.login("p_shen")
    start, end = _bounds(app, before=11)
    headers = {"X-Assignment-Id": "a_shen_admin"}
    base_params = {
        "metric": "first_releases",
        "direction": "provider",
        "period_mode": "custom",
        "from": start,
        "to": end,
    }
    releases = api.get("/statistics", params=base_params, headers=headers).json()
    assert releases["value"] == 2
    only_code = api.get(
        "/statistics",
        params={**base_params, "tool_id": "t_code"},
        headers=headers,
    ).json()
    assert only_code["value"] == 1
    only_domain = api.get(
        "/statistics",
        params={**base_params, "domain_id": "domain_dev"},
        headers=headers,
    ).json()
    assert only_domain["value"] == 2
    other_domain = api.get(
        "/statistics",
        params={**base_params, "domain_id": "domain_office"},
        headers=headers,
    ).json()
    assert other_domain["value"] == 0
    first_version = api.get(
        "/statistics",
        params={**base_params, "version_id": "v_code"},
        headers=headers,
    ).json()
    assert first_version["value"] == 1
    later_version = api.get(
        "/statistics",
        params={**base_params, "version_id": "v_code_release_test"},
        headers=headers,
    ).json()
    assert later_version["value"] == 0

    human_params = {
        "from": start,
        "to": end,
        "period_mode": "custom",
        "direction": "consumer",
    }
    before_runs = api.get(
        "/statistics",
        params={**human_params, "metric": "effective_runs"},
        headers=headers,
    ).json()["value"]
    before_users = api.get(
        "/statistics",
        params={**human_params, "metric": "active_users"},
        headers=headers,
    ).json()["value"]
    before_score = api.get(
        "/statistics",
        params={
            **human_params,
            "metric": "contribution",
            "direction": "provider",
        },
        headers=headers,
    ).json()["value"]

    session = app.state.session_factory()
    try:
        _add_use(
            session,
            tool_id="t_sheet",
            version_id="v_12",
            person_id="p_zhou",
            execution_id="automation_run_1",
            fact_type="AUTOMATION_RUN",
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    automation_stats = api.get(
        "/statistics",
        params={**human_params, "metric": "automation_runs"},
        headers=headers,
    )
    assert automation_stats.status_code == 200, automation_stats.text
    assert automation_stats.json()["value"] == 1
    assert (
        api.get(
            "/statistics",
            params={**human_params, "metric": "effective_runs"},
            headers=headers,
        ).json()["value"]
        == before_runs
    )
    assert (
        api.get(
            "/statistics",
            params={**human_params, "metric": "active_users"},
            headers=headers,
        ).json()["value"]
        == before_users
    )
    assert (
        api.get(
            "/statistics",
            params={
                **human_params,
                "metric": "contribution",
                "direction": "provider",
            },
            headers=headers,
        ).json()["value"]
        == before_score
    )


def test_first_release_lookups_are_batched_and_use_listing_time_owner(app, client):
    listed_at = now_utc() - timedelta(hours=2)
    tool_ids: set[str] = set()
    session = app.state.session_factory()
    try:
        for index in range(10):
            tool_id = f"t_first_release_batch_{index}"
            tool_ids.add(tool_id)
            session.add(
                Tool(
                    id=tool_id,
                    org_id="org_1",
                    kind="SKILL",
                    name=f"批量首发 {index}",
                    creator_id="p_zhou",
                    origin_dept_id="dep_dev",
                    owner_dept_id="dep_fin",
                    maintainer_id="p_zhou",
                    status="LISTED",
                    first_listed_at=listed_at,
                )
            )
            session.add_all(
                [
                    ToolVersion(
                        id=f"v_first_release_early_{index}",
                        tool_id=tool_id,
                        semver="1.0.0",
                        state="APPROVED",
                        domain_id="domain_dev",
                        published_at=listed_at - timedelta(days=1),
                    ),
                    ToolVersion(
                        id=f"v_first_release_late_{index}",
                        tool_id=tool_id,
                        semver="1.1.0",
                        state="APPROVED",
                        domain_id="domain_office",
                        published_at=listed_at + timedelta(hours=1),
                    ),
                    OwnershipHistory(
                        id=f"oh_first_release_before_{index}",
                        tool_id=tool_id,
                        owner_dept_id="dep_dev",
                        maintainer_id="p_zhou",
                        valid_from=listed_at - timedelta(hours=3),
                        valid_to=listed_at - timedelta(minutes=30),
                    ),
                    OwnershipHistory(
                        id=f"oh_first_release_at_{index}",
                        tool_id=tool_id,
                        owner_dept_id="dep_ops",
                        maintainer_id="p_zhou",
                        valid_from=listed_at - timedelta(minutes=30),
                        valid_to=listed_at + timedelta(minutes=30),
                    ),
                    OwnershipHistory(
                        id=f"oh_first_release_after_{index}",
                        tool_id=tool_id,
                        owner_dept_id="dep_fin",
                        maintainer_id="p_zhou",
                        valid_from=listed_at + timedelta(minutes=30),
                    ),
                ]
            )
        fallback_id = "t_first_release_fallback"
        tool_ids.add(fallback_id)
        session.add(
            Tool(
                id=fallback_id,
                org_id="org_1",
                kind="SKILL",
                name="无历史回退",
                creator_id="p_zhou",
                origin_dept_id="dep_ops",
                owner_dept_id="dep_ops",
                maintainer_id="p_zhou",
                status="LISTED",
                first_listed_at=listed_at,
            )
        )
        session.commit()
    finally:
        session.close()

    statements: list[str] = []

    def capture(_conn, _cursor, statement, _params, _context, _executemany):
        statements.append(statement)

    event.listen(app.state.engine, "before_cursor_execute", capture)
    session = app.state.session_factory()
    try:
        count = metrics.first_release_count(
            session,
            org_id="org_1",
            start=listed_at - timedelta(minutes=1),
            end=listed_at + timedelta(minutes=1),
            scope_ids={"dep_ops"},
            tool_ids=tool_ids,
        )
        assert count == 11
        assert sum("ownership_history" in sql for sql in statements) == 1
        assert sum("tool_versions" in sql for sql in statements) == 0

        statements.clear()
        version_count = metrics.first_release_count(
            session,
            org_id="org_1",
            start=listed_at - timedelta(minutes=1),
            end=listed_at + timedelta(minutes=1),
            scope_ids={"dep_ops"},
            tool_ids=tool_ids,
            version_id="v_first_release_early_0",
        )
        assert version_count == 1
        assert sum("ownership_history" in sql for sql in statements) == 1
        assert sum("tool_versions" in sql for sql in statements) == 1
    finally:
        event.remove(app.state.engine, "before_cursor_execute", capture)
        session.close()


def test_application_metrics_no_requests_failures_expiry_and_own_scope(api, app):
    api.login("p_shen")
    start, end = _bounds(app, before=7)
    headers = {"X-Assignment-Id": "a_shen_admin"}

    def stats(metric: str, **extra):
        response = api.get(
            "/statistics",
            params={
                "metric": metric,
                "direction": "consumer",
                "period_mode": "custom",
                "from": start,
                "to": end,
                **extra,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return response.json()

    requests = stats("app_requests")
    assert requests["value"] == 0
    assert requests["data_status"] == "ok"
    assert stats("success_rate")["value"] is None
    assert stats("success_rate")["data_status"] == "ok"
    assert stats("p95_ms")["value"] is None
    grouped = stats("app_requests", group_by="department")
    dev_row = next(
        row for row in grouped["rows"] if row["department"]["id"] == "dep_dev"
    )
    assert dev_row["value"] == 0
    assert dev_row["data_status"] == "ok"

    session = app.state.session_factory()
    try:
        session.add_all(
            [
                AppRequestLog(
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
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    assert stats("app_requests")["value"] == 2
    rate = stats("success_rate")
    assert rate["value"] == 0.5
    assert rate["numerator"] == 1 and rate["denominator"] == 2
    p95 = stats("p95_ms")
    assert p95["value"] == 200
    assert p95["sample_size"] == 2

    session = app.state.session_factory()
    try:
        other = Application(
            id="app_other",
            org_id="org_1",
            owner_id="p_he",
            department_id="dep_dev",
            name="另一个应用",
            purpose="范围隔离",
            status="ACTIVE",
            api_key_hash="other_hash",
        )
        session.add(other)
        session.flush()
        session.add(
            ApplicationGrant(
                org_id="org_1",
                app_id=other.id,
                scopes=["tools.read"],
                audience_mode="OWNER_TREE",
                audience_department_ids=[],
                delegation_mode="NONE",
                status="ACTIVE",
            )
        )
        session.add(
            AppRequestLog(
                org_id="org_1",
                app_id=other.id,
                method="GET",
                path="/api/v1/tools",
                channel="REST",
                status_code=200,
                success=True,
                duration_ms=30,
                created_at=now_utc() - timedelta(minutes=3),
            )
        )
        session.commit()
        person = session.get(Person, "p_he")
        assignment = SimpleNamespace(
            id="app:metrics:own",
            org_id="org_1",
            scope_kind="APPLICATION",
            scope_id="app_1",
        )
        context = {
            "resource": "statistics",
            "assignment": assignment,
            "scope_ids": {"dep_dev"},
            "tool_ids": set(),
            "label": "应用授权范围",
        }
    finally:
        session.close()

    session = app.state.session_factory()
    try:
        own = _statistics_for_scope(
            app,
            session,
            person,
            context,
            metric="app_requests",
            direction="consumer",
        )
        assert own["value"] == 2
    finally:
        session.close()

    session = app.state.session_factory()
    try:
        other = session.get(Application, "app_other")
        if other is not None:
            other.status = "REVOKED"
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    for mutation in ("pause", "grant_expired", "app_expired", "pending"):
        session = app.state.session_factory()
        try:
            application = session.get(Application, "app_1")
            grant = session.get(ApplicationGrant, "ag_1")
            assert application is not None and grant is not None
            application.status = "ACTIVE"
            application.valid_to = None
            grant.valid_to = None
            if mutation == "pause":
                application.status = "PAUSED"
            elif mutation == "grant_expired":
                grant.valid_to = now_utc() - timedelta(minutes=1)
            elif mutation == "app_expired":
                application.valid_to = now_utc() - timedelta(minutes=1)
            else:
                application.status = "PENDING"
            session.commit()
        finally:
            session.close()
        app.state.cache.clear()
        disconnected = stats("app_requests")
        assert disconnected["data_status"] == "not_connected"
        assert disconnected["value"] is None


def test_f0_department_statistics_reconcile(api, app):
    api.login("p_zhou")
    start, end = _bounds(app, before=7)
    headers = {"X-Assignment-Id": "a_zhou_ops"}
    common = {
        "direction": "consumer",
        "period_mode": "custom",
        "from": start,
        "to": end,
    }
    summary = api.get(
        "/statistics",
        params={**common, "metric": "effective_runs"},
        headers=headers,
    ).json()
    assert summary["value"] == 5
    assert summary["scope"]["kind"] == "DEPARTMENT"
    users = api.get(
        "/statistics",
        params={**common, "metric": "active_users"},
        headers=headers,
    ).json()
    assert users["value"] == 2
    adopted = api.get(
        "/statistics",
        params={**common, "metric": "adopted_tools"},
        headers=headers,
    ).json()
    assert adopted["value"] == 2
    coverage = api.get(
        "/statistics",
        params={**common, "metric": "coverage"},
        headers=headers,
    ).json()
    assert coverage["value"] == 0.3333
    assert coverage["denominator"] == 6

    by_tool = api.get(
        "/statistics",
        params={**common, "metric": "effective_runs", "group_by": "tool"},
        headers=headers,
    ).json()
    tool_values = {row["tool"]["id"]: row["value"] for row in by_tool["rows"]}
    assert tool_values == {"t_sheet": 3, "t_figma": 2}

    by_domain = api.get(
        "/statistics",
        params={**common, "metric": "effective_runs", "group_by": "domain"},
        headers=headers,
    ).json()
    domain_values = {
        row["domain"]["id"]: row["value"] for row in by_domain["rows"]
    }
    assert domain_values == {"domain_data": 3, "domain_design": 2}

    only_sheet = api.get(
        "/statistics",
        params={
            **common,
            "metric": "effective_runs",
            "tool_id": "t_sheet",
        },
        headers=headers,
    ).json()
    assert only_sheet["value"] == 3
    sheet_domain = api.get(
        "/statistics",
        params={
            **common,
            "metric": "effective_runs",
            "domain_id": "domain_data",
        },
        headers=headers,
    ).json()
    assert sheet_domain["value"] == 3

    by_day = api.get(
        "/statistics",
        params={**common, "metric": "effective_runs", "group_by": "day"},
        headers=headers,
    ).json()
    assert len(by_day["rows"]) == 8
    assert sum(row["value"] for row in by_day["rows"]) == 5
    assert all(row["value"] is not None for row in by_day["rows"])


def test_admission_population_direction_and_department_rows(api, app):
    api.login("p_zhou")
    headers = {"X-Assignment-Id": "a_zhou_ops"}
    start, end = _bounds(app, before=7)

    public_ranking = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "contribution",
            "period_mode": "current",
        },
    )
    assert public_ranking.status_code == 200, public_ranking.text
    assert public_ranking.json()["population"] == "visible_listed"

    department_ranking = api.get(
        "/rankings",
        params={
            "entity": "department",
            "metric": "active_users",
            "period_mode": "period",
            "direction": "consumer",
        },
        headers=headers,
    )
    assert department_ranking.status_code == 200, department_ranking.text
    assert department_ranking.json()["population"] == "managed_history"
    assert {row["department"]["id"] for row in department_ranking.json()["items"]} == {
        "dep_ops"
    }

    provider_adopted = api.get(
        "/statistics",
        params={
            "metric": "adopted_tools",
            "direction": "provider",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    )
    assert provider_adopted.status_code == 200, provider_adopted.text
    assert provider_adopted.json()["population"] == "managed_history"
    assert provider_adopted.json()["data_status"] == "not_applicable"
    assert provider_adopted.json()["value"] is None

    consumer_adopted = api.get(
        "/statistics",
        params={
            "metric": "adopted_tools",
            "direction": "consumer",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers=headers,
    )
    assert consumer_adopted.status_code == 200, consumer_adopted.text
    assert consumer_adopted.json()["value"] == 2

    api.login("p_shen")
    org_rows = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "group_by": "department",
            "direction": "consumer",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert org_rows.status_code == 200, org_rows.text
    assert org_rows.json()["population"] == "managed_history"
    assert {
        row["department"]["id"] for row in org_rows.json()["rows"]
    } == {"dep_dev", "dep_ops", "dep_fin"}


def test_department_grouping_rolls_up_descendant_scope(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            Department(
                id="dep_ops_child",
                org_id="org_1",
                code="SYS_CHILD",
                name="系统运维子组",
                normalized_name="系统运维子组",
                parent_id="dep_ops",
                path_ids=["dep_root", "dep_ops", "dep_ops_child"],
                status="ACTIVE",
            )
        )
        session.add(
            Person(
                id="p_child",
                org_id="org_1",
                display_name="子组同事",
                status="ACTIVE",
            )
        )
        session.flush()
        session.add(
            Membership(
                org_id="org_1",
                person_id="p_child",
                department_id="dep_ops_child",
                is_primary=True,
                valid_from=SEED_NOW - timedelta(days=30),
            )
        )
        session.flush()
        _add_use(
            session,
            tool_id="t_sheet",
            version_id="v_12",
            person_id="p_child",
            execution_id="metrics_child_subtree_use",
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_zhou")
    start, end = _bounds(app, before=7)
    response = api.get(
        "/statistics",
        params={
            "metric": "coverage",
            "group_by": "department",
            "direction": "consumer",
            "period_mode": "custom",
            "from": start,
            "to": end,
        },
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert response.status_code == 200, response.text
    rows = {
        row["department"]["id"]: row for row in response.json()["rows"]
    }
    assert set(rows) == {"dep_ops", "dep_ops_child"}
    assert rows["dep_ops_child"]["numerator"] == 1
    assert rows["dep_ops_child"]["denominator"] == 1
    assert rows["dep_ops"]["numerator"] == 3
    assert rows["dep_ops"]["denominator"] == 7


def test_delegated_app_scope_keeps_own_application_metrics(api, app):
    session = app.state.session_factory()
    try:
        application = session.get(Application, "app_1")
        grant = session.get(ApplicationGrant, "ag_1")
        assert application is not None and grant is not None
        application.scopes = [
            *list(application.scopes or []),
            "statistics.read",
        ]
        grant.scopes = [
            *list(grant.scopes or []),
            "statistics.read",
        ]
        grant.audience_mode = "SELECTED"
        grant.audience_department_ids = ["dep_ops"]
        grant.delegation_mode = "USER"
        session.add_all(
            [
                AppRequestLog(
                    org_id="org_1",
                    app_id="app_1",
                    method="GET",
                    path="/api/v1/tools",
                    channel="REST",
                    status_code=200,
                    success=True,
                    duration_ms=15,
                    person_id="p_zhou",
                    created_at=now_utc() - timedelta(minutes=5),
                ),
                AppRequestLog(
                    org_id="org_1",
                    app_id="app_1",
                    method="POST",
                    path="/mcp",
                    channel="MCP",
                    status_code=200,
                    success=False,
                    duration_ms=120,
                    person_id="p_zhou",
                    created_at=now_utc() - timedelta(minutes=4),
                ),
            ]
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.logout()
    headers = {
        "X-App-Key": "eh_demo_app_key_1",
        "X-Delegated-Person": "p_zhou",
    }
    start, end = _bounds(app, before=7)
    mcp_base = {
        "metric": "app_requests",
        "direction": "consumer",
        "period_mode": "custom",
        "from": start,
        "to": end,
    }
    helper_base = {
        "metric": "app_requests",
        "direction": "consumer",
        "period_mode": "custom",
        "from_": start,
        "to": end,
    }
    session = app.state.session_factory()
    try:
        person = session.get(Person, "p_zhou")
        assert person is not None
        assignment = SimpleNamespace(
            id="app:app_1:statistics.read:p_zhou:dep_ops:dep_ops",
            org_id="org_1",
            scope_kind="APPLICATION",
            scope_id="app_1",
        )
        context = {
            "resource": "statistics",
            "assignment": assignment,
            "scope_ids": {"dep_ops"},
            "tool_ids": set(),
            "label": "报表自动化 · 授权范围",
        }
        summary = _statistics_for_scope(
            app, session, person, context, **helper_base
        )
        assert summary["value"] == 2
        assert summary["data_status"] == "ok"
        assert summary["population"] == "managed_history"

        grouped = _statistics_for_scope(
            app,
            session,
            person,
            context,
            **helper_base,
            group_by="department",
        )
        assert grouped["value"] == 2
        assert grouped["rows"] == []
        assert grouped["breakdown_status"] == "partial"

        daily = _statistics_for_scope(
            app,
            session,
            person,
            context,
            **helper_base,
            group_by="day",
        )
        assert sum(row["value"] for row in daily["rows"]) == 2
    finally:
        session.close()

    app.state.cache.clear()
    response = api.client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_statistics", "arguments": mcp_base},
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert "isError" not in result, result
    assert result["structuredContent"]["value"] == 2
    assert result["structuredContent"]["data_status"] == "ok"
