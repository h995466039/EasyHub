"""Score ledger.

Every entry references one cause (``cause_id``), one beneficiary, one tool and
one department snapshot. Ledger rows are append-only: reversals are new rows
pointing at the original entry. Dedupe guards make retries harmless.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session as OrmSession

from ..constants import SCORE_RULE_V1
from ..ids import new_id
from ..models import OwnershipHistory, ScoreCause, ScoreEntry, Tool
from ..timeutil import now_utc

RULE_DELTAS: dict[str, int] = {item["reason"]: item["delta"] for item in SCORE_RULE_V1["items"]}

CAUSE_KEYS = ("org_id", "tool_id", "reason", "cause_id")


def _dialect(db: OrmSession) -> str:
    bind = db.get_bind()
    return bind.dialect.name if bind is not None else "sqlite"


def _claim_cause(
    db: OrmSession, *, org_id: str, tool_id: str, reason: str, cause_id: str
) -> bool:
    """Atomically open a score cause; return False if it is already open.

    A reversed cause can be reopened (re-favorite / review recovers its
    threshold). The conditional UPDATE ensures only one concurrent re-award
    wins.
    """
    values = {
        "id": new_id("scc"),
        "org_id": org_id,
        "tool_id": tool_id,
        "reason": reason,
        "cause_id": cause_id,
        "state": "OPEN",
    }
    dialect = _dialect(db)
    if dialect in {"sqlite", "postgresql", "mysql"}:
        if dialect == "mysql":
            stmt = mysql_insert(ScoreCause).values(**values)
            stmt = stmt.on_duplicate_key_update(state=ScoreCause.state)
        else:
            insert_factory = pg_insert if dialect == "postgresql" else sqlite_insert
            stmt = insert_factory(ScoreCause).values(**values).on_conflict_do_nothing(
                index_elements=list(CAUSE_KEYS)
            )
        result = db.execute(stmt)
        if result.rowcount:
            return True
        reopened = db.execute(
            update(ScoreCause)
            .where(
                ScoreCause.org_id == org_id,
                ScoreCause.tool_id == tool_id,
                ScoreCause.reason == reason,
                ScoreCause.cause_id == cause_id,
                ScoreCause.state == "REVERSED",
            )
            .values(state="OPEN", updated_at=now_utc())
        )
        return bool(reopened.rowcount)

    existing = db.scalars(
        select(ScoreCause).where(
            ScoreCause.org_id == org_id,
            ScoreCause.tool_id == tool_id,
            ScoreCause.reason == reason,
            ScoreCause.cause_id == cause_id,
        )
    ).first()
    if existing is None:
        db.add(ScoreCause(**{**values, "state": "OPEN"}))
        db.flush()
        return True
    if existing.state == "REVERSED":
        existing.state = "OPEN"
        existing.updated_at = now_utc()
        db.flush()
        return True
    return False


def _close_cause(
    db: OrmSession, *, org_id: str, tool_id: str, reason: str, cause_id: str
) -> bool:
    """Atomically close an open cause; False if it is already closed/missing."""
    dialect = _dialect(db)
    if dialect in {"sqlite", "postgresql", "mysql"}:
        result = db.execute(
            update(ScoreCause)
            .where(
                ScoreCause.org_id == org_id,
                ScoreCause.tool_id == tool_id,
                ScoreCause.reason == reason,
                ScoreCause.cause_id == cause_id,
                ScoreCause.state == "OPEN",
            )
            .values(state="REVERSED", updated_at=now_utc())
        )
        return bool(result.rowcount)
    existing = db.scalars(
        select(ScoreCause).where(
            ScoreCause.org_id == org_id,
            ScoreCause.tool_id == tool_id,
            ScoreCause.reason == reason,
            ScoreCause.cause_id == cause_id,
            ScoreCause.state == "OPEN",
        )
    ).first()
    if existing is None:
        return False
    existing.state = "REVERSED"
    existing.updated_at = now_utc()
    db.flush()
    return True


def owner_at(db: OrmSession, tool: Tool, moment: datetime) -> str:
    row = db.scalars(
        select(OwnershipHistory)
        .where(
            OwnershipHistory.tool_id == tool.id,
            OwnershipHistory.valid_from <= moment,
            or_(OwnershipHistory.valid_to.is_(None), OwnershipHistory.valid_to > moment),
        )
        .order_by(OwnershipHistory.valid_from.desc())
    ).first()
    return row.owner_dept_id if row else tool.owner_dept_id


def maintainer_at(db: OrmSession, tool: Tool, moment: datetime) -> str:
    row = db.scalars(
        select(OwnershipHistory)
        .where(
            OwnershipHistory.tool_id == tool.id,
            OwnershipHistory.valid_from <= moment,
            or_(OwnershipHistory.valid_to.is_(None), OwnershipHistory.valid_to > moment),
        )
        .order_by(OwnershipHistory.valid_from.desc())
    ).first()
    return row.maintainer_id if row else tool.maintainer_id


def record_ownership(
    db: OrmSession,
    tool: Tool,
    *,
    owner_dept_id: str,
    maintainer_id: str,
    effective_at: datetime | None = None,
) -> OwnershipHistory:
    moment = effective_at or now_utc()
    open_rows = db.scalars(
        select(OwnershipHistory).where(
            OwnershipHistory.tool_id == tool.id,
            OwnershipHistory.valid_to.is_(None),
        )
    ).all()
    for row in open_rows:
        if row.valid_from < moment:
            row.valid_to = moment
    if open_rows and any(row.valid_from == moment for row in open_rows):
        # Same timestamp: update the row that was just closed instead of
        # stacking two open-ended records.
        for row in open_rows:
            if row.valid_from == moment:
                row.valid_to = None
                row.owner_dept_id = owner_dept_id
                row.maintainer_id = maintainer_id
                return row
    row = OwnershipHistory(
        id=new_id("oh"),
        tool_id=tool.id,
        owner_dept_id=owner_dept_id,
        maintainer_id=maintainer_id,
        valid_from=moment,
    )
    db.add(row)
    return row


def is_author_or_maintainer(db: OrmSession, tool: Tool, person_id: str, moment: datetime) -> bool:
    return person_id == tool.creator_id or person_id == maintainer_at(db, tool, moment)


def open_entry(
    db: OrmSession, *, tool_id: str, reason: str, cause_id: str
) -> ScoreEntry | None:
    """Return the latest positive entry for this cause that has no reversal."""
    rows = db.scalars(
        select(ScoreEntry)
        .where(
            ScoreEntry.tool_id == tool_id,
            ScoreEntry.reason == reason,
            ScoreEntry.cause_id == cause_id,
            ScoreEntry.delta > 0,
            ScoreEntry.reversal_of.is_(None),
        )
        .order_by(ScoreEntry.created_at.desc())
    ).all()
    for row in rows:
        reversed_row = db.scalars(
            select(ScoreEntry).where(ScoreEntry.reversal_of == row.id)
        ).first()
        if reversed_row is None:
            return row
    return None


def award(
    db: OrmSession,
    *,
    tool: Tool,
    reason: str,
    cause_id: str,
    occurred_at: datetime,
    person_id: str | None = None,
    department_id: str | None = None,
    rule_version: str = "v1",
    delta: int | None = None,
    department_path_ids: list[str] | None = None,
) -> ScoreEntry | None:
    """Append a positive score entry unless an unreversed cause exists."""
    beneficiary = person_id or tool.creator_id
    dept = department_id or owner_at(db, tool, occurred_at)
    if not _claim_cause(
        db,
        org_id=tool.org_id,
        tool_id=tool.id,
        reason=reason,
        cause_id=cause_id,
    ):
        return None
    row = ScoreEntry(
        id=new_id("sc"),
        org_id=tool.org_id,
        person_id=beneficiary,
        tool_id=tool.id,
        department_id=dept,
        reason=reason,
        delta=RULE_DELTAS[reason] if delta is None else delta,
        rule_version=rule_version,
        cause_id=cause_id,
        occurred_at=occurred_at,
    )
    if hasattr(ScoreEntry, "department_path_ids"):
        if department_path_ids is None:
            from ..models import Department

            department = db.get(Department, dept)
            department_path_ids = list(department.path_ids or []) if department is not None else []
        row.department_path_ids = list(department_path_ids or [])
    db.add(row)
    return row


def reverse(db: OrmSession, *, original: ScoreEntry, occurred_at: datetime) -> ScoreEntry | None:
    existing = db.scalars(
        select(ScoreEntry).where(ScoreEntry.reversal_of == original.id)
    ).first()
    if existing is not None:
        return None
    if not _close_cause(
        db,
        org_id=original.org_id,
        tool_id=original.tool_id,
        reason=original.reason,
        cause_id=original.cause_id,
    ):
        return None
    row = ScoreEntry(
        id=new_id("sc"),
        org_id=original.org_id,
        person_id=original.person_id,
        tool_id=original.tool_id,
        department_id=original.department_id,
        reason=original.reason,
        delta=-original.delta,
        rule_version=original.rule_version,
        cause_id=original.cause_id,
        reversal_of=original.id,
        occurred_at=occurred_at,
    )
    if hasattr(ScoreEntry, "department_path_ids"):
        row.department_path_ids = list(
            getattr(original, "department_path_ids", None) or []
        )
    db.add(row)
    return row


def net_for_tool(db: OrmSession, tool_id: str) -> int:
    from sqlalchemy import func

    return int(
        db.scalar(select(func.coalesce(func.sum(ScoreEntry.delta), 0)).where(ScoreEntry.tool_id == tool_id))
        or 0
    )


def entries_for(db: OrmSession, person_id: str):
    return db.scalars(
        select(ScoreEntry)
        .where(ScoreEntry.person_id == person_id)
        .order_by(ScoreEntry.occurred_at.desc(), ScoreEntry.id.desc())
    ).all()
