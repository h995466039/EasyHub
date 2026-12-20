"""RA-02 §3.3 trend_metric and trend_meta contracts for statistics and rankings."""

from __future__ import annotations


def test_statistics_trend_meta_is_explicit_and_cache_separated(api):
    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}

    default_response = api.get(
        "/statistics",
        params={"metric": "effective_runs"},
        headers=headers,
    )
    assert default_response.status_code == 200, default_response.text
    default_body = default_response.json()
    assert default_body["metric"] == "effective_runs"
    assert default_body["trend_metric"] == "effective_runs"
    assert default_body["trend_meta"] == {
        "key": "effective_runs",
        "label": "有效使用",
        "unit": "次",
        "basis": "period",
        "source": "授权接入方回传的 USE_SUCCEEDED；网页浏览与下载不计入。",
        "deduplication": "按跨来源 execution_id 去重；重复回传保留一条事实。",
    }

    contribution_response = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "trend_metric": "contribution",
        },
        headers=headers,
    )
    assert contribution_response.status_code == 200, contribution_response.text
    contribution_body = contribution_response.json()
    assert contribution_body["metric"] == "effective_runs"
    assert contribution_body["trend_metric"] == "contribution"
    assert contribution_body["trend_meta"]["key"] == "contribution"
    assert contribution_body["trend_meta"]["label"] == "贡献积分"
    assert contribution_body["trend_meta"]["unit"] == "分"
    assert contribution_body["trend_meta"]["basis"] == "period"

    cached_default = api.get(
        "/statistics",
        params={"metric": "effective_runs"},
        headers=headers,
    )
    assert cached_default.status_code == 200, cached_default.text
    assert cached_default.json()["trend_metric"] == "effective_runs"
    assert cached_default.json()["trend_meta"]["key"] == "effective_runs"

    invalid = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "trend_metric": "not_a_metric",
        },
        headers=headers,
    )
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["code"] == "VALIDATION_ERROR"
    assert invalid.json()["fields"] == [
        {"path": "trend_metric", "message": "请选择已定义的趋势指标"}
    ]

    personal_only = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "trend_metric": "favorites",
        },
        headers=headers,
    )
    assert personal_only.status_code == 422, personal_only.text
    assert personal_only.json()["fields"][0]["path"] == "trend_metric"


def test_statistics_uses_dedicated_cache_ttl_and_honors_cache_disable(
    api, app, monkeypatch
):
    from dataclasses import replace

    import app.routers.statistics as statistics_router

    captured: list[float] = []
    original = statistics_router.cache_set

    def capture_cache_set(app_instance, key, value, ttl):
        captured.append(ttl)
        return original(app_instance, key, value, ttl)

    monkeypatch.setattr(statistics_router, "cache_set", capture_cache_set)
    api.login("p_shen")
    headers = {"X-Assignment-Id": "a_shen_admin"}

    response = api.get(
        "/statistics",
        params={"metric": "effective_runs", "group_by": "department"},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert captured == [300]

    app.state.settings = replace(app.state.settings, cache_ttl_seconds=0)
    captured.clear()
    disabled = api.get(
        "/statistics",
        params={"metric": "downloads", "group_by": "department"},
        headers=headers,
    )
    assert disabled.status_code == 200, disabled.text
    assert captured == []


def test_rankings_trend_meta_is_explicit_and_bound_to_cache_and_cursor(api):
    api.login("p_zhou")
    headers = {"X-Assignment-Id": "a_zhou_ops"}

    default_response = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "downloads",
            "period_mode": "period",
            "limit": 1,
        },
        headers=headers,
    )
    assert default_response.status_code == 200, default_response.text
    default_body = default_response.json()
    assert default_body["metric"] == "downloads"
    assert default_body["trend_metric"] == "downloads"
    assert default_body["trend_meta"] == {
        "key": "downloads",
        "label": "成功下载次数",
        "unit": "次",
        "basis": "period",
        "source": "DOWNLOAD_COMPLETED 事实。",
        "deduplication": "同一分发会话重试或分段合并为一次。",
    }

    contribution_response = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "downloads",
            "trend_metric": "contribution",
            "period_mode": "period",
            "limit": 1,
        },
        headers=headers,
    )
    assert contribution_response.status_code == 200, contribution_response.text
    contribution_body = contribution_response.json()
    assert contribution_body["metric"] == "downloads"
    assert contribution_body["trend_metric"] == "contribution"
    assert contribution_body["trend_meta"]["key"] == "contribution"
    assert contribution_body["trend_meta"]["label"] == "贡献积分"
    assert contribution_body["trend_meta"]["unit"] == "分"

    cached_default = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "downloads",
            "period_mode": "period",
            "limit": 1,
        },
        headers=headers,
    )
    assert cached_default.status_code == 200, cached_default.text
    assert cached_default.json()["trend_metric"] == "downloads"

    current_response = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "favorites",
            "period_mode": "current",
        },
        headers=headers,
    )
    assert current_response.status_code == 200, current_response.text
    current_body = current_response.json()
    assert current_body["trend_metric"] == "favorites"
    assert current_body["trend_meta"]["label"] == "有效收藏"
    assert current_body["trend_meta"]["unit"] == "个"
    assert current_body["trend_meta"]["basis"] == "current"

    first_page = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "contribution",
            "period_mode": "current",
            "trend_metric": "contribution",
            "limit": 1,
        },
        headers=headers,
    )
    assert first_page.status_code == 200, first_page.text
    cursor = first_page.json()["next_cursor"]
    assert cursor
    mismatched_cursor = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "contribution",
            "period_mode": "current",
            "trend_metric": "effective_runs",
            "cursor": cursor,
            "limit": 1,
        },
        headers=headers,
    )
    assert mismatched_cursor.status_code == 422, mismatched_cursor.text
    assert mismatched_cursor.json()["code"] == "INVALID_CURSOR"

    invalid = api.get(
        "/rankings",
        params={
            "entity": "tool",
            "metric": "contribution",
            "trend_metric": "not_a_metric",
        },
        headers=headers,
    )
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["code"] == "VALIDATION_ERROR"
    assert invalid.json()["fields"] == [
        {"path": "trend_metric", "message": "请选择已定义的趋势指标"}
    ]
