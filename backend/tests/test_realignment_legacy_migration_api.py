"""Run a migrated legacy execution conflict through the review API."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.main import create_app
from app.models import (
    Assignment,
    Audit,
    Department,
    Membership,
    Person,
    Role,
    ScoreEntry,
    UsageConflict,
    UsageFact,
)
from app.timeutil import now_utc


def test_migrated_legacy_conflict_review_round_trip(tmp_path, monkeypatch):
    db_url = f"sqlite:///{(tmp_path / 'legacy-api.db').as_posix()}"
    monkeypatch.setenv("EASYHUB_DB_URL", db_url)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(cfg, "c3d9a1f2b8e4")
    engine = create_engine(db_url)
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
                    "'run_legacy_api', :type, 't_legacy', 'v_legacy', :person_id, "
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
                "VALUES ('sc_legacy_api', 'org_legacy', 'p_legacy', 't_legacy', 'dep_legacy', "
                "'FIRST_USE', 1, 'v1', 'first_use:t_legacy:p_legacy', NULL, :stamp, :stamp)"
            ),
            {"stamp": stamp},
        )
    engine.dispose()
    command.upgrade(cfg, "head")

    settings = Settings(
        db_url=db_url,
        storage_dir=tmp_path / "storage",
        seed_on_start=False,
        auto_create=False,
        dev_mode=True,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        session = app.state.session_factory()
        try:
            session.add(
                Department(
                    id="dep_legacy",
                    org_id="org_legacy",
                    code="LEGACY",
                    name="Legacy Department",
                    normalized_name="legacy department",
                    parent_id=None,
                    path_ids=["dep_legacy"],
                    status="ACTIVE",
                )
            )
            session.add(
                Person(
                    id="p_legacy_reviewer",
                    org_id="org_legacy",
                    display_name="Legacy Reviewer",
                    status="ACTIVE",
                    username="legacy-reviewer",
                )
            )
            session.add(
                Role(
                    id="r_legacy_reviewer",
                    org_id="org_legacy",
                    code="LEGACY_REVIEWER",
                    display_name="Legacy Reviewer",
                    management_name="Legacy Reviewer",
                    normalized_name="legacy reviewer",
                    status="ACTIVE",
                    permission_keys=["ops.platform", "audit.read"],
                    template_keys=["personal"],
                )
            )
            session.flush()
            valid_from = now_utc() - timedelta(days=1)
            session.add_all(
                [
                    Membership(
                        id="m_legacy_reviewer",
                        org_id="org_legacy",
                        person_id="p_legacy_reviewer",
                        department_id="dep_legacy",
                        is_primary=True,
                        valid_from=valid_from,
                    ),
                    Assignment(
                        id="a_legacy_reviewer",
                        org_id="org_legacy",
                        person_id="p_legacy_reviewer",
                        role_id="r_legacy_reviewer",
                        scope_kind="ROOT",
                        scope_id="dep_legacy",
                        scope_label="Legacy Department",
                        include_descendants=True,
                        valid_from=valid_from,
                    ),
                ]
            )
            session.commit()
            conflict = session.query(UsageConflict).one()
            conflict_id = conflict.id
            payload = conflict.payload
            if isinstance(payload, str):
                payload = json.loads(payload)
            assert payload["legacy"] is True
            assert payload["duplicate_fact_id"] == "f_legacy_auto"
            facts_before = session.query(UsageFact).count()
            scores_before = session.query(ScoreEntry).count()
            ledger_before = sum(row.delta for row in session.query(ScoreEntry).all())
        finally:
            session.close()

        login = client.post(
            "/api/v1/auth/dev-login",
            json={"person_id": "p_legacy_reviewer"},
        )
        assert login.status_code == 200, login.text
        headers = {
            "X-Assignment-Id": "a_legacy_reviewer",
            "Idempotency-Key": "legacy-review-resolve-key",
        }
        pending = client.get("/api/v1/usage-exceptions", headers=headers)
        assert pending.status_code == 200, pending.text
        pending_body = pending.json()
        assert pending_body["pending_conflict_total"] == 1
        assert pending_body["pending_fact_total"] == 1
        assert pending_body["pending_total"] == 2
        assert [row["id"] for row in pending_body["conflicts"]] == [conflict_id]

        blocked = client.post(
            "/api/v1/usage-exceptions/f_legacy_auto/resolve",
            headers={**headers, "Idempotency-Key": "legacy-review-blocked-key"},
            json={"action": "accept", "reason": "Direct legacy fact path"},
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["code"] == "USAGE_CONFLICT_PENDING"
        assert blocked.json()["details"]["conflict_id"] == conflict_id

        resolved = client.post(
            f"/api/v1/usage-exceptions/{conflict_id}/resolve",
            headers={**headers, "Idempotency-Key": "legacy-review-resolve-key"},
            json={"action": "accept", "reason": "Keep canonical human fact"},
        )
        assert resolved.status_code == 200, resolved.text
        resolved_body = resolved.json()
        assert resolved_body["status"] == "accepted"
        assert resolved_body["scored"] is False
        assert resolved_body["duplicate_fact_id"] == "f_legacy_auto"
        assert resolved_body["duplicate_fact_status"] == "rejected"

        session = app.state.session_factory()
        try:
            conflict = session.get(UsageConflict, conflict_id)
            duplicate = session.get(UsageFact, "f_legacy_auto")
            canonical = session.get(UsageFact, "f_legacy_human")
            assert conflict.status == "accepted"
            assert conflict.payload["legacy_resolution"] == {
                "duplicate_fact_id": "f_legacy_auto",
                "status": "rejected",
                "canonical_fact_id": "f_legacy_human",
            }
            assert duplicate.status == "rejected"
            assert duplicate.execution_id is None
            assert duplicate.payload["legacy_resolution"]["conflict_id"] == conflict_id
            assert canonical.status == "accepted"
            assert canonical.execution_id == "run_legacy_api"
            assert session.query(UsageFact).count() == facts_before
            assert session.query(ScoreEntry).count() == scores_before
            assert sum(row.delta for row in session.query(ScoreEntry).all()) == ledger_before
            assert (
                session.query(Audit)
                .filter_by(
                    action="usage.legacy_duplicate_rejected",
                    object_id="f_legacy_auto",
                )
                .count()
                == 1
            )
        finally:
            session.close()

        after = client.get("/api/v1/usage-exceptions", headers=headers)
        assert after.status_code == 200, after.text
        assert after.json()["pending_conflict_total"] == 0
        assert after.json()["pending_fact_total"] == 0
        assert after.json()["pending_total"] == 0

        repeat = client.post(
            f"/api/v1/usage-exceptions/{conflict_id}/resolve",
            headers={**headers, "Idempotency-Key": "legacy-review-repeat-key"},
            json={"action": "reject", "reason": "Repeat resolution"},
        )
        assert repeat.status_code == 409
        assert repeat.json()["code"] == "USAGE_CONFLICT_RESOLVED"

    app.state.engine.dispose()
