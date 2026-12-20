"""Regression tests for review-period statistics.

Spec contract: a person has one current valid review per tool; version views
only count reviews whose experienced version matches; period analysis follows
in-period rating changes and the last valid state as of each period end.
Retraction is never a zero-star rating, and text-only edits do not create a
rating change or reassign its provider attribution.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import OwnershipHistory, Review, ReviewRevision, ToolVersion
from app.seed import NOW as SEED_NOW
from app.timeutil import day_start, local

ADMIN_HEADERS = {"X-Assignment-Id": "a_shen_admin"}
OPS_HEADERS = {"X-Assignment-Id": "a_zhou_ops"}


def _anchor(app):
    return local(SEED_NOW, app.state.settings.time_zone).date() - timedelta(days=14)


def _moment(app, anchor, offset: int, hour: int = 12) -> datetime:
    tz = app.state.settings.time_zone
    return day_start(anchor + timedelta(days=offset), tz) + timedelta(hours=hour)


def _params(anchor, days: int, **extra) -> dict:
    return {
        "period_mode": "custom",
        "from": anchor.isoformat(),
        "to": (anchor + timedelta(days=days)).isoformat(),
        "direction": "provider",
        **extra,
    }


def _add_review(session, *, review_id, tool_id, person_id, states) -> None:
    first_when = states[0][0]
    last_when, last_score, last_text, last_state, last_version = states[-1]
    session.add(
        Review(
            id=review_id,
            org_id="org_1",
            tool_id=tool_id,
            person_id=person_id,
            version_id=last_version,
            score=last_score,
            text=last_text,
            state=last_state,
            revision=len(states),
            created_at=first_when,
            updated_at=last_when,
        )
    )
    for index, (when, score, text, state, version_id) in enumerate(states, start=1):
        session.add(
            ReviewRevision(
                id=f"rvh_{review_id}_{index}",
                review_id=review_id,
                score=score,
                text=text,
                state=state,
                version_id=version_id,
                actor_id=person_id,
                created_at=when,
            )
        )


def _add_second_sheet_version(session, published_at: datetime) -> None:
    current = session.get(ToolVersion, "v_12")
    assert current is not None
    session.add(
        ToolVersion(
            id="v_sheet_11",
            tool_id="t_sheet",
            semver="1.1.0",
            change_note="review-period regression fixture",
            state="APPROVED",
            source_type="FILE",
            source_confirmed=True,
            artifact_id=current.artifact_id,
            manifest=dict(current.manifest or {}),
            domain_id="domain_dev",
            kind=current.kind,
            name=current.name,
            summary=current.summary,
            instructions=current.instructions,
            tags=list(current.tags or []),
            icon_key=current.icon_key,
            audience_mode="SELECTED",
            audience_department_ids=["dep_ops"],
            published_at=published_at,
        )
    )


def _seed_period_reviews(app):
    anchor = _anchor(app)

    def m(offset: int, hour: int = 12) -> datetime:
        return _moment(app, anchor, offset, hour)

    session = app.state.session_factory()
    try:
        _add_second_sheet_version(session, m(-6))
        _add_review(
            session,
            review_id="rvp_sun",
            tool_id="t_sheet",
            person_id="p_sun",
            states=[
                (m(-3), 5, "initial", "ACTIVE", "v_12"),
                (m(1), 5, "text edit only", "ACTIVE", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_he",
            tool_id="t_sheet",
            person_id="p_he",
            states=[
                (m(-3), 3, "initial", "ACTIVE", "v_12"),
                (m(1), 5, "score raised", "ACTIVE", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_liang",
            tool_id="t_sheet",
            person_id="p_liang",
            states=[
                (m(2), 4, "created in period", "ACTIVE", "v_12"),
                (m(3), 4, "text edit only", "ACTIVE", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_chen",
            tool_id="t_sheet",
            person_id="p_chen",
            states=[
                (m(-3), 5, "initial", "ACTIVE", "v_12"),
                (m(1), 5, "withdrawn", "RETRACTED", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_wang",
            tool_id="t_sheet",
            person_id="p_wang",
            states=[
                (m(-3), 4, "initial", "ACTIVE", "v_12"),
                (m(-1), 4, "withdrawn before period", "RETRACTED", "v_12"),
                (m(1), 4, "restored in period", "ACTIVE", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_zhao",
            tool_id="t_sheet",
            person_id="p_zhao",
            states=[
                (m(2), 5, "created in period", "ACTIVE", "v_12"),
                (m(3), 5, "withdrawn later in period", "RETRACTED", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_xu",
            tool_id="t_sheet",
            person_id="p_xu",
            states=[(m(-10), 5, "unchanged", "ACTIVE", "v_12")],
        )
        _add_review(
            session,
            review_id="rvp_qi",
            tool_id="t_sheet",
            person_id="p_qi",
            states=[(m(5), 5, "created after period", "ACTIVE", "v_12")],
        )
        _add_review(
            session,
            review_id="rvp_new",
            tool_id="t_sheet",
            person_id="p_new",
            states=[(m(2), 2, "created in period", "ACTIVE", "v_12")],
        )
        _add_review(
            session,
            review_id="rvp_r1",
            tool_id="t_sheet",
            person_id="p_r1",
            states=[
                (m(-3), 1, "initial", "ACTIVE", "v_12"),
                (m(2), 3, "score changed", "ACTIVE", "v_12"),
            ],
        )
        _add_review(
            session,
            review_id="rvp_s2",
            tool_id="t_sheet",
            person_id="p_s2",
            states=[
                (m(2), 1, "other version", "ACTIVE", "v_sheet_11"),
            ],
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()
    return anchor


def test_review_period_uses_in_period_rating_changes_and_final_state(api, app):
    anchor = _seed_period_reviews(app)
    api.login("p_shen")

    v12_count = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="review_count", tool_id="t_sheet", version_id="v_12"
        ),
        headers=ADMIN_HEADERS,
    )
    assert v12_count.status_code == 200, v12_count.text
    assert v12_count.json()["value"] == 5
    assert v12_count.json()["sample_size"] == 5

    v12_avg = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="rating_avg", tool_id="t_sheet", version_id="v_12"
        ),
        headers=ADMIN_HEADERS,
    )
    assert v12_avg.status_code == 200, v12_avg.text
    avg_body = v12_avg.json()
    assert avg_body["data_status"] == "ok"
    assert avg_body["numerator"] == 18
    assert avg_body["denominator"] == 5
    assert avg_body["sample_size"] == 5
    assert avg_body["value"] == 3.6

    all_versions = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="review_count", tool_id="t_sheet"),
        headers=ADMIN_HEADERS,
    ).json()
    assert all_versions["value"] == 6

    other_version = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="review_count",
            tool_id="t_sheet",
            version_id="v_sheet_11",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert other_version["value"] == 1
    small_avg = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="rating_avg",
            tool_id="t_sheet",
            version_id="v_sheet_11",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert small_avg["data_status"] == "suppressed"
    assert small_avg["value"] is None
    assert small_avg["numerator"] is None
    assert small_avg["denominator"] is None
    assert small_avg["sample_size"] is None

    zero_count = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="review_count", version_id="v_report"),
        headers=ADMIN_HEADERS,
    ).json()
    assert zero_count["value"] == 0
    zero_avg = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="rating_avg", version_id="v_report"),
        headers=ADMIN_HEADERS,
    ).json()
    assert zero_avg["value"] is None
    assert zero_avg["sample_size"] is None

    half_window = api.get(
        "/statistics",
        params=_params(
            anchor, 2, metric="review_count", tool_id="t_sheet", version_id="v_12"
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert half_window["value"] == 2


def test_review_period_groupings_do_not_repeat_current_rating(api, app):
    anchor = _seed_period_reviews(app)
    api.login("p_shen")

    by_day = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="review_count",
            group_by="day",
            tool_id="t_sheet",
            version_id="v_12",
        ),
        headers=ADMIN_HEADERS,
    )
    assert by_day.status_code == 200, by_day.text
    day_rows = by_day.json()["rows"]
    assert [row["date"] for row in day_rows] == [
        (anchor + timedelta(days=offset)).isoformat() for offset in range(4)
    ]
    # Each day is its own period. p_zhao was active at the end of day 2 and
    # withdrawn on day 3, so it appears only on day 2, not on later days.
    assert [row["value"] for row in day_rows] == [0, 2, 4, 0]

    daily_avg = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="rating_avg",
            group_by="day",
            tool_id="t_sheet",
            version_id="v_12",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert all(
        row["data_status"] == "suppressed"
        and row["value"] is None
        and row["sample_size"] is None
        for row in daily_avg["rows"]
    )

    tool_count = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="review_count", group_by="tool"),
        headers=ADMIN_HEADERS,
    ).json()
    assert [
        (row["tool"]["id"], row["value"]) for row in tool_count["rows"]
    ] == [("t_sheet", 6)]

    tool_avg = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="rating_avg",
            group_by="tool",
            tool_id="t_sheet",
            version_id="v_12",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert len(tool_avg["rows"]) == 1
    assert tool_avg["rows"][0]["value"] == 3.6
    assert tool_avg["rows"][0]["numerator"] == 18
    assert tool_avg["rows"][0]["denominator"] == 5

    empty_tool = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="review_count", group_by="tool", tool_id="t_report"
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert empty_tool["rows"] == []

    domain_count = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="review_count", group_by="domain"),
        headers=ADMIN_HEADERS,
    ).json()
    domain_values = {
        row["domain"]["id"]: row["value"] for row in domain_count["rows"]
    }
    assert domain_values == {"domain_data": 5, "domain_dev": 1}

    domain_avg = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="rating_avg", group_by="domain"),
        headers=ADMIN_HEADERS,
    ).json()
    by_domain_id = {row["domain"]["id"]: row for row in domain_avg["rows"]}
    assert by_domain_id["domain_data"]["value"] == 3.6
    assert by_domain_id["domain_data"]["sample_size"] == 5
    assert by_domain_id["domain_dev"]["value"] is None
    assert by_domain_id["domain_dev"]["data_status"] == "suppressed"
    assert by_domain_id["domain_dev"]["sample_size"] is None

    domain_filtered = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="review_count",
            tool_id="t_sheet",
            version_id="v_12",
            domain_id="domain_data",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert domain_filtered["value"] == 5


def test_review_period_domain_filter_uses_experience_version_at_period_end(api, app):
    anchor = _anchor(app)

    def m(offset: int, hour: int = 12) -> datetime:
        return _moment(app, anchor, offset, hour)

    session = app.state.session_factory()
    try:
        _add_second_sheet_version(session, m(-6))
        _add_review(
            session,
            review_id="rvp_domain",
            tool_id="t_sheet",
            person_id="p_xu",
            states=[
                (m(-10), 5, "initial", "ACTIVE", "v_12"),
                (m(2), 4, "score changed", "ACTIVE", "v_12"),
                (m(5), 4, "experience version changed", "ACTIVE", "v_sheet_11"),
            ],
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()
    api.login("p_shen")

    in_data_domain = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="review_count", domain_id="domain_data"
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert in_data_domain["value"] == 1

    in_dev_domain = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="review_count", domain_id="domain_dev"
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert in_dev_domain["value"] == 0

    by_version = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="review_count",
            tool_id="t_sheet",
            version_id="v_12",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert by_version["value"] == 1

    moved_version = api.get(
        "/statistics",
        params=_params(
            anchor,
            4,
            metric="review_count",
            tool_id="t_sheet",
            version_id="v_sheet_11",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert moved_version["value"] == 0

    grouped = api.get(
        "/statistics",
        params=_params(anchor, 4, metric="review_count", group_by="domain"),
        headers=ADMIN_HEADERS,
    ).json()
    assert {
        row["domain"]["id"]: row["value"] for row in grouped["rows"]
    } == {"domain_data": 1}

    later_window = api.get(
        "/statistics",
        params=_params(
            anchor,
            6,
            metric="review_count",
            tool_id="t_sheet",
            version_id="v_sheet_11",
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert later_window["value"] == 1


def test_review_text_edit_does_not_move_provider_attribution(api, app):
    anchor = _anchor(app)

    def m(offset: int, hour: int = 12) -> datetime:
        return _moment(app, anchor, offset, hour)

    session = app.state.session_factory()
    try:
        history = session.scalars(
            select(OwnershipHistory).where(OwnershipHistory.id == "oh_t_excel")
        ).one()
        history.valid_to = m(2)
        session.add(
            OwnershipHistory(
                id="oh_t_excel_transfer",
                tool_id="t_excel",
                owner_dept_id="dep_dev",
                maintainer_id="p_liang",
                valid_from=m(2),
            )
        )
        _add_review(
            session,
            review_id="rvp_attr",
            tool_id="t_excel",
            person_id="p_sun",
            states=[
                (m(0), 3, "initial", "ACTIVE", "v_excel"),
                (m(1), 5, "rating raised", "ACTIVE", "v_excel"),
                (m(2, 14), 5, "text only after transfer", "ACTIVE", "v_excel"),
            ],
        )
        session.commit()
    finally:
        session.close()
    app.state.cache.clear()

    api.login("p_zhou")
    ops_scope = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="review_count", tool_id="t_excel"
        ),
        headers=OPS_HEADERS,
    )
    assert ops_scope.status_code == 200, ops_scope.text
    assert ops_scope.json()["value"] == 1

    api.login("p_shen")
    admin_scope = api.get(
        "/statistics",
        params=_params(
            anchor, 4, metric="review_count", tool_id="t_excel"
        ),
        headers=ADMIN_HEADERS,
    ).json()
    assert admin_scope["value"] == 1
