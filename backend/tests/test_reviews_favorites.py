"""Favorites and reviews: one effective row, score transitions, ETags."""

from __future__ import annotations

from tests.utils import etag, score_entries


def test_favorite_is_idempotent_and_reversed(api, app):
    api.login("p_zhou")
    first = api.put("/tools/t_sheet/favorite").json()
    assert first == {"my_favorite": True, "favorites": 2}
    repeat = api.put("/tools/t_sheet/favorite").json()
    assert repeat == {"my_favorite": True, "favorites": 2}
    removed = api.delete("/tools/t_sheet/favorite").json()
    assert removed == {"my_favorite": False, "favorites": 1}
    entries = score_entries(app, tool_id="t_sheet", reason="FAVORITE", person_id="p_lin")
    assert any(entry.delta == 2 and entry.reversal_of is None for entry in entries)
    assert any(entry.delta == -2 and entry.reversal_of for entry in entries)
    restored = api.put("/tools/t_sheet/favorite").json()
    assert restored["favorites"] == 2
    detail = api.get("/tools/t_sheet").json()
    assert detail["my_favorite"] is True


def test_review_transitions_and_retraction(api, app):
    api.login("p_zhou")
    listing = api.get("/tools/t_sheet/reviews").json()
    assert listing["total"] == 1
    assert listing["rating_avg"] == 5.0
    assert listing["my_review"]["etag"] == etag(1)
    assert listing["my_review"]["author"]["id"] == "p_zhou"

    updated = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(1)},
        json={"version_id": "v_12", "score": 4, "text": "改四星"},
    )
    assert updated.status_code == 200
    updated_body = updated.json()
    assert updated_body["review_count"] == 1
    assert updated_body["rating_avg"] == 4.0
    assert updated_body["my_review"]["author"]["id"] == "p_zhou"
    assert updated_body["my_review"]["score"] == 4
    assert updated_body["my_review"]["text"] == "改四星"
    assert updated_body["my_review"]["etag"] == etag(2)
    assert updated.headers["etag"] == etag(2)
    detail = api.get("/tools/t_sheet").json()
    assert detail["my_review"]["author"]["id"] == "p_zhou"
    assert detail["my_review"]["score"] == 4

    downgraded = api.put(
        "/tools/t_sheet/reviews/me",
        headers={"If-Match": etag(2)},
        json={"version_id": "v_12", "score": 3, "text": "降到三星"},
    )
    assert downgraded.status_code == 200
    assert downgraded.json()["rating_avg"] == 3.0
    assert downgraded.json()["review_count"] == 1
    entries = score_entries(app, tool_id="t_sheet", reason="POSITIVE_REVIEW", person_id="p_lin")
    assert any(entry.delta == 3 and entry.reversal_of is None for entry in entries)
    assert any(entry.delta == -3 and entry.reversal_of for entry in entries)

    removed = api.delete(
        "/tools/t_sheet/reviews/me", headers={"If-Match": etag(3)}
    )
    assert removed.status_code == 200
    assert removed.json()["my_review"] is None
    assert removed.json()["review_count"] == 0
    assert removed.json()["rating_avg"] is None
    assert api.get("/tools/t_sheet/reviews").json()["rating_avg"] is None
    assert api.get("/tools/t_sheet").json()["my_review"] is None


def test_new_review_returns_mutation_payload_and_author(api):
    api.login("p_sun")
    created = api.put(
        "/tools/t_sheet/reviews/me",
        json={"version_id": "v_12", "score": 5, "text": "新建评价"},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["review_count"] == 2
    assert body["rating_avg"] == 5.0
    assert body["my_review"]["author"]["id"] == "p_sun"
    assert body["my_review"]["score"] == 5
    assert body["my_review"]["text"] == "新建评价"
    assert body["my_review"]["etag"] == etag(1)
    assert created.headers["etag"] == etag(1)
    assert api.get("/tools/t_sheet/reviews").json()["my_review"]["author"]["id"] == "p_sun"
    assert api.get("/tools/t_sheet").json()["my_review"]["author"]["id"] == "p_sun"


def test_review_requires_precondition(api):
    api.login("p_zhou")
    response = api.put(
        "/tools/t_sheet/reviews/me",
        json={"version_id": "v_12", "score": 4, "text": "更新"},
    )
    assert response.status_code == 428
    assert response.json()["code"] == "PRECONDITION_REQUIRED"


def test_author_cannot_review_or_favorite(api):
    api.login("p_lin")
    favorite = api.put("/tools/t_sheet/favorite")
    assert favorite.status_code == 403
    assert favorite.json()["code"] == "SELF_ACTION_FORBIDDEN"
    review = api.put(
        "/tools/t_sheet/reviews/me",
        json={"version_id": "v_12", "score": 5, "text": "自评"},
    )
    assert review.status_code == 403
    assert review.json()["code"] == "SELF_ACTION_FORBIDDEN"


def test_review_score_validation(api):
    api.login("p_sun")
    response = api.put(
        "/tools/t_sheet/reviews/me",
        json={"version_id": "v_12", "score": 6, "text": "越界"},
    )
    assert response.status_code == 422
