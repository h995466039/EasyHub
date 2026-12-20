"""Audit attribution, assignment isolation, and list cursor snapshot coverage."""

from __future__ import annotations

import io
from datetime import timedelta

from app.models import Approval, Assignment, Audit, Department, Person, Tool, Transfer
from app.services import audit as audit_service
from app.timeutil import now_utc
from tests.utils import etag


def _grant_root_assignment(api, person_id: str, role_id: str = "r_admin") -> str:
    api.login("p_shen")
    response = api.post(
        "/assignments",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={
            "person_id": person_id,
            "role_id": role_id,
            "scope_kind": "ROOT",
            "scope_id": "dep_root",
            "include_descendants": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_audit_list_isolates_selected_assignment_and_binds_scope_snapshot(api, app):
    root_assignment = _grant_root_assignment(api, "p_zhou")

    api.login("p_zhou")
    for index in (1, 2, 3):
        created = api.post(
            "/departments",
            headers={"X-Assignment-Id": "a_zhou_ops"},
            json={
                "parent_id": "dep_ops",
                "name": f"部门审计组{index}",
                "code": f"AUDITS{index}",
            },
        )
        assert created.status_code == 201, created.text
        if index == 2:
            first_department_page = api.get(
                "/audits",
                params={"limit": 1},
                headers={"X-Assignment-Id": "a_zhou_ops"},
            )
            assert first_department_page.status_code == 200, first_department_page.text
            department_cursor = first_department_page.json()["next_cursor"]
            assert department_cursor

    api.login("p_shen")
    domain = api.post(
        "/domains",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={"display_name": "审计隔离外域", "icon_key": "layers"},
    )
    assert domain.status_code == 201, domain.text

    api.login("p_zhou")
    department_list = api.get(
        "/audits",
        params={"limit": 100},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert department_list.status_code == 200, department_list.text
    department_items = department_list.json()["items"]
    assert department_items
    assert "domain.created" not in {row["action"] for row in department_items}
    assert all(
        row["scope_kind"] == "DEPARTMENT"
        and row["scope_id"] == "dep_ops"
        and row["assignment_id"] == "a_zhou_ops"
        for row in department_items
    )

    root_list = api.get(
        "/audits",
        params={"limit": 100},
        headers={"X-Assignment-Id": root_assignment},
    )
    assert root_list.status_code == 200, root_list.text
    assert "domain.created" in {row["action"] for row in root_list.json()["items"]}

    stale_assignment = api.get(
        "/audits",
        params={"limit": 1, "cursor": department_cursor},
        headers={"X-Assignment-Id": root_assignment},
    )
    assert stale_assignment.status_code == 422
    assert stale_assignment.json()["code"] == "INVALID_CURSOR"

    stale_snapshot = api.get(
        "/audits",
        params={"limit": 1, "cursor": department_cursor},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert stale_snapshot.status_code == 422
    assert stale_snapshot.json()["code"] == "INVALID_CURSOR"

    fresh = api.get(
        "/audits",
        params={"limit": 1},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    scope_cursor = fresh.json()["next_cursor"]
    assert scope_cursor
    session = app.state.session_factory()
    try:
        assignment = session.get(Assignment, "a_zhou_ops")
        assert assignment is not None
        assignment.include_descendants = False
        session.commit()
    finally:
        session.close()
    stale_scope = api.get(
        "/audits",
        params={"limit": 1, "cursor": scope_cursor},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert stale_scope.status_code == 422
    assert stale_scope.json()["code"] == "INVALID_CURSOR"


def test_publishing_write_audits_use_actual_assignment(api, app):
    api.login("p_zhou")

    version_created = api.post(
        "/tools/t_excel/versions",
        json={"semver": "1.9.0"},
    )
    assert version_created.status_code == 201, version_created.text
    version_id = version_created.json()["version_id"]

    patched = api.patch(
        f"/versions/{version_id}",
        headers={"If-Match": etag(1)},
        json={
            "change_note": "部门级审计归属验证",
            "confirm_inherited_source": True,
        },
    )
    assert patched.status_code == 200, patched.text
    preview = api.post(f"/versions/{version_id}/submit-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["can_submit"] is True, preview.json()["blockers"]
    submitted = api.post(
        f"/versions/{version_id}/submit",
        headers={"If-Match": etag(2)},
        json={"preview_id": preview.json()["preview_id"]},
    )
    assert submitted.status_code == 200, submitted.text

    artifact = api.post(
        "/artifacts",
        files={"file": ("dept-audit.txt", io.BytesIO(b"audit"), "text/plain")},
    )
    assert artifact.status_code == 201, artifact.text

    draft = api.post("/tools", json={"kind": "UTILITY"})
    assert draft.status_code == 201, draft.text
    deleted = api.delete(
        f"/versions/{draft.json()['version_id']}",
        headers={"If-Match": etag(1)},
    )
    assert deleted.status_code == 204, deleted.text

    audits = api.get(
        "/audits",
        params={"limit": 100},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert audits.status_code == 200, audits.text
    rows = audits.json()["items"]
    actions = {row["action"] for row in rows}
    assert {
        "tool.draft_created",
        "version.draft_created",
        "version.draft_updated",
        "version.previewed",
        "version.submitted",
        "artifact.uploaded",
        "version.deleted",
    } <= actions
    assert all(
        row["assignment_id"] == "a_zhou_ops"
        and row["scope_kind"] == "DEPARTMENT"
        and row["scope_id"] == "dep_ops"
        for row in rows
    )

    api.login("p_lin")
    lin_draft = api.post("/tools", json={"kind": "UTILITY"})
    assert lin_draft.status_code == 201, lin_draft.text
    session = app.state.session_factory()
    try:
        row = (
            session.query(Audit)
            .filter(
                Audit.action == "tool.draft_created",
                Audit.object_id == lin_draft.json()["tool_id"],
            )
            .one()
        )
        assert row.assignment_id == "a_lin_creator"
        assert row.scope_kind == "SELF"
        assert row.scope_id == "p_lin"
    finally:
        session.close()


def test_audit_record_without_assignment_is_actor_scoped(api, app):
    session = app.state.session_factory()
    try:
        actor = Person(
            id="p_no_assignment",
            org_id="org_1",
            display_name="无任职测试人",
            status="ACTIVE",
        )
        session.add(actor)
        session.flush()
        row = audit_service.record(
            session,
            actor=actor,
            action="test.no_assignment",
            object_type="test",
            object_id="object-1",
        )
        session.commit()
        assert row.assignment_id is None
        assert row.scope_kind == "SELF"
        assert row.scope_id == actor.id
    finally:
        session.close()


def test_approval_cursor_is_bound_to_assignment_scope_and_snapshot(api, app):
    root_assignment = _grant_root_assignment(api, "p_chen", "r_reviewer")
    api.login("p_shen")
    branch = api.post(
        "/assignments",
        headers={"X-Assignment-Id": "a_shen_admin"},
        json={
            "person_id": "p_chen",
            "role_id": "r_reviewer",
            "scope_kind": "DEPARTMENT",
            "scope_id": "dep_dev",
            "include_descendants": True,
        },
    )
    assert branch.status_code == 201, branch.text
    branch_assignment = branch.json()["id"]

    base = now_utc()
    session = app.state.session_factory()
    try:
        for index, (approval_id, scope_id) in enumerate(
            (
                ("ap_cursor_dev_a", "dep_dev"),
                ("ap_cursor_dev_b", "dep_dev"),
                ("ap_cursor_root", "dep_root"),
            )
        ):
            session.add(
                Approval(
                    id=approval_id,
                    org_id="org_1",
                    subject_type="VERSION",
                    tool_id="t_sheet",
                    version_id="v_12",
                    submitted_by_id="p_wang",
                    scope_kind="ROOT" if scope_id == "dep_root" else "DEPARTMENT",
                    scope_id=scope_id,
                    scope_label="全组织" if scope_id == "dep_root" else "路由器维护部",
                    state="OPEN",
                    revision=1,
                    created_at=base - timedelta(seconds=index),
                )
            )
        session.commit()
    finally:
        session.close()

    api.login("p_chen")
    first = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1},
        headers={"X-Assignment-Id": "a_chen_review"},
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["total"] == 2
    assert first_body["items"][0]["id"] in {
        "ap_cursor_dev_a",
        "ap_cursor_dev_b",
    }

    cross_assignment = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1, "cursor": first_body["next_cursor"]},
        headers={"X-Assignment-Id": root_assignment},
    )
    assert cross_assignment.status_code == 422
    assert cross_assignment.json()["code"] == "INVALID_CURSOR"

    session = app.state.session_factory()
    try:
        approval = session.get(Approval, "ap_cursor_dev_a")
        assert approval is not None
        approval.revision += 1
        session.commit()
    finally:
        session.close()

    stale_snapshot = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1, "cursor": first_body["next_cursor"]},
        headers={"X-Assignment-Id": "a_chen_review"},
    )
    assert stale_snapshot.status_code == 422
    assert stale_snapshot.json()["code"] == "INVALID_CURSOR"

    branch_page = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1},
        headers={"X-Assignment-Id": branch_assignment},
    )
    assert branch_page.status_code == 200, branch_page.text
    branch_cursor = branch_page.json()["next_cursor"]
    assert branch_cursor

    session = app.state.session_factory()
    try:
        assignment = session.get(Assignment, branch_assignment)
        assert assignment is not None
        assignment.include_descendants = False
        session.commit()
    finally:
        session.close()

    stale_scope = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1, "cursor": branch_cursor},
        headers={"X-Assignment-Id": branch_assignment},
    )
    assert stale_scope.status_code == 422
    assert stale_scope.json()["code"] == "INVALID_CURSOR"

    linked_page = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1},
        headers={"X-Assignment-Id": branch_assignment},
    )
    assert linked_page.status_code == 200, linked_page.text
    linked_cursor = linked_page.json()["next_cursor"]
    assert linked_cursor

    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_sheet")
        assert tool is not None
        tool.name = f"{tool.name}-renamed"
        session.commit()
    finally:
        session.close()
    stale_linked = api.get(
        "/approvals",
        params={"state": "OPEN", "limit": 1, "cursor": linked_cursor},
        headers={"X-Assignment-Id": branch_assignment},
    )
    assert stale_linked.status_code == 422
    assert stale_linked.json()["code"] == "INVALID_CURSOR"


def test_transfer_cursor_is_bound_to_assignment_scope_and_snapshot(api, app):
    base = now_utc()
    session = app.state.session_factory()
    try:
        for index, transfer_id in enumerate(("tr_cursor_a", "tr_cursor_b")):
            session.add(
                Transfer(
                    id=transfer_id,
                    org_id="org_1",
                    tool_id="t_sheet",
                    from_dept_id="dep_dev",
                    to_dept_id="dep_ops",
                    from_maintainer_id="p_lin",
                    to_maintainer_id="p_sun",
                    audience_mode="OWNER_ONLY",
                    audience_department_ids=[],
                    reason="游标快照测试",
                    state="PENDING_CONFIRM",
                    created_by_id="p_wang",
                    revision=1,
                    created_at=base - timedelta(seconds=index),
                )
            )
        session.commit()
    finally:
        session.close()

    api.login("p_zhou")
    first = api.get(
        "/transfers",
        params={"state": "PENDING_CONFIRM", "limit": 1},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["total"] == 2
    assert first_body["next_cursor"]

    session = app.state.session_factory()
    try:
        assignment = session.get(Assignment, "a_zhou_ops")
        assert assignment is not None
        assignment.include_descendants = False
        session.commit()
    finally:
        session.close()
    stale_scope = api.get(
        "/transfers",
        params={
            "state": "PENDING_CONFIRM",
            "limit": 1,
            "cursor": first_body["next_cursor"],
        },
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert stale_scope.status_code == 422
    assert stale_scope.json()["code"] == "INVALID_CURSOR"

    fresh = api.get(
        "/transfers",
        params={"state": "PENDING_CONFIRM", "limit": 1},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert fresh.status_code == 200, fresh.text
    fresh_cursor = fresh.json()["next_cursor"]
    assert fresh_cursor

    session = app.state.session_factory()
    try:
        transfer = session.get(Transfer, "tr_cursor_a")
        assert transfer is not None
        transfer.revision += 1
        transfer.sender_confirmed_at = now_utc()
        session.commit()
    finally:
        session.close()
    stale_snapshot = api.get(
        "/transfers",
        params={
            "state": "PENDING_CONFIRM",
            "limit": 1,
            "cursor": fresh_cursor,
        },
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert stale_snapshot.status_code == 422
    assert stale_snapshot.json()["code"] == "INVALID_CURSOR"

    linked = api.get(
        "/transfers",
        params={"state": "PENDING_CONFIRM", "limit": 1},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert linked.status_code == 200, linked.text
    linked_cursor = linked.json()["next_cursor"]
    assert linked_cursor

    session = app.state.session_factory()
    try:
        tool = session.get(Tool, "t_sheet")
        assert tool is not None
        tool.name = f"{tool.name}-renamed"
        session.commit()
    finally:
        session.close()
    stale_linked = api.get(
        "/transfers",
        params={
            "state": "PENDING_CONFIRM",
            "limit": 1,
            "cursor": linked_cursor,
        },
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert stale_linked.status_code == 422
    assert stale_linked.json()["code"] == "INVALID_CURSOR"

    tree_page = api.get(
        "/transfers",
        params={"state": "PENDING_CONFIRM", "limit": 1},
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert tree_page.status_code == 200, tree_page.text
    tree_cursor = tree_page.json()["next_cursor"]
    assert tree_cursor

    session = app.state.session_factory()
    try:
        department = session.get(Department, "dep_ops")
        assert department is not None
        department.name = f"{department.name}-renamed"
        session.commit()
    finally:
        session.close()
    stale_tree = api.get(
        "/transfers",
        params={
            "state": "PENDING_CONFIRM",
            "limit": 1,
            "cursor": tree_cursor,
        },
        headers={"X-Assignment-Id": "a_zhou_ops"},
    )
    assert stale_tree.status_code == 422
    assert stale_tree.json()["code"] == "INVALID_CURSOR"
