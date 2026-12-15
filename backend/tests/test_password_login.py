"""Username/password sign-in for pre-provisioned pilot accounts."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Assignment, Department, Person, Role, Membership
from app.seed import PILOT_PASSWORD, seed_all


def test_login_with_username_and_password(api):
    api.client.post("/api/v1/auth/logout")
    response = api.client.post(
        "/api/v1/auth/login",
        json={"username": "shenjianing", "password": PILOT_PASSWORD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["person"]["id"] == "p_shen"
    assert body["department"]["name"] == "数据通信维护部"
    assert any(view["template_key"] == "organization" for view in body["views"])
    me = api.client.get("/api/v1/me").json()
    assert me["display_name"] == "沈佳宁"

    session = api.client.get("/api/v1/auth/session").json()
    assert session["authenticated"] is True
    api.client.post("/api/v1/auth/logout")
    assert api.client.get("/api/v1/me").status_code == 401


def test_login_rejects_bad_credentials_and_has_no_registration(api):
    api.client.post("/api/v1/auth/logout")
    wrong = api.client.post(
        "/api/v1/auth/login",
        json={"username": "shenjianing", "password": "wrong-password"},
    )
    assert wrong.status_code == 401
    assert wrong.json()["code"] == "INVALID_CREDENTIALS"
    unknown = api.client.post(
        "/api/v1/auth/login",
        json={"username": "nobody", "password": PILOT_PASSWORD},
    )
    assert unknown.status_code == 401
    assert unknown.json()["code"] == "INVALID_CREDENTIALS"
    assert api.client.post("/api/v1/auth/register", json={}).status_code in {404, 405}


def test_seed_accounts_cover_all_roles_and_departments(client, app):
    session = app.state.session_factory()
    try:
        people = session.query(Person).all()
        assert len(people) >= 20
        assert all(person.username and person.password_hash for person in people)
        assert len({person.username for person in people}) == len(people)

        roles = {role.id: role.code for role in session.query(Role).all()}
        assigned_role_codes = {
            roles[assignment.role_id]
            for assignment in session.query(Assignment).all()
            if assignment.revoked_at is None
        }
        assert assigned_role_codes == {
            "STAFF",
            "CREATOR",
            "LEAD",
            "REVIEWER",
            "ADMIN",
            "PLATFORM",
            "APP_OWNER",
        }

        memberships = session.query(Membership).filter(Membership.valid_to.is_(None)).all()
        by_department: dict[str, set[str]] = {}
        for membership in memberships:
            by_department.setdefault(membership.department_id, set()).add(
                membership.person_id
            )
        departments = {row.id: row for row in session.query(Department).all()}
        assert set(departments) == {"dep_root", "dep_dev", "dep_ops", "dep_fin"}
        assert {departments[d].parent_id for d in ("dep_dev", "dep_ops", "dep_fin")} == {"dep_root"}
        # Every seeded employee is attached to exactly one active department.
        assert {membership.person_id for membership in memberships} == {p.id for p in people}
        assert len({membership.person_id for membership in memberships}) == len(people)
        counts: dict[str, int] = {}
        for membership in memberships:
            counts[membership.department_id] = counts.get(membership.department_id, 0) + 1
        assert counts["dep_root"] >= 1
        for dept_id in ("dep_dev", "dep_ops", "dep_fin"):
            assert counts[dept_id] >= 4

        lead_scopes = {
            assignment.scope_id
            for assignment in session.query(Assignment)
            .filter(Assignment.role_id == "r_lead")
            .all()
            if assignment.revoked_at is None
        }
        assert lead_scopes == {"dep_dev", "dep_ops", "dep_fin"}
        lead_role = session.get(Role, "r_lead")
        admin_role = session.get(Role, "r_admin")
        assert lead_role.display_name == admin_role.display_name == "部长"
    finally:
        session.close()


def test_password_login_does_not_require_dev_mode(tmp_path):
    settings = Settings(
        db_url=f"sqlite:///{(tmp_path / 'login.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        dev_mode=False,
        seed_on_start=True,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        session = app.state.session_factory()
        try:
            seed_all(session, settings)
        finally:
            session.close()
        ok = client.post(
            "/api/v1/auth/login",
            json={"username": "linlan", "password": PILOT_PASSWORD},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["person"]["id"] == "p_lin"
        dev = client.post("/api/v1/auth/dev-login", json={"person_id": "p_lin"})
        assert dev.status_code == 404
