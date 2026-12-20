"""RA-04 personal ledger must not reveal tools no longer visible."""

from __future__ import annotations

from app.models import Membership


def test_contributions_hide_tool_identity_after_visibility_is_lost(api, app):
    api.login("p_zhou")
    visible = api.get("/me/contributions", params={"tool_id": "t_excel"})
    assert visible.status_code == 200, visible.text
    visible_body = visible.json()
    assert visible_body["items"], visible_body
    assert visible_body["total"] == len(visible_body["items"])
    assert visible_body["value"] == visible_body["net"]
    assert visible_body["value"] == sum(
        int(row["delta"]) for row in visible_body["items"]
    )
    assert visible_body["scope"] == "self_ledger"
    assert visible_body["rule_version"] == "v1"
    assert visible_body["breakdown"] == {
        reason: sum(
            int(row["delta"])
            for row in visible_body["items"]
            if row["reason"] == reason
        )
        for reason in {row["reason"] for row in visible_body["items"]}
    }
    assert all(
        row["tool_id"] == "t_excel"
        and row["tool"] == {"id": "t_excel", "name": "Excel 批量处理"}
        for row in visible_body["items"]
    )
    assert any(row["reason"] == "FIRST_LISTED" for row in visible_body["items"])

    session = app.state.session_factory()
    try:
        membership = (
            session.query(Membership)
            .filter(
                Membership.person_id == "p_zhou",
                Membership.is_primary.is_(True),
                Membership.valid_to.is_(None),
            )
            .one()
        )
        assert membership.department_id == "dep_ops"
        membership.department_id = "dep_fin"
        session.commit()
    finally:
        session.close()

    hidden = api.get("/me/contributions")
    assert hidden.status_code == 200, hidden.text
    hidden_body = hidden.json()
    wrapped = next(
        row for row in hidden_body["items"] if row["id"] in {
            item["id"] for item in visible_body["items"]
        }
    )
    assert wrapped == {
        "id": wrapped["id"],
        "reason": "FIRST_LISTED",
        "delta": 20,
        "occurred_at": wrapped["occurred_at"],
        "rule_version": "v1",
        "reversal_of": None,
    }
    assert all(
        set(row) == {
            "id",
            "reason",
            "delta",
            "occurred_at",
            "rule_version",
            "reversal_of",
        }
        for row in hidden_body["items"]
    )
    assert hidden_body["total"] == len(hidden_body["items"])
    assert hidden_body["value"] == hidden_body["net"] == 20
    assert hidden_body["breakdown"] == {"FIRST_LISTED": 20}
    assert hidden_body["scope"] == "self_ledger"
    assert hidden_body["rule_version"] == "v1"
    rendered = hidden.text
    assert "t_excel" not in rendered
    assert "Excel 批量处理" not in rendered
    for row in hidden_body["items"]:
        assert "tool_id" not in row
        assert "tool" not in row

    filtered = api.get("/me/contributions", params={"tool_id": "t_excel"})
    assert filtered.status_code == 200, filtered.text
    filtered_body = filtered.json()
    assert filtered_body["value"] == 20
    assert all("tool_id" not in row and "tool" not in row for row in filtered_body["items"])
