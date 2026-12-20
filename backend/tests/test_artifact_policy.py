"""D6 artifact policy regressions for local and production configurations."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import init_db, make_engine
from app.main import create_app
from app.models import Artifact, Download
from app.seed import PILOT_PASSWORD
from app.services.artifacts import artifact_ready
from tests.utils import Api


def _production_settings(tmp_path, **overrides) -> Settings:
    values = {
        "db_url": f"sqlite:///{(tmp_path / 'production.db').as_posix()}",
        "storage_dir": tmp_path / "storage",
        "environment": "production",
        "dev_mode": False,
        "cookie_secure": True,
        "seed_on_start": False,
        "auto_create": False,
        "allow_sqlite_production": True,
        "file_check_level": "CONTENT",
        "file_check_policy_revision": 7,
        "rate_limit_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def _artifact(*, level: str, revision: int) -> Artifact:
    return Artifact(
        id=f"art_{level.lower()}_{revision}",
        org_id="org_easyhub",
        filename="fixture.txt",
        size_bytes=7,
        sha256="a" * 64,
        object_ref="artifacts/fixture.bin",
        check_state="PASSED",
        check_level=level,
        policy_revision=revision,
        uploaded_by_id="p_lin",
    )


def test_production_configuration_rejects_basic_format_only_check(tmp_path):
    unsafe = _production_settings(tmp_path, file_check_level="BASIC")

    with pytest.raises(RuntimeError) as excinfo:
        unsafe.validate()

    message = str(excinfo.value)
    assert "EASYHUB_FILE_CHECK_LEVEL must be CONTENT" in message
    assert "BASIC" in message


def test_local_default_still_allows_basic_but_production_gate_fails_closed(tmp_path):
    local = Settings()
    local_basic = _artifact(level="BASIC", revision=1)
    assert local.file_check_level == "BASIC"
    assert artifact_ready(local_basic, local) is True

    production_basic_setting = _production_settings(
        tmp_path, file_check_level="BASIC", file_check_policy_revision=1
    )
    assert artifact_ready(local_basic, production_basic_setting) is False

    production_formal = _production_settings(tmp_path)
    assert artifact_ready(_artifact(level="BASIC", revision=7), production_formal) is False
    assert artifact_ready(_artifact(level="CONTENT", revision=6), production_formal) is False
    assert artifact_ready(_artifact(level="CONTENT", revision=7), production_formal) is True


def test_production_does_not_issue_download_for_basic_artifact(tmp_path):
    settings = _production_settings(tmp_path)
    settings.validate()
    seed_engine = make_engine(settings)
    init_db(seed_engine)
    seed_engine.dispose()

    app = create_app(settings, seed=True)
    with TestClient(app, base_url="https://testserver") as client:
        logged_in = client.post(
            "/api/v1/auth/login",
            json={"username": "zhouhe", "password": PILOT_PASSWORD},
        )
        assert logged_in.status_code == 200, logged_in.text
        api = Api(client)

        session = app.state.session_factory()
        try:
            downloads_before = session.query(Download).count()
        finally:
            session.close()

        denied = api.post(
            "/tools/t_sheet/downloads",
            json={"version_id": "v_12"},
        )
        assert denied.status_code == 409, denied.text
        assert denied.json()["code"] == "ARTIFACT_NOT_READY"

        session = app.state.session_factory()
        try:
            assert session.query(Download).count() == downloads_before
        finally:
            session.close()
