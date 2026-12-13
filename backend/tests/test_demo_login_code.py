from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_demo_login_code_gate(tmp_path):
    settings = Settings(
        db_url=f"sqlite:///{(tmp_path / 'auth.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        seed_on_start=True,
        dev_mode=True,
        demo_login_code="demo-code-123",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        missing = client.post("/api/v1/auth/dev-login", json={"person_id": "p_lin"})
        assert missing.status_code == 401
        assert missing.json()["code"] == "DEMO_CODE_REQUIRED"
        wrong = client.post(
            "/api/v1/auth/dev-login",
            json={"person_id": "p_lin", "access_code": "wrong"},
        )
        assert wrong.status_code == 401
        ok = client.post(
            "/api/v1/auth/dev-login",
            json={"person_id": "p_lin", "access_code": "demo-code-123"},
        )
        assert ok.status_code == 200
        assert ok.json()["person"]["id"] == "p_lin"
