"""RA-07 verifiable delegation credentials and one-time secret delivery."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import (
    AppRequestLog,
    Application,
    ApplicationDelegation,
    ApplicationGrant,
    Audit,
    Download,
    IdempotencyRecord,
    Membership,
    Person,
    UsageFact,
)
from app.security import hash_token
from app.timeutil import now_utc
from tests.utils import Api

SEED_APP_KEY = "eh_demo_app_key_1"


def _create_active_app(
    api: Api,
    *,
    name: str,
    grants: list[dict],
) -> tuple[str, str, dict[str, dict]]:
    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": name, "purpose": "委托凭证与授权交集验收"},
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    requests: list[tuple[str, dict]] = []
    for index, grant in enumerate(grants):
        response = api.post(
            f"/applications/{app_id}/grant-requests",
            json={
                "scopes": grant["scopes"],
                "audience": {
                    "mode": grant.get("audience_mode", "OWNER_TREE"),
                    "department_ids": grant.get("audience_department_ids", []),
                },
                "delegation_mode": grant.get("delegation_mode", "USER"),
                "purpose": f"第 {index + 1} 份授权申请",
            },
        )
        assert response.status_code == 201, response.text
        requests.append((grant.get("key", f"grant_{index}"), response.json()))

    approved_grants: dict[str, dict] = {}
    for label, grant_request in requests:
        api.login("p_shen")
        approved = api.post(
            f"/applications/{app_id}/grants",
            headers={
                "X-Assignment-Id": "a_shen_admin",
                "If-Match": grant_request["etag"],
            },
            json={"request_id": grant_request["id"]},
        )
        assert approved.status_code == 201, approved.text
        approved_grants[label] = approved.json()

    api.login("p_he")
    current = api.get(f"/applications/{app_id}")
    assert current.status_code == 200, current.text
    rotated = api.post(
        f"/applications/{app_id}/rotate-key",
        headers={"If-Match": current.json()["etag"]},
    )
    assert rotated.status_code == 200, rotated.text
    api.logout()
    return app_id, rotated.json()["api_key"], approved_grants


def _issue_token(
    api: Api,
    *,
    app_id: str,
    grant_id: str,
    person_id: str = "p_new",
    key: str | None = None,
) -> dict:
    api.login(person_id)
    response = api.post(
        f"/applications/{app_id}/delegation-tokens",
        json={"grant_id": grant_id},
        key=key,
    )
    api.logout()
    return response


def _app_headers(key: str, token: str | None = None) -> dict[str, str]:
    headers = {"X-App-Key": key}
    if token:
        headers["X-Delegation-Token"] = token
    return headers


def _mcp_call(
    api: Api,
    key: str,
    name: str,
    arguments: dict | None = None,
    *,
    token: str | None = None,
    extra: dict | None = None,
):
    headers = _app_headers(key, token)
    if extra:
        headers.update(extra)
    return api.client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )


def _mcp_list(api: Api, key: str, *, token: str | None = None, extra: dict | None = None):
    headers = _app_headers(key, token)
    if extra:
        headers.update(extra)
    return api.client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )


def _usage_body(**overrides) -> dict:
    body = {
        "event_id": "evt_delegation_1",
        "execution_id": "run_delegation_1",
        "tool_id": "t_sheet",
        "version_id": "v_12",
        "type": "USE_SUCCEEDED",
        "occurred_at": (
            datetime.now(timezone.utc) - timedelta(hours=1)
        ).isoformat(),
    }
    body.update(overrides)
    return body


def test_delegation_token_is_opaque_hashed_and_never_replayed(api: Api, app):
    issued = _issue_token(
        api,
        app_id="app_1",
        grant_id="ag_1",
        key="issue-delegation-once",
    )
    assert issued.status_code == 201, issued.text
    assert issued.headers["Cache-Control"] == "no-store"
    assert issued.headers["Pragma"] == "no-cache"
    body = issued.json()
    token = body["token"]
    assert token.startswith("ehd_")
    assert len(token) >= 47
    assert body["token_type"] == "delegated_user"
    assert body["header"] == "X-Delegation-Token"
    assert body["credential_delivery"] == "returned_once_hash_only"
    assert body["person_id"] == "p_new"
    assert body["grant_id"] == "ag_1"
    assert body["expires_at"]

    session = app.state.session_factory()
    try:
        rows = session.query(ApplicationDelegation).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.token_hash == hash_token(token)
        assert row.token_hash != token
        assert token not in json.dumps(
            {
                "id": row.id,
                "org_id": row.org_id,
                "app_id": row.app_id,
                "person_id": row.person_id,
                "grant_id": row.grant_id,
                "token_hash": row.token_hash,
            }
        )
        audit_row = (
            session.query(Audit)
            .filter_by(
                action="application.delegation.issue",
                object_type="application_delegation",
                object_id=row.id,
            )
            .one()
        )
        assert token not in json.dumps(audit_row.after or {}, ensure_ascii=False)
        record = session.get(
            IdempotencyRecord, ("issue-delegation-once", "p_new")
        )
        assert record is not None
        assert "token" not in (record.response_body or {})
        assert token not in json.dumps(record.response_body or {})
        assert record.response_body["_secret_delivered_once"] is True
    finally:
        session.close()

    replay = api.client.post(
        "/api/v1/applications/app_1/delegation-tokens",
        headers={
            "Idempotency-Key": "issue-delegation-once",
        },
        json={"grant_id": "ag_1"},
    )
    assert replay.status_code == 401
    # Sessions are intentionally not used by application clients. Log in again
    # to prove the authenticated retry cannot recover the one-time secret.
    api.login("p_new")
    replay = api.client.post(
        "/api/v1/applications/app_1/delegation-tokens",
        headers={"Idempotency-Key": "issue-delegation-once"},
        json={"grant_id": "ag_1"},
    )
    api.logout()
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "IDEMPOTENCY_SECRET_NOT_REPLAYED"
    assert token not in replay.text

    second = _issue_token(
        api,
        app_id="app_1",
        grant_id="ag_1",
        key="issue-delegation-second",
    )
    assert second.status_code == 201, second.text
    assert second.json()["token"] != token

    session = app.state.session_factory()
    try:
        assert session.query(ApplicationDelegation).count() == 2
    finally:
        session.close()

    api.logout()
    listed = api.client.get(
        "/api/v1/tools",
        params={"limit": 100},
        headers=_app_headers(SEED_APP_KEY, token),
    )
    assert listed.status_code == 200, listed.text
    session = app.state.session_factory()
    try:
        log = (
            session.query(AppRequestLog)
            .filter_by(app_id="app_1", path="/api/v1/tools")
            .order_by(AppRequestLog.created_at.desc())
            .first()
        )
        assert log is not None
        assert log.person_id == "p_new"
    finally:
        session.close()


def test_rotated_api_key_is_redacted_from_idempotency_records(api: Api, app):
    api.login("p_he")
    current = api.get("/applications/app_1").json()
    first = api.post(
        "/applications/app_1/rotate-key",
        headers={"If-Match": current["etag"]},
        key="rotate-key-once",
    )
    assert first.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "no-store"
    api_key = first.json()["api_key"]
    assert api_key.startswith("eh_")

    replay = api.post(
        "/applications/app_1/rotate-key",
        headers={"If-Match": current["etag"]},
        key="rotate-key-once",
    )
    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "IDEMPOTENCY_SECRET_NOT_REPLAYED"
    assert api_key not in replay.text

    session = app.state.session_factory()
    try:
        record = session.get(IdempotencyRecord, ("rotate-key-once", "p_he"))
        assert record is not None
        assert "api_key" not in (record.response_body or {})
        assert api_key not in json.dumps(record.response_body or {})
        assert record.response_body["_secret_delivered_once"] is True
        app_row = session.get(Application, "app_1")
        assert app_row.revision == current["revision"] + 1
    finally:
        session.close()


def test_app_idempotency_is_isolated_per_delegated_user(api: Api):
    first = _issue_token(api, app_id="app_1", grant_id="ag_1")
    second = _issue_token(
        api, app_id="app_1", grant_id="ag_1", person_id="p_liang"
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    def create(person_token: str, key: str):
        return api.client.post(
            "/api/v1/applications/app_1/tools/t_sheet/downloads",
            headers={
                **_app_headers(SEED_APP_KEY, person_token),
                "Idempotency-Key": key,
            },
            json={"version_id": "v_12"},
        )

    created = create(first.json()["token"], "shared-app-key")
    assert created.status_code == 201, created.text
    assert created.json()["person_id"] == "p_new"
    replay = create(first.json()["token"], "shared-app-key")
    assert replay.status_code == 201, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json()["download_id"] == created.json()["download_id"]

    other_user = create(second.json()["token"], "shared-app-key")
    assert other_user.status_code == 201, other_user.text
    assert other_user.json()["person_id"] == "p_liang"
    assert other_user.json()["download_id"] != created.json()["download_id"]


def test_real_delegation_token_rechecks_download_mcp_and_usage(api: Api, app):
    first = _issue_token(api, app_id="app_1", grant_id="ag_1")
    assert first.status_code == 201, first.text
    token = first.json()["token"]
    delegation_id = first.json()["delegation_id"]

    listed = api.client.get(
        "/api/v1/tools",
        params={"limit": 100},
        headers=_app_headers(SEED_APP_KEY, token),
    )
    assert listed.status_code == 200, listed.text
    rest_ids = {row["id"] for row in listed.json()["items"]}
    mcp = _mcp_call(
        api,
        SEED_APP_KEY,
        "search_tools",
        {"limit": 100},
        token=token,
    )
    assert mcp.status_code == 200
    assert mcp.headers.get("X-MCP-Business-Error") is None
    mcp_ids = {
        row["id"]
        for row in mcp.json()["result"]["structuredContent"]["items"]
    }
    assert mcp_ids == rest_ids

    download = api.client.post(
        "/api/v1/applications/app_1/tools/t_sheet/downloads",
        headers={
            **_app_headers(SEED_APP_KEY, token),
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_12"},
    )
    assert download.status_code == 201, download.text
    assert download.json()["person_id"] == "p_new"
    download_id = download.json()["download_id"]
    content_path = download.json()["content_path"]
    session = app.state.session_factory()
    try:
        download_row = session.get(Download, download_id)
        assert download_row.delegation_id == delegation_id
        assert download_row.person_id == "p_new"
    finally:
        session.close()

    missing = api.client.get(content_path, headers=_app_headers(SEED_APP_KEY))
    assert missing.status_code == 403
    assert missing.json()["code"] == "DELEGATION_TOKEN_REQUIRED"
    invalid = api.client.get(
        content_path, headers=_app_headers(SEED_APP_KEY, "ehd_invalid")
    )
    assert invalid.status_code == 403
    assert invalid.json()["code"] == "DELEGATION_INVALID"

    other = _issue_token(
        api,
        app_id="app_1",
        grant_id="ag_1",
        person_id="p_liang",
    )
    assert other.status_code == 201, other.text
    mismatched = api.client.get(
        content_path,
        headers=_app_headers(SEED_APP_KEY, other.json()["token"]),
    )
    assert mismatched.status_code == 403
    assert mismatched.json()["code"] == "DELEGATE_MISMATCH"

    same_person_second = _issue_token(
        api, app_id="app_1", grant_id="ag_1"
    )
    assert same_person_second.status_code == 201, same_person_second.text
    unbound = api.client.get(
        content_path,
        headers=_app_headers(SEED_APP_KEY, same_person_second.json()["token"]),
    )
    assert unbound.status_code == 403
    assert unbound.json()["code"] == "DELEGATION_INVALID"

    delivered = api.client.get(
        content_path, headers=_app_headers(SEED_APP_KEY, token)
    )
    assert delivered.status_code == 200, delivered.text
    assert len(delivered.content) == download.json()["size_bytes"]

    body = _usage_body(event_id="evt_delegation_real", execution_id="run_delegation_real")
    event = api.client.post(
        "/api/v1/usage-events",
        headers=_app_headers(SEED_APP_KEY, token),
        json=body,
    )
    assert event.status_code == 201, event.text
    session = app.state.session_factory()
    try:
        fact = session.get(UsageFact, event.json()["fact_id"])
        assert fact is not None
        assert fact.person_id == "p_new"
        assert fact.consumer_dept_id == "dep_dev"
        assert fact.payload["delegation"]["mode"] == "USER"
        assert fact.payload["delegation"]["grant_id"] == "ag_1"
        assert fact.payload["delegation"]["delegation_id"] == delegation_id
        assert fact.payload["delegation"]["legacy"] is False
    finally:
        session.close()

    spoof = api.client.post(
        "/api/v1/usage-events",
        headers=_app_headers(SEED_APP_KEY, token),
        json=_usage_body(
            event_id="evt_delegation_spoof",
            execution_id="run_delegation_spoof",
            person_id="p_liang",
        ),
    )
    assert spoof.status_code == 422, spoof.text
    automation = api.client.post(
        "/api/v1/usage-events",
        headers=_app_headers(SEED_APP_KEY, token),
        json=_usage_body(
            event_id="evt_delegation_automation",
            execution_id="run_delegation_automation",
            type="AUTOMATION_RUN",
        ),
    )
    assert automation.status_code == 422, automation.text

    session = app.state.session_factory()
    try:
        logs = (
            session.query(AppRequestLog)
            .filter_by(app_id="app_1", channel="MCP")
            .all()
        )
        assert any(row.person_id == "p_new" for row in logs)
    finally:
        session.close()


def test_delegation_token_cannot_borrow_another_wider_grant(api: Api):
    app_id, key, grants = _create_active_app(
        api,
        name="窄授权委托应用",
        grants=[
            {"key": "narrow", "scopes": ["usage.write"]},
            {
                "key": "wide",
                "scopes": [
                    "tools.read",
                    "tools.download",
                    "tools.open_link",
                    "departments.read",
                    "rankings.read",
                    "statistics.read",
                    "usage.write",
                ],
            },
        ],
    )
    narrow = _issue_token(
        api, app_id=app_id, grant_id=grants["narrow"]["id"]
    )
    wide = _issue_token(api, app_id=app_id, grant_id=grants["wide"]["id"])
    assert narrow.status_code == 201, narrow.text
    assert wide.status_code == 201, wide.text
    narrow_token = narrow.json()["token"]
    wide_token = wide.json()["token"]

    denied_tools = api.client.get(
        "/api/v1/tools",
        params={"limit": 100},
        headers=_app_headers(key, narrow_token),
    )
    assert denied_tools.status_code == 403, denied_tools.text
    allowed_tools = api.client.get(
        "/api/v1/tools",
        params={"limit": 100},
        headers=_app_headers(key, wide_token),
    )
    assert allowed_tools.status_code == 200, allowed_tools.text
    assert allowed_tools.json()["items"]

    narrow_list = _mcp_list(api, key, token=narrow_token)
    assert narrow_list.status_code == 200
    narrow_names = {
        row["name"]
        for row in narrow_list.json()["result"].get("tools", [])
    }
    assert narrow_names <= {
        "search_tools",
        "get_tool_detail",
        "list_tool_versions",
        "get_download_link",
        "list_departments",
        "get_rankings",
        "get_statistics",
    }
    assert "search_tools" not in narrow_names
    wide_list = _mcp_list(api, key, token=wide_token)
    assert wide_list.status_code == 200
    wide_names = {
        row["name"]
        for row in wide_list.json()["result"].get("tools", [])
    }
    assert {
        "search_tools",
        "get_tool_detail",
        "list_tool_versions",
        "get_download_link",
        "list_departments",
        "get_rankings",
        "get_statistics",
    } <= wide_names

    for name, arguments in (
        ("search_tools", {"limit": 10}),
        ("get_download_link", {"tool_id": "t_sheet", "version_id": "v_12"}),
        ("get_rankings", {"entity": "tool", "metric": "contribution"}),
        ("get_statistics", {"metric": "effective_runs"}),
    ):
        blocked = _mcp_call(api, key, name, arguments, token=narrow_token)
        assert blocked.status_code == 200
        assert blocked.headers.get("X-MCP-Business-Error") == "1"
        assert blocked.json()["result"]["isError"] is True
        permitted = _mcp_call(api, key, name, arguments, token=wide_token)
        assert permitted.status_code == 200, permitted.text
        assert permitted.headers.get("X-MCP-Business-Error") is None, permitted.text
        assert "isError" not in permitted.json()["result"]

    narrow_download = api.client.post(
        "/api/v1/tools/t_sheet/downloads",
        headers={
            **_app_headers(key, narrow_token),
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_12"},
    )
    assert narrow_download.status_code == 403, narrow_download.text
    wide_download = api.client.post(
        "/api/v1/tools/t_sheet/downloads",
        headers={
            **_app_headers(key, wide_token),
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_12"},
    )
    assert wide_download.status_code == 201, wide_download.text

    # The narrow token is valid for its bound usage.write grant and nothing else.
    event = api.client.post(
        "/api/v1/usage-events",
        headers=_app_headers(key, narrow_token),
        json=_usage_body(
            event_id="evt_narrow_usage",
            execution_id="run_narrow_usage",
        ),
    )
    assert event.status_code == 201, event.text
    session = api.client.app.state.session_factory()
    try:
        fact = session.get(UsageFact, event.json()["fact_id"])
        assert fact.payload["delegation"]["grant_id"] == grants["narrow"]["id"]
    finally:
        session.close()

    # A credential minted for another application is not transferable.
    other_app_id, other_key, other_grants = _create_active_app(
        api,
        name="令牌跨应用隔离",
        grants=[{"key": "narrow", "scopes": ["tools.read"]}],
    )
    foreign = _issue_token(
        api, app_id=other_app_id, grant_id=other_grants["narrow"]["id"]
    )
    assert foreign.status_code == 201, foreign.text
    wrong_app = api.client.get(
        "/api/v1/tools",
        headers=_app_headers(other_key, narrow_token),
    )
    assert wrong_app.status_code == 403
    assert wrong_app.json()["code"] == "DELEGATION_INVALID"


def test_delegation_token_rechecks_expiry_membership_grant_and_app_state(
    api: Api, app
):
    issued = _issue_token(api, app_id="app_1", grant_id="ag_1")
    assert issued.status_code == 201, issued.text
    token = issued.json()["token"]
    headers = _app_headers(SEED_APP_KEY, token)

    download = api.client.post(
        "/api/v1/applications/app_1/tools/t_sheet/downloads",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_12"},
    )
    assert download.status_code == 201, download.text
    content_path = download.json()["content_path"]

    session = app.state.session_factory()
    try:
        delegation_row = session.query(ApplicationDelegation).one()
        delegation_row.expires_at = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    expired = api.client.get("/api/v1/tools", headers=headers)
    assert expired.status_code == 403
    assert expired.json()["code"] == "DELEGATION_EXPIRED"
    expired_content = api.client.get(content_path, headers=headers)
    assert expired_content.status_code == 403
    assert expired_content.json()["code"] == "DELEGATION_EXPIRED"

    session = app.state.session_factory()
    try:
        delegation_row = session.query(ApplicationDelegation).one()
        delegation_row.expires_at = now_utc() + timedelta(hours=1)
        membership = (
            session.query(Membership)
            .filter(Membership.person_id == "p_new", Membership.is_primary.is_(True))
            .one()
        )
        membership.valid_to = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    inactive = api.client.get("/api/v1/tools", headers=headers)
    assert inactive.status_code == 403
    assert inactive.json()["code"] == "DELEGATE_INACTIVE"
    inactive_content = api.client.get(content_path, headers=headers)
    assert inactive_content.status_code == 403
    assert inactive_content.json()["code"] == "DELEGATE_INACTIVE"

    session = app.state.session_factory()
    try:
        membership = (
            session.query(Membership)
            .filter(Membership.person_id == "p_new", Membership.is_primary.is_(True))
            .one()
        )
        membership.valid_to = None
        person = session.get(Person, "p_new")
        person.status = "DISABLED"
        session.commit()
    finally:
        session.close()
    disabled = api.client.get("/api/v1/tools", headers=headers)
    assert disabled.status_code == 403
    assert disabled.json()["code"] == "DELEGATE_INACTIVE"
    session = app.state.session_factory()
    try:
        person = session.get(Person, "p_new")
        person.status = "ACTIVE"
        session.commit()
    finally:
        session.close()
    assert api.client.get("/api/v1/tools", headers=headers).status_code == 200

    api.login("p_he")
    current = api.get("/applications/app_1").json()
    paused = api.post(
        "/applications/app_1/pause",
        headers={"If-Match": current["etag"]},
    )
    assert paused.status_code == 200, paused.text
    api.logout()
    paused_response = api.client.get("/api/v1/tools", headers=headers)
    assert paused_response.status_code == 403
    assert paused_response.json()["code"] == "APP_DISABLED"
    api.login("p_he")
    resumed = api.post(
        "/applications/app_1/resume",
        headers={"If-Match": paused.json()["etag"]},
    )
    assert resumed.status_code == 200, resumed.text
    grants = api.get("/applications/app_1/grants").json()["items"]
    grant = next(row for row in grants if row["id"] == "ag_1")
    revoked = api.post(
        "/grants/ag_1/revoke",
        headers={"If-Match": grant["etag"]},
    )
    assert revoked.status_code == 200, revoked.text
    api.logout()
    revoked_response = api.client.get("/api/v1/tools", headers=headers)
    assert revoked_response.status_code == 403
    assert revoked_response.json()["code"] == "DELEGATION_GRANT_INVALID"
    revoked_content = api.client.get(content_path, headers=headers)
    assert revoked_content.status_code == 403
    assert revoked_content.json()["code"] == "DELEGATION_GRANT_INVALID"


def test_non_dev_delegation_rejects_raw_impersonation_header(tmp_path):
    settings = Settings(
        db_url=f"sqlite:///{(tmp_path / 'non-dev.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        seed_on_start=True,
        dev_mode=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        logged_in = client.post(
            "/api/v1/auth/login",
            json={
                "username": "xintongshi",
                "password": "EasyHub@123",
            },
        )
        assert logged_in.status_code == 200, logged_in.text
        issued = client.post(
            "/api/v1/applications/app_1/delegation-tokens",
            headers={"Idempotency-Key": "non-dev-token"},
            json={"grant_id": "ag_1"},
        )
        assert issued.status_code == 201, issued.text
        token = issued.json()["token"]

        raw_header = client.get(
            "/api/v1/applications/app_1/tools",
            headers={
                "X-App-Key": SEED_APP_KEY,
                "X-Delegated-Person": "p_new",
            },
        )
        assert raw_header.status_code == 403
        assert raw_header.json()["code"] == "DELEGATION_TOKEN_REQUIRED"

        via_token = client.get(
            "/api/v1/applications/app_1/tools",
            headers={
                "X-App-Key": SEED_APP_KEY,
                "X-Delegation-Token": token,
            },
        )
        assert via_token.status_code == 200, via_token.text

        conflict = client.get(
            "/api/v1/applications/app_1/tools",
            headers={
                "X-App-Key": SEED_APP_KEY,
                "X-Delegation-Token": token,
                "X-Delegated-Person": "p_liang",
            },
        )
        assert conflict.status_code == 403
        assert conflict.json()["code"] == "DELEGATE_MISMATCH"

        mcp_raw = client.post(
            "/mcp",
            headers={
                "X-App-Key": SEED_APP_KEY,
                "X-Delegated-Person": "p_new",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "search_tools", "arguments": {}},
            },
        )
        assert mcp_raw.status_code == 200
        assert mcp_raw.headers.get("X-MCP-Business-Error") == "1"
        assert (
            mcp_raw.json()["result"]["structuredContent"]["code"]
            == "DELEGATION_TOKEN_REQUIRED"
        )

        session = app.state.session_factory()
        try:
            raw_logs = (
                session.query(AppRequestLog)
                .filter(
                    AppRequestLog.app_id == "app_1",
                    AppRequestLog.path == "/api/v1/applications/app_1/tools",
                )
                .all()
            )
            assert any(
                row.status_code == 403 and row.person_id is None
                for row in raw_logs
            )
            assert any(
                row.status_code == 200 and row.person_id == "p_new"
                for row in raw_logs
            )
            token_logs = (
                session.query(AppRequestLog)
                .filter(
                    AppRequestLog.app_id == "app_1",
                    AppRequestLog.channel == "MCP",
                )
                .all()
            )
            assert all(row.person_id is None for row in token_logs)
        finally:
            session.close()
