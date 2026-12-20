"""Batch queries used when rendering tool cards and detail pages."""

from __future__ import annotations

from sqlalchemy import case, func, select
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


def stats_for(
    db: OrmSession,
    tool_ids: list[str],
    *,
    fields: set[str] | None = None,
) -> dict[str, dict]:
    result: dict[str, dict] = {tool_id: _empty() for tool_id in tool_ids}
    if not tool_ids:
        return result
    requested = fields or {"reviews", "favorites", "downloads", "link_opens"}

    if "reviews" in requested:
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

    if "favorites" in requested:
        favorites = db.execute(
            select(Favorite.tool_id, func.count(Favorite.id))
            .where(Favorite.tool_id.in_(tool_ids), Favorite.active.is_(True))
            .group_by(Favorite.tool_id)
        ).all()
        for tool_id, count in favorites:
            result.setdefault(tool_id, _empty())["favorites"] = int(count or 0)

    if "downloads" in requested or "link_opens" in requested:
        usage_rows = db.execute(
            select(
                UsageFact.tool_id,
                func.coalesce(
                    func.sum(
                        case(
                            (UsageFact.type == "DOWNLOAD_COMPLETED", 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.count(
                    func.distinct(
                        case(
                            (
                                UsageFact.type == "DOWNLOAD_COMPLETED",
                                UsageFact.person_id,
                            ),
                            else_=None,
                        )
                    )
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (UsageFact.type == "LINK_OPEN", 1),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
            .where(
                UsageFact.tool_id.in_(tool_ids),
                UsageFact.type.in_(("DOWNLOAD_COMPLETED", "LINK_OPEN")),
            )
            .group_by(UsageFact.tool_id)
        ).all()
        for tool_id, downloads, people, link_opens in usage_rows:
            bucket = result.setdefault(tool_id, _empty())
            if "downloads" in requested:
                bucket["downloads"] = int(downloads or 0)
                bucket["downloaders"] = int(people or 0)
            if "link_opens" in requested:
                bucket["link_opens"] = int(link_opens or 0)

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


def stats_and_favorites_for(
    db: OrmSession,
    tool_ids: list[str],
    viewer_id: str,
) -> tuple[dict[str, dict], set[str]]:
    result = stats_for(
        db,
        tool_ids,
        fields={"reviews", "downloads", "link_opens"},
    )
    if not tool_ids:
        return result, set()
    rows = db.execute(
        select(
            Favorite.tool_id,
            func.count(Favorite.id),
            func.max(
                case((Favorite.person_id == viewer_id, 1), else_=0)
            ),
        )
        .where(
            Favorite.tool_id.in_(tool_ids),
            Favorite.active.is_(True),
        )
        .group_by(Favorite.tool_id)
    ).all()
    mine: set[str] = set()
    for tool_id, count, is_mine in rows:
        result.setdefault(tool_id, _empty())["favorites"] = int(count or 0)
        if is_mine:
            mine.add(tool_id)
    return result, mine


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
