"""Idempotency keys bind the acting assignment and request query."""

from __future__ import annotations


def test_idempotency_key_binds_assignment(api):
    api.login("p_lin")
    first = api.post(
        "/tools",
        json={"kind": "UTILITY", "name": "幂等任职绑定工具"},
        key="assignment-bound-key",
    )
    assert first.status_code == 201, first.text

    changed = api.post(
        "/tools",
        json={"kind": "UTILITY", "name": "幂等任职绑定工具"},
        key="assignment-bound-key",
        headers={"X-Assignment-Id": "a_lin_creator"},
    )
    assert changed.status_code == 409
    assert changed.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_idempotency_key_binds_query_string(api):
    api.login("p_lin")
    first = api.post(
        "/tools?probe=one",
        json={"kind": "UTILITY", "name": "幂等查询绑定工具"},
        key="query-bound-key",
    )
    assert first.status_code == 422

    changed = api.post(
        "/tools?probe=two",
        json={"kind": "UTILITY", "name": "幂等查询绑定工具"},
        key="query-bound-key",
    )
    assert changed.status_code == 409
    assert changed.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_unauthenticated_write_cannot_bypass_authentication(client):
    response = client.post(
        "/api/v1/tools",
        headers={"Idempotency-Key": "anonymous-key"},
        json={"kind": "UTILITY", "name": "匿名工具"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"
