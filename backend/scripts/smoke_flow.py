"""Manual end-to-end smoke: draft -> artifact -> submit -> approve -> download.

Run from the backend directory with a throwaway database:
    python scripts/smoke_flow.py
"""

from __future__ import annotations

import io
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def main() -> int:
    base = Path(__file__).resolve().parent.parent / "var"
    db_path = base / "flow.db"
    storage = base / "flow-storage"
    if db_path.exists():
        db_path.unlink()
    if storage.exists():
        shutil.rmtree(storage)
    settings = Settings(
        db_url=f"sqlite:///{db_path.as_posix()}",
        storage_dir=storage,
        seed_on_start=True,
    )
    app = create_app(settings)
    failures = 0

    def check(label: str, response, expected: int = 200):
        nonlocal failures
        ok = response.status_code == expected
        if not ok:
            failures += 1
        print(f"{'PASS' if ok else 'FAIL'} {label}: {response.status_code}")
        if not ok:
            print("      ", response.text[:500])
        return response

    with TestClient(app) as client:
        def login(person_id: str):
            client.post("/api/v1/auth/logout")
            check("login " + person_id, client.post("/api/v1/auth/dev-login", json={"person_id": person_id}))

        login("p_lin")
        created = check(
            "create draft",
            client.post(
                "/api/v1/tools",
                headers={"Idempotency-Key": "flow-create"},
                json={"kind": "UTILITY", "name": "测试合并工具", "summary": "测试用途", "domain_id": "domain_data"},
            ),
            201,
        ).json()
        tool_id, version_id = created["tool_id"], created["version_id"]
        print("tool", tool_id, "version", version_id)

        uploaded = check(
            "upload artifact",
            client.post(
                "/api/v1/artifacts",
                headers={"Idempotency-Key": "flow-upload"},
                files={"file": ("tool.zip", io.BytesIO(b"PK flow content"), "application/zip")},
            ),
            201,
        ).json()
        patch = {
            "name": "测试合并工具",
            "summary": "测试用途",
            "instructions": "打开后选择文件。",
            "semver": "1.0.0",
            "domain_id": "domain_data",
            "tags": ["测试"],
            "source": {"type": "FILE", "artifact_id": uploaded["id"]},
            "manifest": {
                "environment": "Windows 11",
                "data_access": "只读所选文件",
                "platform": "Windows",
                "entrypoint": "打开工具",
            },
            "audience": {"mode": "OWNER_ONLY"},
            "step": "audience",
        }
        check(
            "patch version",
            client.patch(
                f"/api/v1/versions/{version_id}",
                headers={"Idempotency-Key": "flow-patch", "If-Match": '"1"'},
                json=patch,
            ),
        )
        preview = check(
            "submit preview",
            client.post(
                f"/api/v1/versions/{version_id}/submit-preview",
                headers={"Idempotency-Key": "flow-preview"},
            ),
        ).json()
        print("preview", preview["approval_scope"], preview["reviewer_status"], preview["can_submit"])
        check(
            "submit",
            client.post(
                f"/api/v1/versions/{version_id}/submit",
                headers={"Idempotency-Key": "flow-submit", "If-Match": '"2"'},
                json={"preview_id": preview["preview_id"], "confirm_ownership": False},
            ),
        )
        login("p_chen")
        approvals = check(
            "list approvals",
            client.get("/api/v1/approvals", headers={"X-Assignment-Id": "a_chen_review"}),
        ).json()
        target = next((item for item in approvals["items"] if item["tool_id"] == tool_id), None)
        assert target is not None, "approval not visible to reviewer"
        check(
            "approve",
            client.post(
                f"/api/v1/approvals/{target['id']}/decision",
                headers={
                    "X-Assignment-Id": "a_chen_review",
                    "If-Match": '"1"',
                    "Idempotency-Key": "flow-approve",
                },
                json={"decision": "approve"},
            ),
        )

        login("p_liang")
        detail = check("detail", client.get(f"/api/v1/tools/{tool_id}")).json()
        print("detail", detail["name"], detail["actions"], detail["stats"])
        version = detail["current_version"]["id"]
        grant = check(
            "download grant",
            client.post(
                f"/api/v1/tools/{tool_id}/downloads",
                headers={"Idempotency-Key": "flow-download"},
                json={"version_id": version},
            ),
            201,
        ).json()
        print("grant", grant)
        content = client.get(grant["content_path"])
        check("content", content)
        print("bytes", len(content.content), "sha", content.headers.get("x-content-sha256"))
        check(
            "review",
            client.put(
                f"/api/v1/tools/{tool_id}/reviews/me",
                headers={"Idempotency-Key": "flow-review"},
                json={"version_id": version, "score": 5, "text": "好用"},
            ),
        )
        check(
            "favorite",
            client.put(
                f"/api/v1/tools/{tool_id}/favorite",
                headers={"Idempotency-Key": "flow-favorite"},
            ),
        )

        login("p_shen")
        tool = client.get(f"/api/v1/tools/{tool_id}").json()
        check(
            "suspend",
            client.post(
                f"/api/v1/tools/{tool_id}/suspend",
                headers={
                    "X-Assignment-Id": "a_shen_admin",
                    "If-Match": f'"{tool["revision"]}"',
                    "Idempotency-Key": "flow-suspend",
                },
                json={"reason": "安全复核"},
            ),
        )
        check(
            "role rename",
            client.patch(
                "/api/v1/roles/r_admin/display-name",
                headers={
                    "X-Assignment-Id": "a_shen_admin",
                    "If-Match": '"1"',
                    "Idempotency-Key": "flow-rename",
                },
                json={"display_name": "组织管理员"},
            ),
        )
    print("failures:", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
