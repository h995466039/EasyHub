"""RA-07 usage fact, conflict review and migration contracts."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.models import Audit, ScoreEntry, UsageConflict, UsageFact
from app.routers import usage as usage_router
from app.timeutil import as_utc
from tests.utils import Api, score_entries

APP_KEY = {"X-App-Key": "eh_demo_app_key_1"}


def _event(**overrides) -> dict:
    body = {
        "event_id": "evt_realign_1",
        "execution_id": "run_realign_1",
        "tool_id": "t_sheet",
        "version_id": "v_12",
        "type": "USE_SUCCEEDED",
        "occurred_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
    }
    body.update(overrides)
    return body


def _rows(app, model, **filters):
    session = app.state.session_factory()
    try:
        return [
            row
            for row in session.query(model).all()
            if all(getattr(row, key) == value for key, value in filters.items())
        ]
    finally:
        session.close()


def _post_event(api: Api, body: dict, person: str | None = "p_liang"):
    headers = dict(APP_KEY)
    if person is not None:
        headers["X-Delegated-Person"] = person
    return api.client.post("/api/v1/usage-events", headers=headers, json=body)


def _issue_usage_token(api: Api, *, app_id: str, grant_id: str) -> str:
    api.login("p_liang")
    issued = api.post(
        f"/applications/{app_id}/delegation-tokens",
        json={"grant_id": grant_id},
    )
    assert issued.status_code == 201, issued.text
    api.logout()
    return issued.json()["token"]


def _create_second_usage_app(api: Api) -> tuple[str, str, str]:
    api.login("p_he")
    created = api.post(
        "/applications",
        json={"name": "第二回传来源", "purpose": "验证跨应用执行去重"},
    )
    assert created.status_code == 201, created.text
    app_id = created.json()["id"]
    requested = api.post(
        f"/applications/{app_id}/grant-requests",
        json={
            "scopes": ["usage.write"],
            "audience": {"mode": "OWNER_TREE", "department_ids": []},
            "delegation_mode": "USER",
            "purpose": "两来源有效使用回传",
        },
    )
    assert requested.status_code == 201, requested.text
    api.login("p_shen")
    approved = api.post(
        f"/applications/{app_id}/grants",
        headers={
            "X-Assignment-Id": "a_shen_admin",
            "If-Match": requested.json()["etag"],
        },
        json={"request_id": requested.json()["id"]},
    )
    assert approved.status_code == 201, approved.text
    api.login("p_he")
    current = api.get(f"/applications/{app_id}")
    rotated = api.post(
        f"/applications/{app_id}/rotate-key",
        headers={"If-Match": current.json()["etag"]},
    )
    assert rotated.status_code == 200, rotated.text
    token = _issue_usage_token(
        api, app_id=app_id, grant_id=approved.json()["id"]
    )
    return app_id, rotated.json()["api_key"], token


def test_usage_conflicts_are_persisted_once_and_include_event_time(api, app):
    api.logout()
    body = _event()
    first = _post_event(api, body)
    assert first.status_code == 201, first.text
    duplicate = _post_event(api, body)
    assert duplicate.status_code == 200
    assert duplicate.json()["fact_id"] == first.json()["fact_id"]
    assert duplicate.json()["duplicate"] is True

    event_conflict_body = {**body, "version_id": "v_code"}
    event_conflict = _post_event(api, event_conflict_body)
    assert event_conflict.status_code == 409
    assert event_conflict.json()["code"] == "EVENT_CONFLICT"
    # Repeated conflicting delivery must not create another pending record.
    repeated_event_conflict = _post_event(
        api,
        {
            **event_conflict_body,
            "occurred_at": (
                datetime.now(timezone.utc) - timedelta(hours=2)
            ).isoformat(),
        },
    )
    assert repeated_event_conflict.status_code == 409
    assert repeated_event_conflict.json()["code"] == "EVENT_CONFLICT"
    event_rows = _rows(
        app, UsageConflict, conflict_kind="EVENT_CONFLICT", status="pending_review"
    )
    assert len(event_rows) == 1
    assert event_rows[0].existing_fact_id == first.json()["fact_id"]

    # Cross-source duplicate with another person is an execution conflict.
    execution_body = _event(event_id="evt_realign_2")
    execution_conflict = _post_event(api, execution_body, person="p_new")
    assert execution_conflict.status_code == 409
    assert execution_conflict.json()["code"] == "EXECUTION_CONFLICT"

    # Same person and version but a different occurred_at is also a conflict.
    timestamp_conflict = _post_event(
        api,
        _event(
            event_id="evt_realign_3",
            occurred_at=(
                datetime.now(timezone.utc) - timedelta(hours=3)
            ).isoformat(),
        ),
    )
    assert timestamp_conflict.status_code == 409
    assert timestamp_conflict.json()["code"] == "EXECUTION_CONFLICT"
    execution_rows = _rows(
        app,
        UsageConflict,
        conflict_kind="EXECUTION_CONFLICT",
        status="pending_review",
    )
    assert len(execution_rows) == 1
    assert execution_rows[0].execution_id == "run_realign_1"
    assert execution_rows[0].existing_fact_id == first.json()["fact_id"]
    assert len(_rows(app, UsageFact, execution_id="run_realign_1")) == 1


def test_two_application_sources_dedupe_same_execution_and_keep_conflict(api, app):
    first_token = _issue_usage_token(api, app_id="app_1", grant_id="ag_1")
    _second_app_id, second_key, second_token = _create_second_usage_app(api)
    occurred_at = datetime.now(timezone.utc) - timedelta(hours=2)
    body = _event(
        event_id="evt_src_a",
        execution_id="run_two_sources",
        occurred_at=occurred_at.isoformat(),
    )
    before_facts = len(_rows(app, UsageFact))
    before_scores = len(_rows(app, ScoreEntry, reason="FIRST_USE"))

    first = api.client.post(
        "/api/v1/usage-events",
        headers={**APP_KEY, "X-Delegation-Token": first_token},
        json=body,
    )
    assert first.status_code == 201, first.text
    assert first.json()["duplicate"] is False
    fact_id = first.json()["fact_id"]

    replay = api.client.post(
        "/api/v1/usage-events",
        headers={**APP_KEY, "X-Delegation-Token": first_token},
        json=body,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["duplicate"] is True
    assert replay.json()["fact_id"] == fact_id

    second_source = api.client.post(
        "/api/v1/usage-events",
        headers={"X-App-Key": second_key, "X-Delegation-Token": second_token},
        json={**body, "event_id": "evt_src_b"},
    )
    assert second_source.status_code == 200, second_source.text
    assert second_source.json()["duplicate"] is True
    assert second_source.json()["fact_id"] == fact_id

    conflict = api.client.post(
        "/api/v1/usage-events",
        headers={"X-App-Key": second_key, "X-Delegation-Token": second_token},
        json={
            **body,
            "event_id": "evt_src_conflict",
            "occurred_at": (occurred_at - timedelta(hours=1)).isoformat(),
        },
    )
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["code"] == "EXECUTION_CONFLICT"
    assert conflict.json()["details"]["fact_id"] == fact_id
    assert conflict.json()["details"]["conflict_id"]

    assert len(_rows(app, UsageFact)) == before_facts + 1
    assert len(_rows(app, UsageFact, execution_id="run_two_sources")) == 1
    assert len(_rows(app, ScoreEntry, reason="FIRST_USE")) == before_scores + 1


def test_usage_conflict_resolution_is_idempotent_and_preserves_facts(api, app):
    api.logout()
    body = _event(event_id="evt_resolve_1", execution_id="run_resolve_1")
    created = _post_event(api, body)
    assert created.status_code == 201, created.text
    conflict = _post_event(api, {**body, "version_id": "v_code"})
    assert conflict.status_code == 409
    conflict_id = conflict.json()["details"]["conflict_id"]

    facts_before = len(_rows(app, UsageFact))
    scores_before = len(_rows(app, ScoreEntry))
    api.login("p_xu")
    pending = api.get(
        "/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"}
    )
    assert pending.status_code == 200, pending.text
    assert {row["id"] for row in pending.json()["conflicts"]} >= {conflict_id}
    assert pending.json()["pending_conflict_total"] >= 1

    no_reason = api.post(
        f"/usage-exceptions/{conflict_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "reject"},
    )
    assert no_reason.status_code == 422
    rejected = api.post(
        f"/usage-exceptions/{conflict_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "reject", "reason": "原始执行以已入库事实为准"},
    )
    assert rejected.status_code == 200, rejected.text
    rejected_body = rejected.json()
    assert rejected_body["status"] == "rejected"
    assert rejected_body["scored"] is False
    assert rejected_body["resolved_by"] == "p_xu"
    assert rejected_body["resolution_reason"] == "原始执行以已入库事实为准"
    assert rejected_body["resolution"]["existing_fact_id"] == created.json()["fact_id"]
    assert len(_rows(app, UsageFact)) == facts_before
    assert len(_rows(app, ScoreEntry)) == scores_before

    repeat = api.post(
        f"/usage-exceptions/{conflict_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "重复处理"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == "USAGE_CONFLICT_RESOLVED"
    audits = _rows(app, Audit, object_type="usage_conflict", object_id=conflict_id)
    assert len(audits) == 1
    assert audits[0].action == "usage.conflict_rejected"
    assert audits[0].reason == "原始执行以已入库事实为准"

    pending_after = api.get(
        "/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"}
    ).json()
    assert conflict_id not in {row["id"] for row in pending_after["conflicts"]}
    all_rows = api.get(
        "/usage-exceptions?state=all", headers={"X-Assignment-Id": "a_xu_review"}
    ).json()
    resolved = next(row for row in all_rows["conflicts"] if row["id"] == conflict_id)
    assert resolved["status"] == "rejected"
    replay_conflict = _post_event(api, {**body, "version_id": "v_code"})
    assert replay_conflict.status_code == 409
    assert replay_conflict.json()["code"] == "EVENT_CONFLICT"
    assert replay_conflict.json()["details"]["conflict_id"] == conflict_id
    assert len(
        _rows(
            app,
            UsageConflict,
            conflict_kind="EVENT_CONFLICT",
            existing_fact_id=created.json()["fact_id"],
        )
    ) == 1

    second = _post_event(
        api,
        _event(event_id="evt_resolve_2", execution_id="run_resolve_2"),
    )
    assert second.status_code == 201
    api.logout()
    second_conflict = _post_event(
        api,
        _event(
            event_id="evt_resolve_3",
            execution_id="run_resolve_2",
        ),
        person="p_new",
    )
    assert second_conflict.status_code == 409
    second_id = second_conflict.json()["details"]["conflict_id"]
    api.login("p_xu")
    accepted = api.post(
        f"/usage-exceptions/{second_id}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "确认既有事实为唯一有效记录"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["scored"] is False
    assert len(_rows(app, UsageFact)) == facts_before + 1
    assert len(_rows(app, ScoreEntry)) == scores_before
    accepted_audit = _rows(
        app, Audit, object_type="usage_conflict", object_id=second_id
    )
    assert len(accepted_audit) == 1
    assert accepted_audit[0].action == "usage.conflict_accepted"


def test_usage_conflict_scope_uses_event_departments(api, app):
    session = app.state.session_factory()
    try:
        session.add(
            UsageConflict(
                id="uc_scope_outside",
                org_id="org_1",
                app_id="app_1",
                event_id="evt_scope_outside",
                execution_id="run_scope_outside",
                tool_id="t_excel",
                version_id="v_excel",
                person_id="p_zhou",
                type="USE_SUCCEEDED",
                occurred_at=datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0),
                existing_fact_id="fact_missing",
                conflict_kind="EXECUTION_CONFLICT",
                payload={"incoming": {}, "existing": {}},
                status="pending_review",
            )
        )
        session.commit()
    finally:
        session.close()

    api.login("p_chen")
    denied = api.post(
        "/usage-exceptions/uc_scope_outside/resolve",
        headers={"X-Assignment-Id": "a_chen_review"},
        json={"action": "reject", "reason": "越权范围核验"},
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "OUT_OF_SCOPE"
    api.login("p_xu")
    allowed = api.get(
        "/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"}
    )
    assert "uc_scope_outside" in {row["id"] for row in allowed.json()["conflicts"]}


def test_delayed_events_and_automation_are_reviewed_without_human_scoring(
    api, app
):
    api.login("p_shen")
    today = date.today()
    period = {"from": (today - timedelta(days=1)).isoformat(), "to": (today + timedelta(days=1)).isoformat()}
    before = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "direction": "consumer",
            "group_by": "department",
            "from": period["from"],
            "to": period["to"],
        },
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert before.status_code == 200, before.text
    before_value = before.json()["value"]
    api.logout()

    delayed = _post_event(
        api,
        _event(
            event_id="evt_delayed_rejected",
            execution_id="run_delayed_rejected",
            occurred_at=(
                datetime.now(timezone.utc) - timedelta(days=10)
            ).isoformat(),
        ),
        person="p_new",
    )
    assert delayed.status_code == 202
    assert delayed.json()["status"] == "pending_review"
    assert not [
        row
        for row in score_entries(
            app, tool_id="t_sheet", reason="FIRST_USE", person_id="p_lin"
        )
        if row.cause_id == "first_use:t_sheet:p_new"
    ]

    api.login("p_xu")
    rejected = api.post(
        f"/usage-exceptions/{delayed.json()['fact_id']}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "reject", "reason": "超过允许回传窗口且无法核实"},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["scored"] is False
    assert not [
        row
        for row in _rows(app, ScoreEntry, tool_id="t_sheet", reason="FIRST_USE")
        if row.cause_id == "first_use:t_sheet:p_new"
    ]
    api.logout()

    delayed_ok = _post_event(
        api,
        _event(
            event_id="evt_delayed_accepted",
            execution_id="run_delayed_accepted",
            occurred_at=(
                datetime.now(timezone.utc) - timedelta(days=9)
            ).isoformat(),
        ),
        person="p_liang",
    )
    assert delayed_ok.status_code == 202
    api.login("p_xu")
    accepted = api.post(
        f"/usage-exceptions/{delayed_ok.json()['fact_id']}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "已核对清单和任务回执"},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["status"] == "accepted"
    assert accepted.json()["scored"] is True
    repeat = api.post(
        f"/usage-exceptions/{delayed_ok.json()['fact_id']}/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "重复受理"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["code"] == "USAGE_FACT_RESOLVED"
    caused = [
        row
        for row in _rows(app, ScoreEntry, tool_id="t_sheet", reason="FIRST_USE")
        if row.cause_id == "first_use:t_sheet:p_liang"
    ]
    assert len(caused) == 1

    api.login("p_shen")
    middle = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "direction": "consumer",
            "group_by": "department",
            "from": period["from"],
            "to": period["to"],
        },
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert middle.status_code == 200, middle.text
    automation = _post_event(
        api,
        {
            **_event(
                event_id="evt_automation_realign",
                execution_id="run_automation_realign",
                type="AUTOMATION_RUN",
                occurred_at=(
                    datetime.now(timezone.utc) - timedelta(minutes=30)
                ).isoformat(),
            ),
        },
        person=None,
    )
    assert automation.status_code == 201, automation.text
    assert automation.json()["status"] == "accepted"
    after = api.get(
        "/statistics",
        params={
            "metric": "effective_runs",
            "direction": "consumer",
            "group_by": "department",
            "from": period["from"],
            "to": period["to"],
        },
        headers={"X-Assignment-Id": "a_shen_admin"},
    )
    assert after.status_code == 200, after.text
    assert after.json()["value"] == middle.json()["value"] == before_value
    automation_fact = _rows(app, UsageFact, id=automation.json()["fact_id"])[0]
    assert automation_fact.type == "AUTOMATION_RUN"
    assert automation_fact.person_id is None


def test_integrity_error_race_persists_execution_conflict(api, app, monkeypatch):
    api.logout()
    occurred = datetime.now(timezone.utc) - timedelta(hours=2)
    occurred = occurred.replace(microsecond=0)
    body = _event(
        event_id="evt_race_loser",
        execution_id="run_race_conflict",
        occurred_at=occurred.isoformat(),
    )
    original_now = usage_router.now_utc
    inserted = {"done": False}

    def racing_now():
        if not inserted["done"]:
            inserted["done"] = True
            session = app.state.session_factory()
            try:
                session.add(
                    UsageFact(
                        org_id="org_1",
                        event_id="evt_race_winner",
                        execution_id="run_race_conflict",
                        type="USE_SUCCEEDED",
                        tool_id="t_sheet",
                        version_id="v_12",
                        person_id="p_new",
                        app_id="app_1",
                        channel="REST",
                        occurred_at=as_utc(occurred),
                        provider_dept_id="dep_dev",
                        consumer_dept_id="dep_dev",
                        provider_path_ids=["dep_root", "dep_dev"],
                        consumer_path_ids=["dep_root", "dep_dev"],
                        status="accepted",
                        payload={"fingerprint": {"tool_id": "t_sheet"}},
                    )
                )
                session.commit()
            finally:
                session.close()
        return original_now()

    monkeypatch.setattr(usage_router, "now_utc", racing_now)
    response = _post_event(api, body, person="p_liang")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "EXECUTION_CONFLICT"
    assert inserted["done"] is True
    conflicts = _rows(
        app,
        UsageConflict,
        conflict_kind="EXECUTION_CONFLICT",
        status="pending_review",
    )
    assert len(conflicts) == 1
    winner = _rows(app, UsageFact, event_id="evt_race_winner")[0]
    assert conflicts[0].existing_fact_id == winner.id
    assert len(_rows(app, UsageFact, execution_id="run_race_conflict")) == 1


def test_legacy_duplicate_execution_migration_preserves_facts_and_ledger(
    tmp_path, monkeypatch
):
    db_file = tmp_path / "legacy-conflicts.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("EASYHUB_DB_URL", url)
    cfg = Config(
        str(Path(__file__).resolve().parents[1] / "alembic.ini")
    )
    command.upgrade(cfg, "c3d9a1f2b8e4")
    engine = create_engine(url)
    stamp = "2026-01-01 00:00:00.000000"
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO organizations (id, display_name, time_zone, created_at) "
                "VALUES ('org_legacy', 'Legacy Org', 'Asia/Shanghai', :stamp)"
            ),
            {"stamp": stamp},
        )
        for fact_id, event_id, fact_type, person_id in (
            ("f_legacy_human", "evt_legacy_human", "USE_SUCCEEDED", "p_legacy"),
            ("f_legacy_auto", "evt_legacy_auto", "AUTOMATION_RUN", None),
        ):
            conn.execute(
                text(
                    "INSERT INTO usage_facts (id, org_id, event_id, execution_id, type, "
                    "tool_id, version_id, person_id, app_id, channel, occurred_at, "
                    "received_at, provider_dept_id, consumer_dept_id, status, source_ref, "
                    "payload, created_at) VALUES (:id, 'org_legacy', :event_id, "
                    "'run_legacy_dup', :type, 't_legacy', 'v_legacy', :person_id, "
                    "'app_legacy', 'REST', :stamp, :stamp, 'dep_legacy', 'dep_legacy', "
                    "'accepted', NULL, '{}', :stamp)"
                ),
                {
                    "id": fact_id,
                    "event_id": event_id,
                    "type": fact_type,
                    "person_id": person_id,
                    "stamp": stamp,
                },
            )
        conn.execute(
            text(
                "INSERT INTO score_entries (id, org_id, person_id, tool_id, department_id, "
                "reason, delta, rule_version, cause_id, reversal_of, occurred_at, created_at) "
                "VALUES ('sc_legacy', 'org_legacy', 'p_legacy', 't_legacy', 'dep_legacy', "
                "'FIRST_USE', 1, 'v1', 'first_use:t_legacy:p_legacy', NULL, :stamp, :stamp)"
            ),
            {"stamp": stamp},
        )

    command.upgrade(cfg, "head")
    engine = create_engine(url)
    insp = inspect(engine)
    indexes = {row["name"]: row for row in insp.get_indexes("usage_facts")}
    assert indexes["ux_fact_execution_cross_source"]["unique"] == 1
    assert indexes["ux_fact_execution_cross_source"]["column_names"] == [
        "org_id",
        "tool_id",
        "execution_id",
    ]
    assert not any(
        set(row.get("column_names") or [])
        == {"org_id", "tool_id", "execution_id", "type"}
        for row in insp.get_unique_constraints("usage_facts")
    )
    with engine.connect() as conn:
        facts = {
            row["id"]: row
            for row in conn.execute(
                text(
                    "SELECT id, type, execution_id, status FROM usage_facts "
                    "WHERE org_id = 'org_legacy'"
                )
            ).mappings()
        }
        assert facts["f_legacy_human"]["execution_id"] == "run_legacy_dup"
        assert facts["f_legacy_human"]["status"] == "accepted"
        assert facts["f_legacy_auto"]["execution_id"] is None
        assert facts["f_legacy_auto"]["status"] == "pending_review"
        conflict = conn.execute(
            text("SELECT * FROM usage_conflicts WHERE org_id = 'org_legacy'")
        ).mappings().one()
        payload = conflict["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        assert conflict["conflict_kind"] == "EXECUTION_CONFLICT"
        assert conflict["existing_fact_id"] == "f_legacy_human"
        assert payload["legacy"] is True
        assert payload["duplicate_fact_id"] == "f_legacy_auto"
        assert payload["original_execution_id"] == "run_legacy_dup"
        assert payload["original_status"] == "accepted"
        score = conn.execute(
            text("SELECT COUNT(*), SUM(delta) FROM score_entries WHERE org_id = 'org_legacy'")
        ).one()
        assert tuple(score) == (1, 1)

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO usage_facts (id, org_id, event_id, execution_id, type, "
                    "tool_id, channel, occurred_at, received_at, provider_path_ids, "
                    "consumer_path_ids, status, payload, created_at) VALUES "
                    "('f_duplicate_after', 'org_legacy', 'evt_dup_after', "
                    "'run_legacy_dup', 'USE_SUCCEEDED', 't_legacy', 'REST', :stamp, :stamp, "
                    "'[]', '[]', 'accepted', '{}', :stamp)"
                ),
                {"stamp": stamp},
            )

    command.downgrade(cfg, "c3d9a1f2b8e4")
    engine.dispose()
    engine = create_engine(url)
    insp = inspect(engine)
    assert "usage_conflicts" not in insp.get_table_names()
    old_uniques = {
        tuple(row.get("column_names") or [])
        for row in insp.get_unique_constraints("usage_facts")
    }
    assert ("org_id", "tool_id", "execution_id", "type") in old_uniques
    with engine.connect() as conn:
        restored = {
            row["id"]: row
            for row in conn.execute(
                text(
                    "SELECT id, execution_id, status FROM usage_facts "
                    "WHERE org_id = 'org_legacy'"
                )
            ).mappings()
        }
        assert restored["f_legacy_human"]["execution_id"] == "run_legacy_dup"
        assert restored["f_legacy_auto"]["execution_id"] == "run_legacy_dup"
        assert restored["f_legacy_auto"]["status"] == "accepted"

    command.upgrade(cfg, "head")
    engine.dispose()
    engine = create_engine(url)
    with engine.connect() as conn:
        conflict_count = conn.execute(
            text("SELECT COUNT(*) FROM usage_conflicts WHERE org_id = 'org_legacy'")
        ).scalar_one()
        fact_count = conn.execute(
            text("SELECT COUNT(*) FROM usage_facts WHERE org_id = 'org_legacy'")
        ).scalar_one()
        assert conflict_count == 1
        assert fact_count == 2
    engine.dispose()


def test_legacy_conflict_resolution_rejects_only_the_duplicate_fact(api, app):
    api.logout()
    occurred = as_utc(datetime.now(timezone.utc) - timedelta(hours=2))
    session = app.state.session_factory()
    try:
        canonical = UsageFact(
            id="f_legacy_resolution_human",
            org_id="org_1",
            event_id="evt_legacy_resolution_human",
            execution_id="run_legacy_resolution",
            type="USE_SUCCEEDED",
            tool_id="t_sheet",
            version_id="v_12",
            person_id="p_zhou",
            app_id="app_1",
            channel="REST",
            occurred_at=occurred,
            provider_dept_id="dep_dev",
            consumer_dept_id="dep_ops",
            provider_path_ids=["dep_root", "dep_dev"],
            consumer_path_ids=["dep_root", "dep_ops"],
            status="accepted",
            payload={"fingerprint": {"tool_id": "t_sheet"}},
        )
        duplicate = UsageFact(
            id="f_legacy_resolution_auto",
            org_id="org_1",
            event_id="evt_legacy_resolution_auto",
            execution_id=None,
            type="AUTOMATION_RUN",
            tool_id="t_sheet",
            version_id="v_12",
            person_id=None,
            app_id="app_1",
            channel="REST",
            occurred_at=occurred,
            provider_dept_id="dep_dev",
            consumer_dept_id="dep_ops",
            provider_path_ids=["dep_root", "dep_dev"],
            consumer_path_ids=["dep_root", "dep_ops"],
            status="pending_review",
            payload={},
        )
        snapshot = {
            "legacy": True,
            "original_execution_id": "run_legacy_resolution",
            "original_status": "accepted",
            "duplicate_fact_id": duplicate.id,
            "canonical_fact_id": canonical.id,
            "group_fact_ids": [canonical.id, duplicate.id],
            "incoming": {
                "fact_id": duplicate.id,
                "event_id": duplicate.event_id,
                "execution_id": "run_legacy_resolution",
                "type": duplicate.type,
                "tool_id": duplicate.tool_id,
                "version_id": duplicate.version_id,
                "person_id": duplicate.person_id,
                "app_id": duplicate.app_id,
                "occurred_at": occurred.isoformat(),
                "provider_dept_id": duplicate.provider_dept_id,
                "consumer_dept_id": duplicate.consumer_dept_id,
                "status": "accepted",
            },
            "existing": {
                "fact_id": canonical.id,
                "event_id": canonical.event_id,
                "execution_id": canonical.execution_id,
                "type": canonical.type,
                "tool_id": canonical.tool_id,
                "version_id": canonical.version_id,
                "person_id": canonical.person_id,
                "app_id": canonical.app_id,
                "occurred_at": occurred.isoformat(),
                "provider_dept_id": canonical.provider_dept_id,
                "consumer_dept_id": canonical.consumer_dept_id,
                "status": canonical.status,
            },
        }
        conflict_row = UsageConflict(
            id="uc_legacy_resolution",
            org_id="org_1",
            app_id="app_1",
            event_id="evt_legacy_resolution_auto",
            execution_id="run_legacy_resolution",
            tool_id="t_sheet",
            version_id="v_12",
            person_id=None,
            type="AUTOMATION_RUN",
            occurred_at=occurred,
            existing_fact_id=canonical.id,
            conflict_kind="EXECUTION_CONFLICT",
            payload=snapshot,
            status="pending_review",
        )
        session.add_all([canonical, duplicate, conflict_row])
        session.commit()
    finally:
        session.close()

    facts_before = len(_rows(app, UsageFact))
    scores_before = len(_rows(app, ScoreEntry))
    score_total_before = sum(row.delta for row in _rows(app, ScoreEntry))

    api.login("p_xu")
    pending = api.get(
        "/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"}
    )
    assert pending.status_code == 200, pending.text
    pending_body = pending.json()
    assert pending_body["pending_conflict_total"] >= 1
    assert pending_body["pending_fact_total"] >= 1
    assert "uc_legacy_resolution" in {
        row["id"] for row in pending_body["conflicts"]
    }

    direct = api.post(
        "/usage-exceptions/f_legacy_resolution_auto/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "尝试绕过执行冲突统一核查"},
    )
    assert direct.status_code == 409, direct.text
    assert direct.json()["code"] == "USAGE_CONFLICT_PENDING"
    assert direct.json()["details"]["conflict_id"] == "uc_legacy_resolution"

    resolved = api.post(
        "/usage-exceptions/uc_legacy_resolution/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "保留历史人工事实，拒绝重复自动记录"},
    )
    assert resolved.status_code == 200, resolved.text
    resolved_body = resolved.json()
    assert resolved_body["status"] == "accepted"
    assert resolved_body["scored"] is False
    assert resolved_body["duplicate_fact_id"] == "f_legacy_resolution_auto"
    assert resolved_body["duplicate_fact_status"] == "rejected"
    assert resolved_body["resolution"]["action"] == "accept"
    assert (
        resolved_body["resolution"]["existing_fact_id"]
        == "f_legacy_resolution_human"
    )

    conflict_rows = _rows(
        app, UsageConflict, id="uc_legacy_resolution"
    )
    assert len(conflict_rows) == 1
    assert conflict_rows[0].status == "accepted"
    assert conflict_rows[0].resolved_by == "p_xu"
    conflict_payload = conflict_rows[0].payload
    assert conflict_payload["legacy_resolution"] == {
        "duplicate_fact_id": "f_legacy_resolution_auto",
        "status": "rejected",
        "canonical_fact_id": "f_legacy_resolution_human",
    }

    duplicate_row = _rows(
        app, UsageFact, id="f_legacy_resolution_auto"
    )[0]
    assert duplicate_row.status == "rejected"
    assert duplicate_row.execution_id is None
    assert duplicate_row.payload["legacy_resolution"]["conflict_id"] == (
        "uc_legacy_resolution"
    )
    assert duplicate_row.payload["legacy_resolution"]["canonical_fact_id"] == (
        "f_legacy_resolution_human"
    )
    canonical_row = _rows(
        app, UsageFact, id="f_legacy_resolution_human"
    )[0]
    assert canonical_row.status == "accepted"
    assert canonical_row.execution_id == "run_legacy_resolution"

    assert len(_rows(app, UsageFact)) == facts_before
    assert len(_rows(app, ScoreEntry)) == scores_before
    assert sum(row.delta for row in _rows(app, ScoreEntry)) == score_total_before

    legacy_audits = _rows(
        app,
        Audit,
        action="usage.legacy_duplicate_rejected",
        object_id="f_legacy_resolution_auto",
    )
    assert len(legacy_audits) == 1
    assert legacy_audits[0].after["status"] == "rejected"
    assert legacy_audits[0].after["scored"] is False
    assert legacy_audits[0].object_snapshot["canonical_fact_id"] == (
        "f_legacy_resolution_human"
    )
    conflict_audits = _rows(
        app,
        Audit,
        action="usage.conflict_accepted",
        object_id="uc_legacy_resolution",
    )
    assert len(conflict_audits) == 1

    pending_after = api.get(
        "/usage-exceptions", headers={"X-Assignment-Id": "a_xu_review"}
    )
    assert pending_after.status_code == 200, pending_after.text
    assert pending_after.json()["pending_conflict_total"] == 0
    assert pending_after.json()["pending_fact_total"] == 0
    assert pending_after.json()["pending_total"] == 0

    repeat_conflict = api.post(
        "/usage-exceptions/uc_legacy_resolution/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "reject", "reason": "重复收口"},
    )
    assert repeat_conflict.status_code == 409
    assert repeat_conflict.json()["code"] == "USAGE_CONFLICT_RESOLVED"
    repeat_fact = api.post(
        "/usage-exceptions/f_legacy_resolution_auto/resolve",
        headers={"X-Assignment-Id": "a_xu_review"},
        json={"action": "accept", "reason": "重复处理重复事实"},
    )
    assert repeat_fact.status_code == 409
    assert repeat_fact.json()["code"] == "USAGE_FACT_RESOLVED"
    assert len(
        _rows(
            app,
            Audit,
            action="usage.legacy_duplicate_rejected",
            object_id="f_legacy_resolution_auto",
        )
    ) == 1
    assert len(
        _rows(
            app,
            Audit,
            action="usage.conflict_accepted",
            object_id="uc_legacy_resolution",
        )
    ) == 1
