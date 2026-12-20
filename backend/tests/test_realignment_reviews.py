"""Cross-version review identity and ETag contracts."""

from __future__ import annotations

from sqlalchemy import func, select

from app.models import Review, ReviewRevision, ToolVersion
from app.timeutil import now_utc
from tests.utils import etag


def _add_second_version(app) -> None:
    session = app.state.session_factory()
    try:
        current = session.get(ToolVersion, "v_12")
        assert current is not None
        session.add(
            ToolVersion(
                id="v_sheet_11",
                tool_id="t_sheet",
                semver="1.1.0",
                change_note="跨版本评价契约夹具",
                state="APPROVED",
                source_type="FILE",
                source_confirmed=True,
                artifact_id=current.artifact_id,
                manifest=dict(current.manifest or {}),
                domain_id=current.domain_id,
                kind=current.kind,
                name=current.name,
                summary=current.summary,
                instructions=current.instructions,
                tags=list(current.tags or []),
                icon_key=current.icon_key,
                audience_mode="SELECTED",
                audience_department_ids=["dep_ops"],
                published_at=now_utc(),
            )
        )
        session.commit()
    finally:
        session.close()


def test_review_cross_version_etag_edit_retract_and_restore(api, app):
    _add_second_version(app)
    api.login("p_zhou")

    other_version = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_sheet_11"}
    )
    assert other_version.status_code == 200, other_version.text
    body = other_version.json()
    assert body["items"] == []
    assert body["total"] == 0
    assert body["rating_avg"] is None
    assert body["my_review"] is None
    assert body["my_review_state"] == "NONE"
    assert body["my_review_etag"] is None
    assert body["my_review_any_version"]["version_id"] == "v_12"
    assert body["my_review_any_version"]["score"] == 5
    assert body["my_review_any_version"]["etag"] == etag(1)
    assert body["my_review_tool_state"] == "ACTIVE"
    assert body["my_review_tool_etag"] == etag(1)
    assert body["my_review_tool_version_id"] == "v_12"

    moved = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(1)},
        json={
            "version_id": "v_sheet_11",
            "score": 4,
            "text": "改评并迁移体验版本",
        },
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["review_count"] == 1
    assert moved.json()["rating_avg"] == 4.0
    assert moved.headers["etag"] == etag(2)

    old_version = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_12"}
    ).json()
    assert old_version["items"] == []
    assert old_version["total"] == 0
    assert old_version["rating_avg"] is None
    assert old_version["my_review"] is None
    assert old_version["my_review_state"] == "NONE"
    assert old_version["my_review_tool_state"] == "ACTIVE"
    assert old_version["my_review_tool_etag"] == etag(2)
    assert old_version["my_review_any_version"]["version_id"] == "v_sheet_11"

    unfiltered = api.get("/tools/t_sheet/reviews").json()
    assert unfiltered["total"] == 1
    assert unfiltered["rating_avg"] == 4.0
    assert unfiltered["items"][0]["version_id"] == "v_sheet_11"
    assert unfiltered["my_review"]["etag"] == etag(2)

    stale = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(1)},
        json={"version_id": "v_12", "score": 3, "text": "过期修订"},
    )
    assert stale.status_code == 412
    assert stale.json()["code"] == "REVISION_MISMATCH"
    unchanged = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_sheet_11"}
    ).json()
    assert unchanged["items"][0]["score"] == 4
    assert unchanged["my_review_tool_etag"] == etag(2)

    retracted = api.delete(
        "/tools/t_sheet/reviews/me", headers={"If-Match": etag(2)}
    )
    assert retracted.status_code == 200, retracted.text
    assert retracted.json()["my_review_state"] == "RETRACTED"
    assert retracted.json()["my_review_etag"] == etag(3)

    retracted_old = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_12"}
    ).json()
    assert retracted_old["my_review_state"] == "NONE"
    assert retracted_old["my_review_etag"] is None
    assert retracted_old["my_review_tool_state"] == "RETRACTED"
    assert retracted_old["my_review_tool_etag"] == etag(3)
    assert retracted_old["my_review_any_version"] is None

    restored = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(3)},
        json={"version_id": "v_12", "score": 4, "text": "恢复并回到旧版"},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["my_review_state"] == "ACTIVE"
    assert restored.json()["my_review"]["version_id"] == "v_12"
    assert restored.json()["my_review"]["etag"] == etag(4)

    session = app.state.session_factory()
    try:
        review_count = session.scalar(
            select(func.count(Review.id)).where(
                Review.tool_id == "t_sheet", Review.person_id == "p_zhou"
            )
        )
        history_count = session.scalar(
            select(func.count(ReviewRevision.id)).where(
                ReviewRevision.review_id == "rv_t_sheet_p_zhou"
            )
        )
        assert review_count == 1
        assert history_count == 4
    finally:
        session.close()


def test_new_review_version_filter_keeps_tool_metadata_without_duplicates(api, app):
    _add_second_version(app)
    api.login("p_sun")

    before = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_sheet_11"}
    ).json()
    assert before["my_review_state"] == "NONE"
    assert before["my_review_tool_state"] == "NONE"
    assert before["my_review_tool_etag"] is None
    assert before["my_review_any_version"] is None

    created = api.put(
        "/tools/t_sheet/reviews/me",
        json={"version_id": "v_sheet_11", "score": 5, "text": "新版评价"},
    )
    assert created.status_code == 200, created.text
    assert created.headers["etag"] == etag(1)

    current = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_12"}
    ).json()
    assert current["items"][0]["author"]["id"] == "p_zhou"
    assert current["my_review"] is None
    assert current["my_review_tool_state"] == "ACTIVE"
    assert current["my_review_tool_etag"] == etag(1)
    assert current["my_review_any_version"]["version_id"] == "v_sheet_11"
    assert current["my_review_tool_version_id"] == "v_sheet_11"

    revised = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(1)},
        json={"version_id": "v_12", "score": 3, "text": "改到旧版并降星"},
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["review_count"] == 2
    assert revised.json()["rating_avg"] == 4.0

    old_version = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_12"}
    ).json()
    new_version = api.get(
        "/tools/t_sheet/reviews", params={"version_id": "v_sheet_11"}
    ).json()
    assert old_version["total"] == 2
    assert new_version["total"] == 0
    assert old_version["rating_avg"] == 4.0
    assert new_version["rating_avg"] is None

    session = app.state.session_factory()
    try:
        count = session.scalar(
            select(func.count(Review.id)).where(
                Review.tool_id == "t_sheet", Review.person_id == "p_sun"
            )
        )
        assert count == 1
    finally:
        session.close()
