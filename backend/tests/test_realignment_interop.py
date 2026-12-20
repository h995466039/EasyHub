"""RA-07 interoperability coverage for app actions, MCP and download recheck."""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from app.models import AppRequestLog, Artifact, Download, Tool, ToolVersion, UsageFact
from app.timeutil import now_utc
from tests.utils import etag


def _create_active_app(
    api,
    *,
    name: str,
    scopes: list[str],
    audience_mode: str = "OWNER_ONLY",
    audience_department_ids: list[str] | None = None,
    delegation_mode: str = "USER",
):
    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": name, "purpose": "RA-07 联调夹具"},
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    request = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": scopes,
            "audience": {
                "mode": audience_mode,
                "department_ids": audience_department_ids or [],
            },
            "delegation_mode": delegation_mode,
            "purpose": "联调授权",
        },
    )
    assert request.status_code == 201, request.text
    request_body = request.json()
    api.login("p_shen")
    approved = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": request_body["etag"],
        },
        json={"request_id": request_body["id"]},
    )
    assert approved.status_code == 201, approved.text
    api.login("p_he")
    app_row = api.get(f"/applications/{app_id}").json()
    rotated = api.post(
        f"/applications/{app_id}/rotate-key",
        headers={"If-Match": app_row["etag"]},
    )
    assert rotated.status_code == 200, rotated.text
    return app_id, rotated.json()["api_key"], approved.json()


def _mcp_call(api, key: str, name: str, arguments: dict | None = None, **extra):
    response = api.client.post(
        "/mcp",
        headers={"X-App-Key": key, **extra},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        },
    )
    return response


def _mcp_list(api, key: str, **extra):
    return api.client.post(
        "/mcp",
        headers={"X-App-Key": key, **extra},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )


def test_application_url_actions_and_link_open_never_distribute_binary(api, app):
    app_id, key, _grant = _create_active_app(
        api,
        name="外链联调应用",
        scopes=["tools.read", "tools.download", "tools.open_link"],
    )
    headers = {"X-App-Key": key}

    file_detail = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_sheet", headers=headers
    )
    assert file_detail.status_code == 200, file_detail.text
    assert file_detail.json()["actions"] == ["tools.download"]

    url_detail = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_figma", headers=headers
    )
    assert url_detail.status_code == 200, url_detail.text
    assert url_detail.json()["actions"] == ["tools.open_link"]

    versions = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_figma/versions", headers=headers
    )
    assert versions.status_code == 200, versions.text
    figma = next(row for row in versions.json()["items"] if row["id"] == "v_figma")
    assert figma["actions"] == ["tools.open_link"]
    assert figma["distributable"] is False

    root_detail = api.client.get("/api/v1/tools/t_figma", headers=headers)
    assert root_detail.status_code == 200, root_detail.text
    assert root_detail.json()["actions"] == ["tools.open_link"]
    root_versions = api.client.get(
        "/api/v1/tools/t_figma/versions", headers=headers
    )
    assert root_versions.status_code == 200, root_versions.text
    assert next(
        row for row in root_versions.json()["items"] if row["id"] == "v_figma"
    )["actions"] == ["tools.open_link"]

    session = app.state.session_factory()
    try:
        download_rows_before = session.query(Download).count()
    finally:
        session.close()
    link = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={
            "Authorization": f"Bearer {key}",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_figma"},
    )
    assert link.status_code == 200, link.text
    body = link.json()
    assert body["https_url"] == "https://example.org/figma-mcp"
    assert "content_path" not in body
    assert "download_id" not in body

    compat_link = api.client.post(
        f"/api/v1/applications/{app_id}/tools/t_figma/link-opens",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert compat_link.status_code == 200, compat_link.text

    wrong_app = api.client.post(
        "/api/v1/applications/app_1/tools/t_figma/link-opens",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert wrong_app.status_code == 404

    not_file = api.client.post(
        f"/api/v1/applications/{app_id}/tools/t_figma/downloads",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert not_file.status_code == 409
    assert not_file.json()["code"] == "NOT_A_FILE"

    session = app.state.session_factory()
    try:
        assert len(session.query(Download).all()) == download_rows_before
        opens = (
            session.query(UsageFact)
            .filter(
                UsageFact.app_id == app_id,
                UsageFact.type == "LINK_OPEN",
                UsageFact.tool_id == "t_figma",
            )
            .all()
        )
        assert len(opens) == 2
        assert all(row.channel == "APP" and row.person_id == "p_he" for row in opens)
    finally:
        session.close()


def test_open_link_rechecks_app_grant_delegation_and_lifecycle(api, app):
    app_id, key, grant = _create_active_app(
        api,
        name="外链生命周期应用",
        scopes=["tools.read", "tools.open_link"],
        audience_mode="OWNER_ONLY",
        delegation_mode="USER",
    )
    headers = {"X-App-Key": key}

    delegated_ok = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={
            **headers,
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_figma"},
    )
    assert delegated_ok.status_code == 200, delegated_ok.text
    delegated_wrong = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={
            **headers,
            "X-Delegated-Person": "p_zhou",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_figma"},
    )
    assert delegated_wrong.status_code == 403
    assert delegated_wrong.json()["code"] == "OUT_OF_AUDIENCE"

    api.login("p_he")
    current = api.get(f"/applications/{app_id}").json()
    paused = api.post(
        f"/applications/{app_id}/pause", headers={"If-Match": current["etag"]}
    )
    assert paused.status_code == 200, paused.text
    while_paused = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert while_paused.status_code == 403
    assert while_paused.json()["code"] == "APP_DISABLED"
    resumed = api.post(
        f"/applications/{app_id}/resume",
        headers={"If-Match": paused.json()["etag"]},
    )
    assert resumed.status_code == 200, resumed.text

    api.login("p_he")
    grants = api.get(f"/applications/{app_id}/grants").json()["items"]
    active_grant = next(row for row in grants if row["id"] == grant["id"])
    revoked = api.post(
        f"/grants/{grant['id']}/revoke",
        headers={"If-Match": active_grant["etag"]},
    )
    assert revoked.status_code == 200, revoked.text
    after_revoke = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert after_revoke.status_code == 403
    assert after_revoke.json()["code"] == "APP_LINK_FORBIDDEN"

    api.login("p_he")
    current = api.get(f"/applications/{app_id}").json()
    terminal = api.post(
        f"/applications/{app_id}/revoke", headers={"If-Match": current["etag"]}
    )
    assert terminal.status_code == 200, terminal.text
    after_revoke_app = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert after_revoke_app.status_code == 403
    assert after_revoke_app.json()["code"] == "APP_DISABLED"

    # A valid key whose application authorization has expired is rejected
    # before any tool or version lookup.
    app_2, key_2, _ = _create_active_app(
        api,
        name="外链到期应用",
        scopes=["tools.read", "tools.open_link"],
    )
    session = app.state.session_factory()
    try:
        from app.models import Application

        row = session.get(Application, app_2)
        row.valid_to = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    expired = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={"X-App-Key": key_2, "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert expired.status_code == 403
    assert expired.json()["code"] == "APP_EXPIRED"

    invalid = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={"X-App-Key": "not-a-key", "Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert invalid.status_code == 401
    assert invalid.json()["code"] == "APP_UNAUTHENTICATED"


def test_grant_return_revision_and_app_state_controls(api, app):
    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": "审批流应用", "purpose": "验证退回重申与暂停限制"},
    ).json()
    app_id = created["id"]
    request = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["tools.read"],
            "audience": {"mode": "OWNER_ONLY", "department_ids": []},
            "purpose": "首期",
        },
    )
    assert request.status_code == 201, request.text
    request_body = request.json()

    api.login("p_zhou")
    not_admin = api.post(
        f"/grant-requests/{request_body['id']}/return",
        headers={
            "X-Assignment-Id": "a_zhou_ops",
            "If-Match": request_body["etag"],
        },
        json={"reason": "越权退回"},
    )
    assert not_admin.status_code == 403

    api.login("p_shen")
    stale = api.post(
        f"/grant-requests/{request_body['id']}/return",
        headers={"X-Assignment-Id": "a_shen_admin", "If-Match": etag(99)},
        json={"reason": "修订过期"},
    )
    assert stale.status_code == 412
    returned = api.post(
        f"/grant-requests/{request_body['id']}/return",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": request_body["etag"],
        },
        json={"reason": "请补充用途说明"},
    )
    assert returned.status_code == 200, returned.text
    assert returned.json()["state"] == "RETURNED"
    repeat = api.post(
        f"/grant-requests/{request_body['id']}/return",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": returned.json()["etag"],
        },
        json={"reason": "重复退回"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == "GRANT_REQUEST_FINAL"

    api.login("p_he")
    revised = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["tools.read"],
            "audience": {"mode": "OWNER_ONLY", "department_ids": []},
            "purpose": "补充用途后重提",
            "supersedes_id": request_body["id"],
        },
    )
    assert revised.status_code == 201, revised.text
    revised_body = revised.json()
    api.login("p_shen")
    approved = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": revised_body["etag"],
        },
        json={"request_id": revised_body["id"]},
    )
    assert approved.status_code == 201, approved.text
    assert approved.json()["application_status"] == "ACTIVE"

    # Pending expansion does not change current capabilities.
    api.login("p_he")
    expansion = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["tools.open_link"],
            "audience": {"mode": "OWNER_ONLY", "department_ids": []},
            "purpose": "扩大范围",
        },
    ).json()
    before = api.get(f"/applications/{app_id}").json()
    app_row = api.get(f"/applications/{app_id}").json()
    rotated = api.post(
        f"/applications/{app_id}/rotate-key",
        headers={"If-Match": app_row["etag"]},
    ).json()
    key = rotated["api_key"]
    no_open_yet = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_figma",
        headers={"X-App-Key": key},
    )
    assert no_open_yet.status_code == 200
    assert "tools.open_link" not in no_open_yet.json()["actions"]

    paused = api.post(
        f"/applications/{app_id}/pause",
        headers={
            "X-Assignment-Id": "a_he_app",
            "If-Match": api.get(f"/applications/{app_id}").json()["etag"],
        },
    )
    assert paused.status_code == 200, paused.text
    api.login("p_shen")
    blocked = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": expansion["etag"],
        },
        json={"request_id": expansion["id"]},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "APPLICATION_PAUSED"

    api.login("p_he")
    resumed = api.post(
        f"/applications/{app_id}/resume",
        headers={"If-Match": paused.json()["etag"]},
    )
    assert resumed.status_code == 200, resumed.text
    api.login("p_shen")
    expanded = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": expansion["etag"],
        },
        json={"request_id": expansion["id"]},
    )
    assert expanded.status_code == 201, expanded.text
    assert expanded.json()["application_revision"] > before["revision"]
    assert "tools.open_link" in expanded.json()["application_scopes"]

    audits = api.get(
        "/audits",
        params={"object_type": "application_grant_request"},
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert audits.status_code == 200, audits.text
    actions = {row["action"] for row in audits.json()["items"]}
    assert {
        "application.grant_request.return",
        "application.grant_request.approve",
    } <= actions

    # Revocation is terminal and prevents approving older pending requests.
    api.login("p_he")
    pending_before_revoke = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["departments.read"],
            "audience": {"mode": "OWNER_ONLY", "department_ids": []},
            "purpose": "撤回前申请",
        },
    ).json()
    revoked = api.post(
        f"/applications/{app_id}/revoke",
        headers={"If-Match": api.get(f"/applications/{app_id}").json()["etag"]},
    )
    assert revoked.status_code == 200, revoked.text
    api.login("p_shen")
    denied = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": pending_before_revoke["etag"],
        },
        json={"request_id": pending_before_revoke["id"]},
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "APP_DISABLED"


def test_download_content_rechecks_application_credentials_and_grants(api, app):
    app_id, key, grant = _create_active_app(
        api,
        name="下载重验应用",
        scopes=["tools.read", "tools.download"],
        audience_mode="OWNER_ONLY",
        delegation_mode="USER",
    )
    headers = {"X-App-Key": key}
    created = api.client.post(
        f"/api/v1/applications/{app_id}/tools/t_sheet/downloads",
        headers={**headers, "Idempotency-Key": api.key()},
        json={"version_id": "v_12"},
    )
    assert created.status_code == 201, created.text
    content_path = created.json()["content_path"]

    bad_key = api.client.get(content_path, headers={"X-App-Key": "invalid"})
    assert bad_key.status_code == 401
    assert bad_key.json()["code"] == "APP_UNAUTHENTICATED"
    bearer = api.client.get(
        content_path, headers={"Authorization": f"Bearer {key}"}
    )
    assert bearer.status_code == 200
    assert len(bearer.content) == created.json()["size_bytes"]
    assert created.json()["sha256"] == sha256(bearer.content).hexdigest()
    assert bearer.headers["X-Content-Sha256"] == created.json()["sha256"]
    assert bearer.headers["X-Content-Size"] == str(created.json()["size_bytes"])
    assert bearer.headers["X-Download-Id"] == created.json()["download_id"]

    session = app.state.session_factory()
    try:
        version = session.get(ToolVersion, "v_12")
        artifact = session.get(Artifact, version.artifact_id)
        artifact_path = (
            Path(app.state.settings.storage_dir).resolve() / artifact.object_ref
        )
        original_bytes = artifact_path.read_bytes()
    finally:
        session.close()
    try:
        artifact_path.write_bytes(original_bytes + b"tampered")
        tampered = api.client.get(content_path, headers=headers)
        assert tampered.status_code == 500
        assert tampered.json()["code"] == "ARTIFACT_INTEGRITY_ERROR"
    finally:
        artifact_path.write_bytes(original_bytes)

    delegated_download = api.client.post(
        "/api/v1/tools/t_sheet/downloads",
        headers={
            **headers,
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_12"},
    )
    assert delegated_download.status_code == 201, delegated_download.text
    delegated_path = delegated_download.json()["content_path"]
    mismatched = api.client.get(
        delegated_path,
        headers={**headers, "X-Delegated-Person": "p_he"},
    )
    assert mismatched.status_code == 403
    assert mismatched.json()["code"] == "DELEGATE_MISMATCH"

    api.login("p_he")
    current = api.get(f"/applications/{app_id}").json()
    paused = api.post(
        f"/applications/{app_id}/pause", headers={"If-Match": current["etag"]}
    )
    assert paused.status_code == 200, paused.text
    paused_content = api.client.get(content_path, headers=headers)
    assert paused_content.status_code == 403
    assert paused_content.json()["code"] == "APP_DISABLED"
    api.post(
        f"/applications/{app_id}/resume",
        headers={"If-Match": paused.json()["etag"]},
    )

    # Revoking the grant immediately blocks both owner and delegated refs.
    api.login("p_he")
    grants = api.get(f"/applications/{app_id}/grants").json()["items"]
    active = next(row for row in grants if row["id"] == grant["id"])
    api.post(
        f"/grants/{grant['id']}/revoke",
        headers={"If-Match": active["etag"]},
    )
    for headers_for_ref in (headers, {**headers, "X-Delegated-Person": "p_new"}):
        blocked = api.client.get(
            delegated_path if "X-Delegated-Person" in headers_for_ref else content_path,
            headers=headers_for_ref,
        )
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "APP_DOWNLOAD_FORBIDDEN"

    # Expired short-lived references stay distinct from revoked grants.
    app_2, key_2, _ = _create_active_app(
        api,
        name="下载过期应用",
        scopes=["tools.read", "tools.download"],
    )
    fresh = api.client.post(
        f"/api/v1/applications/{app_2}/tools/t_sheet/downloads",
        headers={"X-App-Key": key_2, "Idempotency-Key": api.key()},
        json={"version_id": "v_12"},
    )
    assert fresh.status_code == 201, fresh.text
    session = app.state.session_factory()
    try:
        row = session.get(Download, fresh.json()["download_id"])
        row.expires_at = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    expired = api.client.get(
        fresh.json()["content_path"], headers={"X-App-Key": key_2}
    )
    assert expired.status_code == 410
    assert expired.json()["code"] == "DOWNLOAD_EXPIRED"


def test_pending_app_expired_grant_and_delegate_rechecks(api, app):
    api.login("p_he")
    pending = api.post(
        "/applications",
        json={"name": "待批凭证应用", "purpose": "验证待批无调用能力"},
    )
    assert pending.status_code == 201, pending.text
    pending_id = pending.json()["id"]
    assert api.post(f"/applications/{pending_id}/rotate-key").status_code == 428
    session = app.state.session_factory()
    try:
        from app.models import Application, Membership
        from app.security import hash_token
        from app.timeutil import now_utc

        row = session.get(Application, pending_id)
        row.api_key_hash = hash_token("pending-key")
        session.commit()
        pending_response = api.client.get(
            "/api/v1/tools", headers={"X-App-Key": "pending-key"}
        )
        assert pending_response.status_code == 403
        assert pending_response.json()["code"] == "APPLICATION_NOT_APPROVED"
    finally:
        session.close()

    app_id, key, grant = _create_active_app(
        api,
        name="到期授权应用",
        scopes=["tools.read", "tools.download", "tools.open_link"],
        delegation_mode="USER",
    )
    headers = {"X-App-Key": key}
    root_download = api.client.post(
        "/api/v1/tools/t_sheet/downloads",
        headers={
            "Authorization": f"Bearer {key}",
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_12"},
    )
    assert root_download.status_code == 201, root_download.text
    root_content = api.client.get(
        root_download.json()["content_path"],
        headers={
            "Authorization": f"Bearer {key}",
            "X-Delegated-Person": "p_new",
        },
    )
    assert root_content.status_code == 200
    linked = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={
            **headers,
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_figma"},
    )
    assert linked.status_code == 200, linked.text

    session = app.state.session_factory()
    try:
        from app.models import ApplicationGrant

        grant_row = session.get(ApplicationGrant, grant["id"])
        grant_row.valid_to = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    expired_ref = api.client.get(
        root_download.json()["content_path"],
        headers={
            **headers,
            "X-Delegated-Person": "p_new",
        },
    )
    assert expired_ref.status_code == 403
    assert expired_ref.json()["code"] == "APP_DOWNLOAD_FORBIDDEN"
    expired_link = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={
            **headers,
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_figma"},
    )
    assert expired_link.status_code == 403
    assert expired_link.json()["code"] == "OUT_OF_AUDIENCE"

    # A delegated employee who loses their primary membership can no longer
    # redeem either an existing reference or a fresh link request.
    app_2, key_2, _ = _create_active_app(
        api,
        name="委托失效应用",
        scopes=["tools.read", "tools.download", "tools.open_link"],
        delegation_mode="USER",
    )
    headers_2 = {"X-App-Key": key_2}
    download_2 = api.client.post(
        "/api/v1/tools/t_sheet/downloads",
        headers={
            **headers_2,
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_12"},
    )
    assert download_2.status_code == 201, download_2.text
    session = app.state.session_factory()
    try:
        membership = (
            session.query(Membership)
            .filter(Membership.person_id == "p_new", Membership.is_primary.is_(True))
            .one()
        )
        membership.valid_to = now_utc() - timedelta(seconds=1)
        session.commit()
    finally:
        session.close()
    dead_ref = api.client.get(
        download_2.json()["content_path"],
        headers={**headers_2, "X-Delegated-Person": "p_new"},
    )
    assert dead_ref.status_code == 403
    assert dead_ref.json()["code"] == "DELEGATE_INACTIVE"
    dead_link = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={
            **headers_2,
            "X-Delegated-Person": "p_new",
            "Idempotency-Key": api.key(),
        },
        json={"version_id": "v_figma"},
    )
    assert dead_link.status_code == 403
    assert dead_link.json()["code"] == "DELEGATE_INACTIVE"


def test_web_link_open_records_access_without_download_reference(api, app):
    api.login("p_zhou")
    opened = api.post(
        "/tools/t_figma/link-opens", json={"version_id": "v_figma"}
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["https_url"] == "https://example.org/figma-mcp"
    assert "download_id" not in opened.json()
    not_link = api.post(
        "/tools/t_sheet/link-opens", json={"version_id": "v_12"}
    )
    assert not_link.status_code == 409
    assert not_link.json()["code"] == "NOT_A_LINK"
    api.logout()
    anonymous = api.client.post(
        "/api/v1/tools/t_figma/link-opens",
        headers={"Idempotency-Key": api.key()},
        json={"version_id": "v_figma"},
    )
    assert anonymous.status_code == 401


def test_mcp_app_parity_pagination_and_delegation_intersection(api):
    api.logout()
    app_id, key, _ = _create_active_app(
        api,
        name="MCP 对照应用",
        scopes=[
            "tools.read",
            "tools.download",
            "tools.open_link",
            "departments.read",
            "rankings.read",
            "statistics.read",
        ],
        audience_mode="OWNER_TREE",
        delegation_mode="USER",
    )
    api.logout()
    app_headers = {"X-App-Key": key}

    initialized = api.client.post(
        "/mcp",
        headers=app_headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        },
    ).json()
    assert initialized["result"]["protocolVersion"] == "2024-11-05"
    fallback = api.client.post(
        "/mcp",
        headers=app_headers,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "1900-01-01"},
        },
    ).json()
    assert fallback["result"]["protocolVersion"] == "2025-03-26"
    listed = _mcp_list(api, key).json()["result"]["tools"]
    assert {row["name"] for row in listed} == {
        "search_tools",
        "get_tool_detail",
        "list_tool_versions",
        "get_download_link",
        "list_departments",
        "get_rankings",
        "get_statistics",
    }

    mcp_detail = _mcp_call(
        api, key, "get_tool_detail", {"tool_id": "t_figma"}
    ).json()["result"]["structuredContent"]
    rest_detail = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_figma", headers=app_headers
    ).json()
    assert mcp_detail["actions"] == rest_detail["actions"] == ["tools.open_link"]
    mcp_versions = _mcp_call(
        api, key, "list_tool_versions", {"tool_id": "t_figma"}
    ).json()["result"]["structuredContent"]
    rest_versions = api.client.get(
        f"/api/v1/applications/{app_id}/tools/t_figma/versions",
        headers=app_headers,
    ).json()
    assert [row["id"] for row in mcp_versions["items"]] == [
        row["id"] for row in rest_versions["items"]
    ]
    assert [row["actions"] for row in mcp_versions["items"]] == [
        row["actions"] for row in rest_versions["items"]
    ]

    mcp_download = _mcp_call(
        api,
        key,
        "get_download_link",
        {"tool_id": "t_sheet", "version_id": "v_12"},
    ).json()["result"]["structuredContent"]
    downloaded = api.client.get(
        mcp_download["content_path"], headers=app_headers
    )
    assert downloaded.status_code == 200
    assert len(downloaded.content) == mcp_download["size_bytes"]
    assert sha256(downloaded.content).hexdigest() == mcp_download["sha256"]
    assert downloaded.headers["X-Content-Sha256"] == mcp_download["sha256"]

    departments = _mcp_call(api, key, "list_departments", {})
    assert "isError" not in departments.json()["result"]
    department_ids = {
        row["id"]
        for row in departments.json()["result"]["structuredContent"]["items"]
    }
    assert "dep_dev" in department_ids
    assert department_ids <= {"dep_dev", "dep_ops", "dep_fin", "dep_root"}

    rankings = _mcp_call(
        api,
        key,
        "get_rankings",
        {
            "entity": "tool",
            "metric": "contribution",
            "period_mode": "natural_month",
        },
    )
    assert "isError" not in rankings.json()["result"]
    assert rankings.json()["result"]["structuredContent"]["population"] == "visible_listed"

    statistics = _mcp_call(
        api,
        key,
        "get_statistics",
        {
            "metric": "effective_runs",
            "direction": "consumer",
            "period_mode": "natural_month",
        },
    )
    assert "isError" not in statistics.json()["result"]
    statistics_body = statistics.json()["result"]["structuredContent"]
    assert statistics_body["population"] == "managed_history"
    assert statistics_body["period_mode"] == "natural_month"

    def rest_ids(path: str, params: dict):
        response = api.client.get(
            f"/api/v1{path}", headers=app_headers, params=params
        )
        assert response.status_code == 200, response.text
        return response.json()

    for q, expected_count in (("", 6), ("表格", 1), ("林岚", 3)):
        root = rest_ids("/tools", {"q": q, "limit": 100})
        bearer = api.client.get(
            "/api/v1/tools",
            headers={"Authorization": f"Bearer {key}"},
            params={"q": q, "limit": 100},
        )
        assert bearer.status_code == 200, bearer.text
        compat = rest_ids(f"/applications/{app_id}/tools", {"q": q, "limit": 100})
        mcp_response = _mcp_call(api, key, "search_tools", {"q": q, "limit": 100})
        mcp = mcp_response.json()["result"]["structuredContent"]
        assert root["total"] == compat["total"] == mcp["total"] == expected_count
        root_ids = [row["id"] for row in root["items"]]
        assert [row["id"] for row in compat["items"]] == root_ids
        assert [row["id"] for row in bearer.json()["items"]] == root_ids
        assert [row["id"] for row in mcp["items"]] == root_ids
    assert {row["id"] for row in rest_ids("/tools", {"q": "林岚", "limit": 100})["items"]} == {
        "t_sheet",
        "t_report",
        "t_code",
    }

    first = rest_ids("/tools", {"limit": 2})
    cursor = first["next_cursor"]
    assert cursor
    collected = [row["id"] for row in first["items"]]
    page_sizes = [len(first["items"])]
    while cursor:
        page = rest_ids("/tools", {"limit": 2, "cursor": cursor})
        page_sizes.append(len(page["items"]))
        collected.extend(row["id"] for row in page["items"])
        cursor = page["next_cursor"]
    assert page_sizes == [2, 2, 2]
    assert len(collected) == len(set(collected)) == 6

    # Delegated users intersect grant audience, resource audience and user department.
    selected_app, selected_key, _ = _create_active_app(
        api,
        name="MCP 委托交集应用",
        scopes=["tools.read"],
        audience_mode="SELECTED",
        audience_department_ids=["dep_ops"],
        delegation_mode="USER",
    )
    api.logout()
    for person_id in ("p_new", "p_zhou"):
        headers = {
            "X-App-Key": selected_key,
            "X-Delegated-Person": person_id,
        }
        rest = api.client.get(
            "/api/v1/tools", headers=headers, params={"limit": 100}
        )
        assert rest.status_code == 200, rest.text
        mcp = _mcp_call(
            api,
            selected_key,
            "search_tools",
            {"limit": 100},
            **{"X-Delegated-Person": person_id},
        ).json()["result"]["structuredContent"]
        rest_ids_set = {row["id"] for row in rest.json()["items"]}
        assert {row["id"] for row in mcp["items"]} == rest_ids_set
        if person_id == "p_new":
            assert {"t_report", "t_json", "t_code"} <= rest_ids_set
            assert "t_excel" not in rest_ids_set
        else:
            assert {"t_sheet", "t_excel", "t_pdf"} <= rest_ids_set
            assert "t_report" not in rest_ids_set

    outside = _mcp_call(
        api,
        selected_key,
        "search_tools",
        {},
        **{"X-Delegated-Person": "p_wang"},
    )
    assert outside.status_code == 200
    assert outside.headers.get("X-MCP-Business-Error") == "1"
    result = outside.json()["result"]
    assert result["isError"] is True
    assert result["structuredContent"]["code"] == "OUT_OF_AUDIENCE"


def test_mcp_rejects_invalid_arguments_and_rechecks_app_status(api, app):
    app_id, key, _ = _create_active_app(
        api,
        name="MCP 校验应用",
        scopes=["tools.read", "rankings.read"],
    )
    api.logout()
    cases = [
        ("search_tools", {"unknown": 1}, "INVALID_ARGUMENTS"),
        ("search_tools", {"limit": "two"}, "INVALID_ARGUMENTS"),
        ("get_tool_detail", {}, "INVALID_ARGUMENTS"),
        ("get_rankings", {"entity": "tool", "metric": "contribution", "period_mode": "bogus"}, "INVALID_ARGUMENTS"),
    ]
    for name, arguments, code in cases:
        response = _mcp_call(api, key, name, arguments)
        assert response.status_code == 200
        assert response.headers.get("X-MCP-Business-Error") == "1"
        result = response.json()["result"]
        assert result["isError"] is True
        assert result["structuredContent"]["code"] == code

    natural = _mcp_call(
        api,
        key,
        "get_rankings",
        {"entity": "tool", "metric": "contribution", "period_mode": "natural_month"},
    )
    assert natural.status_code == 200
    assert "isError" not in natural.json()["result"]

    session = app.state.session_factory()
    try:
        logs = session.query(AppRequestLog).filter_by(
            app_id=app_id, channel="MCP"
        ).all()
        assert len(logs) >= len(cases)
        assert any(row.success is False for row in logs)
    finally:
        session.close()

    api.login("p_he")
    current = api.get(f"/applications/{app_id}").json()
    paused = api.post(
        f"/applications/{app_id}/pause", headers={"If-Match": current["etag"]}
    )
    assert paused.status_code == 200
    disabled = _mcp_call(api, key, "search_tools", {})
    assert disabled.status_code == 200
    assert disabled.json()["result"]["isError"] is True
    assert disabled.json()["result"]["structuredContent"]["code"] == "APP_DISABLED"

    invalid = _mcp_call(api, "wrong-key", "search_tools", {})
    assert invalid.json()["result"]["structuredContent"]["code"] == "APP_UNAUTHENTICATED"


def test_mcp_app_calls_enforce_capabilities_and_delegated_grant_audience(api):
    app_id, key, _ = _create_active_app(
        api,
        name="MCP 能力边界应用",
        scopes=["tools.read"],
        audience_mode="OWNER_TREE",
        delegation_mode="USER",
    )
    api.logout()
    listed = _mcp_list(api, key).json()["result"]["tools"]
    assert {row["name"] for row in listed} == {
        "search_tools",
        "get_tool_detail",
        "list_tool_versions",
    }
    for name, arguments in (
        ("get_download_link", {"tool_id": "t_sheet", "version_id": "v_12"}),
        ("list_departments", {}),
        ("get_rankings", {"entity": "tool", "metric": "contribution"}),
        ("get_statistics", {"metric": "effective_runs"}),
    ):
        denied = _mcp_call(api, key, name, arguments)
        assert denied.status_code == 200
        assert denied.headers.get("X-MCP-Business-Error") == "1"
        result = denied.json()["result"]
        assert result["isError"] is True
        assert result["structuredContent"]["code"] == "SCOPE_DENIED"
    allowed = _mcp_call(api, key, "search_tools", {"limit": 100})
    assert allowed.status_code == 200
    assert "isError" not in allowed.json()["result"]

    selected_id, selected_key, _ = _create_active_app(
        api,
        name="MCP 榜单委托交集应用",
        scopes=["rankings.read"],
        audience_mode="SELECTED",
        audience_department_ids=["dep_ops"],
        delegation_mode="USER",
    )
    api.logout()
    nondelegated = _mcp_call(
        api,
        selected_key,
        "get_rankings",
        {"entity": "tool", "metric": "contribution"},
    )
    assert nondelegated.status_code == 200
    assert "isError" not in nondelegated.json()["result"]

    outside = _mcp_call(
        api,
        selected_key,
        "get_rankings",
        {"entity": "tool", "metric": "contribution"},
        **{"X-Delegated-Person": "p_wang"},
    )
    assert outside.status_code == 200
    assert outside.headers.get("X-MCP-Business-Error") == "1"
    assert outside.json()["result"]["structuredContent"]["code"] == "OUT_OF_AUDIENCE"

    delegated = _mcp_call(
        api,
        selected_key,
        "get_rankings",
        {"entity": "tool", "metric": "contribution"},
        **{"X-Delegated-Person": "p_zhou"},
    )
    assert delegated.status_code == 200
    assert "isError" not in delegated.json()["result"]


def test_mcp_malformed_params_return_protocol_errors(api):
    _app_id, key, _ = _create_active_app(
        api,
        name="MCP 协议参数应用",
        scopes=["tools.read"],
    )
    api.logout()
    malformed_params = api.client.post(
        "/mcp",
        headers={"X-App-Key": key},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": ["not-an-object"],
        },
    )
    assert malformed_params.status_code == 200
    assert "result" not in malformed_params.json()
    assert malformed_params.json()["error"]["code"] == -32602
    assert malformed_params.json()["error"]["data"]["code"] == "INVALID_PARAMS"
    assert malformed_params.headers.get("X-MCP-Business-Error") is None

    bad_name = api.client.post(
        "/mcp",
        headers={"X-App-Key": key},
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": ["search_tools"], "arguments": {}},
        },
    )
    assert bad_name.status_code == 200
    assert bad_name.json()["error"]["code"] == -32602
    assert bad_name.json()["error"]["data"]["code"] == "INVALID_PARAMS"

    bad_arguments = api.client.post(
        "/mcp",
        headers={"X-App-Key": key},
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "search_tools", "arguments": []},
        },
    )
    assert bad_arguments.status_code == 200
    assert bad_arguments.headers.get("X-MCP-Business-Error") == "1"
    assert bad_arguments.json()["result"]["isError"] is True
    assert (
        bad_arguments.json()["result"]["structuredContent"]["code"]
        == "INVALID_ARGUMENTS"
    )


def test_app_tool_cursor_rebinds_to_grant_and_visible_revisions(api, app):
    app_id, key, _first_grant = _create_active_app(
        api,
        name="应用游标绑定修订",
        scopes=["tools.read"],
        audience_mode="OWNER_TREE",
    )
    api.logout()
    headers = {"X-App-Key": key}

    first_page = api.client.get(
        "/api/v1/tools", headers=headers, params={"limit": 2}
    )
    assert first_page.status_code == 200, first_page.text
    old_cursor = first_page.json()["next_cursor"]
    assert old_cursor

    api.login("p_he")
    expansion = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["tools.read"],
            "audience": {"mode": "ORG", "department_ids": []},
            "delegation_mode": "USER",
            "purpose": "扩大可见集",
        },
    )
    assert expansion.status_code == 201, expansion.text
    expansion_body = expansion.json()
    api.login("p_shen")
    approved = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": expansion_body["etag"],
        },
        json={"request_id": expansion_body["id"]},
    )
    assert approved.status_code == 201, approved.text
    api.logout()
    stale_grant = api.client.get(
        f"/api/v1/applications/{app_id}/tools",
        headers=headers,
        params={"limit": 2, "cursor": old_cursor},
    )
    assert stale_grant.status_code == 422
    assert stale_grant.json()["code"] == "INVALID_CURSOR"

    fresh_page = api.client.get(
        "/api/v1/tools", headers=headers, params={"limit": 2}
    )
    assert fresh_page.status_code == 200, fresh_page.text
    visible_cursor = fresh_page.json()["next_cursor"]
    assert visible_cursor
    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_sheet")
        tool.revision += 1
        session.commit()
    finally:
        session.close()
    stale_visible = _mcp_call(
        api,
        key,
        "search_tools",
        {"limit": 2, "cursor": visible_cursor},
    )
    assert stale_visible.status_code == 200
    assert stale_visible.headers.get("X-MCP-Business-Error") == "1"
    assert (
        stale_visible.json()["result"]["structuredContent"]["code"]
        == "INVALID_CURSOR"
    )

    latest_page = api.client.get(
        "/api/v1/tools", headers=headers, params={"limit": 2}
    )
    assert latest_page.status_code == 200, latest_page.text
    revoke_cursor = latest_page.json()["next_cursor"]
    assert revoke_cursor
    api.login("p_he")
    grants = api.get(f"/applications/{app_id}/grants").json()["items"]
    active = next(
        row for row in grants if row["id"] == approved.json()["id"]
    )
    revoked = api.post(
        f"/grants/{active['id']}/revoke",
        headers={"If-Match": active["etag"]},
    )
    assert revoked.status_code == 200, revoked.text
    api.logout()
    stale_revoke = api.client.get(
        "/api/v1/tools",
        headers=headers,
        params={"limit": 2, "cursor": revoke_cursor},
    )
    assert stale_revoke.status_code == 422
    assert stale_revoke.json()["code"] == "INVALID_CURSOR"
