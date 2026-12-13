"""Batch queries used when rendering tool cards and detail pages."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..models import Favorite, Review, ScoreEntry, Tool, UsageFact


def _empty() -> dict:
    return {
        "rating_avg": None,
        "review_count": 0,
        "downloads": 0,
        "downloaders": 0,
        "link_opens": 0,
        "favorites": 0,
    }


def stats_for(db: OrmSession, tool_ids: list[str]) -> dict[str, dict]:
    result: dict[str, dict] = {tool_id: _empty() for tool_id in tool_ids}
    if not tool_ids:
        return result

    reviews = db.execute(
        select(Review.tool_id, func.count(Review.id), func.sum(Review.score))
        .where(Review.tool_id.in_(tool_ids), Review.state == "ACTIVE")
        .group_by(Review.tool_id)
    ).all()
    for tool_id, count, total in reviews:
        bucket = result.setdefault(tool_id, _empty())
        bucket["review_count"] = int(count or 0)
        if count:
            bucket["rating_avg"] = round(float(total or 0) / int(count), 2)

    favorites = db.execute(
        select(Favorite.tool_id, func.count(Favorite.id))
        .where(Favorite.tool_id.in_(tool_ids), Favorite.active.is_(True))
        .group_by(Favorite.tool_id)
    ).all()
    for tool_id, count in favorites:
        result.setdefault(tool_id, _empty())["favorites"] = int(count or 0)

    downloads = db.execute(
        select(
            UsageFact.tool_id,
            func.count(UsageFact.id),
            func.count(func.distinct(UsageFact.person_id)),
        )
        .where(UsageFact.tool_id.in_(tool_ids), UsageFact.type == "DOWNLOAD_COMPLETED")
        .group_by(UsageFact.tool_id)
    ).all()
    for tool_id, count, people in downloads:
        bucket = result.setdefault(tool_id, _empty())
        bucket["downloads"] = int(count or 0)
        bucket["downloaders"] = int(people or 0)

    opens = db.execute(
        select(UsageFact.tool_id, func.count(UsageFact.id))
        .where(UsageFact.tool_id.in_(tool_ids), UsageFact.type == "LINK_OPEN")
        .group_by(UsageFact.tool_id)
    ).all()
    for tool_id, count in opens:
        result.setdefault(tool_id, _empty())["link_opens"] = int(count or 0)

    return result


def scores_for(db: OrmSession, tool_ids: list[str]) -> dict[str, int]:
    if not tool_ids:
        return {}
    rows = db.execute(
        select(ScoreEntry.tool_id, func.sum(ScoreEntry.delta))
        .where(ScoreEntry.tool_id.in_(tool_ids))
        .group_by(ScoreEntry.tool_id)
    ).all()
    return {tool_id: int(total or 0) for tool_id, total in rows}


def rating_exact(db: OrmSession, tool_ids: list[str]) -> dict[str, tuple[int, int]]:
    """Return (count, score sum) so sorting uses the unrounded average."""
    if not tool_ids:
        return {}
    rows = db.execute(
        select(Review.tool_id, func.count(Review.id), func.sum(Review.score))
        .where(Review.tool_id.in_(tool_ids), Review.state == "ACTIVE")
        .group_by(Review.tool_id)
    ).all()
    return {tool_id: (int(count or 0), int(total or 0)) for tool_id, count, total in rows}


def my_favorite_ids(db: OrmSession, person_id: str, tool_ids: list[str]) -> set[str]:
    if not tool_ids:
        return set()
    rows = db.scalars(
        select(Favorite.tool_id).where(
            Favorite.person_id == person_id,
            Favorite.tool_id.in_(tool_ids),
            Favorite.active.is_(True),
        )
    ).all()
    return set(rows)


def my_review(db: OrmSession, person_id: str, tool_id: str):
    return db.scalars(
        select(Review).where(
            Review.person_id == person_id,
            Review.tool_id == tool_id,
            Review.state == "ACTIVE",
        )
    ).first()


def tool_ids_for(db: OrmSession, *, creator_id: str | None = None, maintainer_id: str | None = None):
    stmt = select(Tool.id)
    if creator_id:
        stmt = stmt.where(Tool.creator_id == creator_id)
    if maintainer_id:
        stmt = stmt.where(Tool.maintainer_id == maintainer_id)
    return list(db.scalars(stmt).all())
