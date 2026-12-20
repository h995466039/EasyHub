"""Tool marketplace, detail, versions, favorites, reviews and link opens."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_settings
from ..errors import conflict, forbidden, invalid, not_found
from ..ids import new_id
from ..models import (
    Domain,
    Favorite,
    Person,
    Review,
    ReviewRevision,
    Tool,
    ToolVersion,
    UsageFact,
)
from ..schemas import ReviewUpsert, VersionRef
from ..serializers import (
    person_map,
    review_payload,
    tool_cards,
    tool_detail,
    version_payload,
)
from ..services import access, catalog, pagination, score, toolstats
from ..services.cache import cache_get, cache_set
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, if_none_match_star, require_if_match
from ..services.validation import normalize_key, semver_key
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/tools", tags=["tools"])

SORTS = {"score", "downloads", "rating", "favorites", "updated_at"}


def _load_tool(db: OrmSession, tool_id: str) -> Tool:
    tool = db.get(Tool, tool_id)
    if tool is None:
        raise not_found()
    return tool


def _require_visible(
    db: OrmSession, tool: Tool, person: Person, department
) -> None:
    if tool.org_id != person.org_id or not access.tool_visible(db, tool, person, department):
        raise not_found()


def _require_reviewable(tool: Tool, person: Person) -> None:
    if access.is_tool_owner(tool, person):
        raise forbidden("作者和当前维护人不能评价或收藏自己的工具。", "SELF_ACTION_FORBIDDEN")


def _require_favoritable(tool: Tool, person: Person) -> None:
    if access.is_tool_owner(tool, person):
        raise forbidden("作者和当前维护人不能收藏自己的工具。", "SELF_ACTION_FORBIDDEN")


def _rating(db: OrmSession, tool_id: str) -> tuple[int, float | None]:
    count, total = toolstats.rating_exact(db, [tool_id]).get(tool_id, (0, 0))
    return count, (round(total / count, 2) if count else None)


@router.get("")
def list_tools(
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    q: str | None = None,
    kind: str | None = None,
    domain_id: str | None = None,
    owner_dept_id: str | None = None,
    sort: str = "score",
    author_id: str | None = None,
    tag: str | None = None,
    min_rating: float | None = Query(None, ge=0, le=5),
    limited_only: bool = False,
    include_facets: bool = False,
    cursor: str | None = None,
    limit: int | None = None,
):
    if sort not in SORTS:
        raise invalid("不支持的排序方式。", [{"path": "sort", "message": "请选择已定义的排序值"}])
    cache_key = (
        "tools",
        person.id,
        q,
        kind,
        domain_id,
        owner_dept_id,
        sort,
        author_id,
        tag,
        min_rating,
        limited_only,
        include_facets,
        cursor,
        limit,
    )
    cached_payload = cache_get(request.app, cache_key)
    if cached_payload is not None:
        return cached_payload
    department = access.primary_department(db, person)
    tools = catalog.visible_listed(db, person, department)
    creators = catalog.creators(db, tools)
    all_ids = [row.id for row in tools]
    stats = toolstats.stats_for(db, all_ids)
    scores = toolstats.scores_for(db, all_ids)

    terms = [normalize_key(part) for part in (q or "").split() if part.strip()]

    def matches(tool: Tool, *, apply_tag: bool) -> bool:
        if kind and tool.kind != kind:
            return False
        if owner_dept_id and tool.owner_dept_id != owner_dept_id:
            return False
        if author_id and tool.creator_id != author_id:
            return False
        if limited_only and tool.audience_mode == "ORG":
            return False
        if terms:
            creator = creators.get(tool.creator_id)
            haystack = " ".join(
                [
                    tool.name,
                    tool.summary,
                    tool.instructions,
                    creator.display_name if creator else "",
                    " ".join(tool.tags or []),
                ]
            ).casefold()
            if not all(term in haystack for term in terms):
                return False
        if apply_tag and tag and not any(
            normalize_key(item) == normalize_key(tag) for item in (tool.tags or [])
        ):
            return False
        if min_rating is not None:
            bucket = stats.get(tool.id, {})
            value = bucket.get("rating_avg")
            if value is None or value < min_rating:
                return False
        return True

    def apply_domain(rows: list[Tool], value: str | None) -> list[Tool]:
        if not value:
            return rows
        return [row for row in rows if row.domain_id == value]

    filtered_no_domain = [row for row in tools if matches(row, apply_tag=True)]
    filtered = apply_domain(filtered_no_domain, domain_id)
    filtered_no_tag = apply_domain(
        [row for row in tools if matches(row, apply_tag=False)], domain_id
    )

    if sort == "score":
        filtered.sort(key=lambda row: (-scores.get(row.id, 0), row.id))
    elif sort == "downloads":
        filtered.sort(key=lambda row: (-stats.get(row.id, {}).get("downloads", 0), row.id))
    elif sort == "rating":
        exact = toolstats.rating_exact(db, [row.id for row in filtered])

        def rating_key(row: Tool) -> tuple[float, str]:
            count, total = exact.get(row.id, (0, 0))
            return (-(total / count) if count else 10_000.0, row.id)

        filtered.sort(key=rating_key)
    elif sort == "favorites":
        filtered.sort(key=lambda row: (-stats.get(row.id, {}).get("favorites", 0), row.id))
    else:
        filtered.sort(key=lambda row: (-row.updated_at.timestamp(), row.id))

    fp = pagination.fingerprint(
        kind="tools",
        person=person.id,
        q=q,
        kind_filter=kind,
        domain_id=domain_id,
        owner_dept_id=owner_dept_id,
        sort=sort,
        author_id=author_id,
        tag=tag,
        min_rating=min_rating,
        limited_only=limited_only,
    )
    window, next_cursor = pagination.paginate(filtered, cursor, fp, limit)
    cards = tool_cards(db, window, person, settings.time_zone, department)
    payload = pagination.page_response(cards, next_cursor, total=len(filtered))

    if include_facets:
        domain_counts = Counter(
            row.domain_id for row in filtered_no_domain if row.domain_id
        )
        domains = {
            row.id: row
            for row in db.scalars(
                select(Domain).where(Domain.id.in_(list(domain_counts.keys())))
            ).all()
        }
        tag_counts: Counter[str] = Counter()
        for row in filtered_no_tag:
            for item in row.tags or []:
                tag_counts[item] += 1
        payload["facets"] = {
            "domains": [
                {
                    "id": domain_id_value,
                    "display_name": domains[domain_id_value].display_name,
                    "count": count,
                }
                for domain_id_value, count in sorted(
                    domain_counts.items(), key=lambda item: (-item[1], item[0])
                )
                if domain_id_value in domains
            ],
            "tags": [
                {"name": name, "count": count}
                for name, count in sorted(
                    tag_counts.items(), key=lambda item: (-item[1], item[0])
                )[:20]
            ],
        }
    cache_set(request.app, cache_key, payload, settings.cache_ttl_seconds)
    return payload


@router.get("/{tool_id}")
def get_tool(
    tool_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = _load_tool(db, tool_id)
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    cache_key = ("tool_detail", person.id, tool.id)
    payload = cache_get(request.app, cache_key)
    if payload is None:
        payload = tool_detail(db, tool, person, settings.time_zone, department)
        cache_set(request.app, cache_key, payload, settings.cache_ttl_seconds)
    response.headers["ETag"] = etag(tool.revision)
    response.headers["Cache-Control"] = "no-store"
    return payload


@router.get("/{tool_id}/versions")
def list_versions(
    tool_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = _load_tool(db, tool_id)
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    versions = list(
        db.scalars(
            select(ToolVersion).where(
                ToolVersion.tool_id == tool.id,
                ToolVersion.state == "APPROVED",
            )
        ).all()
    )
    visible = [
        version
        for version in versions
        if access.version_visible(db, tool, version, person, department)
    ]
    visible.sort(key=lambda version: semver_key(version.semver or "0.0.0"), reverse=True)
    return {
        "items": [
            version_payload(db, tool, version, person, settings.time_zone)
            for version in visible
        ],
        "next_cursor": None,
        "total": len(visible),
    }


@router.get("/{tool_id}/reviews")
def list_reviews(
    tool_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
    cursor: str | None = None,
    limit: int | None = 20,
):
    tool = _load_tool(db, tool_id)
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    rows = list(
        db.scalars(
            select(Review)
            .where(Review.tool_id == tool.id, Review.state == "ACTIVE")
            .order_by(Review.updated_at.desc(), Review.id.desc())
        ).all()
    )
    fp = pagination.fingerprint(kind="tool.reviews", tool=tool.id, person=person.id)
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    count, average = _rating(db, tool.id)
    latest = db.scalars(
        select(Review)
        .where(Review.tool_id == tool.id, Review.person_id == person.id)
        .order_by(Review.revision.desc(), Review.id.desc())
    ).first()
    mine = latest if latest is not None and latest.state == "ACTIVE" else None
    authors = person_map(db, {row.person_id for row in window})
    return {
        "items": [
            review_payload(db, row, settings.time_zone, authors.get(row.person_id))
            for row in window
        ],
        "next_cursor": next_cursor,
        "total": count,
        "rating_avg": average,
        "my_review": review_payload(db, mine, settings.time_zone) if mine else None,
        "my_review_state": latest.state if latest is not None else "NONE",
        "my_review_etag": f'"{latest.revision}"' if latest is not None else None,
    }


@router.put("/{tool_id}/favorite")
def add_favorite(
    tool_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    tool = _load_tool(db, tool_id)
    tool = lock_row(db, Tool, tool.id) or tool
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    _require_favoritable(tool, person)
    now = now_utc()
    favorite = db.scalars(
        select(Favorite).where(
            Favorite.tool_id == tool.id, Favorite.person_id == person.id
        )
    ).first()
    transitioned = False
    if favorite is None:
        favorite = Favorite(
            org_id=tool.org_id,
            tool_id=tool.id,
            person_id=person.id,
            active=True,
            saved_at=now,
        )
        db.add(favorite)
        transitioned = True
    elif not favorite.active:
        favorite.active = True
        favorite.saved_at = now
        favorite.revision += 1
        transitioned = True
    if transitioned:
        score.award(
            db,
            tool=tool,
            reason="FAVORITE",
            cause_id=f"favorite:{tool.id}:{person.id}",
            occurred_at=now,
        )
    db.commit()
    count = int(
        db.scalar(
            select(func.count(Favorite.id)).where(
                Favorite.tool_id == tool.id, Favorite.active.is_(True)
            )
        )
        or 0
    )
    return {"my_favorite": True, "favorites": count}


@router.delete("/{tool_id}/favorite")
def remove_favorite(
    tool_id: str,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
):
    tool = _load_tool(db, tool_id)
    tool = lock_row(db, Tool, tool.id) or tool
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    _require_favoritable(tool, person)
    now = now_utc()
    favorite = db.scalars(
        select(Favorite).where(
            Favorite.tool_id == tool.id, Favorite.person_id == person.id
        )
    ).first()
    if favorite is not None and favorite.active:
        favorite.active = False
        favorite.revision += 1
        original = score.open_entry(
            db,
            tool_id=tool.id,
            reason="FAVORITE",
            cause_id=f"favorite:{tool.id}:{person.id}",
        )
        if original is not None:
            score.reverse(db, original=original, occurred_at=now)
    db.commit()
    count = int(
        db.scalar(
            select(func.count(Favorite.id)).where(
                Favorite.tool_id == tool.id, Favorite.active.is_(True)
            )
        )
        or 0
    )
    return {"my_favorite": False, "favorites": count}


@router.put("/{tool_id}/reviews/me")
def upsert_review(
    tool_id: str,
    payload: ReviewUpsert,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = _load_tool(db, tool_id)
    tool = lock_row(db, Tool, tool.id) or tool
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    _require_reviewable(tool, person)
    if not payload.text.strip() and payload.score < 1:
        raise invalid("评分需为 1 至 5 星。")
    version = db.get(ToolVersion, payload.version_id)
    if (
        version is None
        or version.tool_id != tool.id
        or version.state != "APPROVED"
    ):
        raise invalid("请选择该工具已批准的版本。", [{"path": "version_id", "message": "版本不可用"}])
    if not access.version_visible(db, tool, version, person, department):
        raise not_found("该版本不在你的访问范围内。")

    review = db.scalars(
        select(Review).where(Review.tool_id == tool.id, Review.person_id == person.id)
    ).first()
    now = now_utc()
    if review is None:
        if request.headers.get("If-Match"):
            raise invalid("新建评价不需要 If-Match。")
        review = Review(
            org_id=tool.org_id,
            tool_id=tool.id,
            person_id=person.id,
            version_id=version.id,
            score=payload.score,
            text=payload.text.strip(),
            state="ACTIVE",
        )
        db.add(review)
        db.flush()
    else:
        if if_none_match_star(request):
            raise conflict("REVIEW_EXISTS", "你已评价过该工具，请修改现有评价。")
        require_if_match(request, review.revision)
        review.version_id = version.id
        review.score = payload.score
        review.text = payload.text.strip()
        review.state = "ACTIVE"
        review.revision += 1

    positive = review.score >= 4
    previous_positive = False
    if review.revision > 1:
        previous = db.scalars(
            select(ReviewRevision)
            .where(ReviewRevision.review_id == review.id)
            .order_by(ReviewRevision.created_at.desc(), ReviewRevision.id.desc())
        ).first()
        if previous is not None:
            previous_positive = previous.state == "ACTIVE" and previous.score >= 4

    db.add(
        ReviewRevision(
            review_id=review.id,
            score=review.score,
            text=review.text,
            state=review.state,
            version_id=review.version_id,
            actor_id=person.id,
        )
    )
    cause = f"review:{tool.id}:{person.id}"
    if positive and not previous_positive:
        score.award(
            db,
            tool=tool,
            reason="POSITIVE_REVIEW",
            cause_id=cause,
            occurred_at=now,
        )
    elif previous_positive and not positive:
        original = score.open_entry(
            db, tool_id=tool.id, reason="POSITIVE_REVIEW", cause_id=cause
        )
        if original is not None:
            score.reverse(db, original=original, occurred_at=now)
    if review.revision == 1:
        notify(
            db,
            person_id=tool.creator_id,
            org_id=tool.org_id,
            type="review.received",
            text=f"{person.display_name}评价了你的「{tool.name}」",
            target_id=tool.id,
        )
    tool.updated_at = now
    db.commit()
    response.headers["ETag"] = etag(review.revision)
    count, average = _rating(db, tool.id)
    return {
        "my_review": review_payload(db, review, settings.time_zone),
        "my_review_state": "ACTIVE",
        "my_review_etag": etag(review.revision),
        "review_count": count,
        "rating_avg": average,
    }


@router.delete("/{tool_id}/reviews/me")
def delete_review(
    tool_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = _load_tool(db, tool_id)
    tool = lock_row(db, Tool, tool.id) or tool
    review = db.scalars(
        select(Review).where(
            Review.tool_id == tool.id,
            Review.person_id == person.id,
            Review.state == "ACTIVE",
        )
    ).first()
    if review is None:
        raise not_found("你还没有对该工具的有效评价。")
    require_if_match(request, review.revision)
    now = now_utc()
    was_positive = review.score >= 4
    review.state = "RETRACTED"
    review.revision += 1
    db.add(
        ReviewRevision(
            review_id=review.id,
            score=review.score,
            text=review.text,
            state="RETRACTED",
            version_id=review.version_id,
            actor_id=person.id,
        )
    )
    if was_positive:
        original = score.open_entry(
            db,
            tool_id=tool.id,
            reason="POSITIVE_REVIEW",
            cause_id=f"review:{tool.id}:{person.id}",
        )
        if original is not None:
            score.reverse(db, original=original, occurred_at=now)
    db.commit()
    count, average = _rating(db, tool.id)
    return {
        "my_review": None,
        "my_review_state": "RETRACTED",
        "my_review_etag": etag(review.revision),
        "review_count": count,
        "rating_avg": average,
    }


@router.post("/{tool_id}/link-opens")
def open_link(
    tool_id: str,
    payload: VersionRef,
    db: OrmSession = Depends(get_db),
    person: Person = Depends(get_current_person),
    settings: Settings = Depends(get_settings),
):
    tool = _load_tool(db, tool_id)
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    version = db.get(ToolVersion, payload.version_id)
    if version is None or version.tool_id != tool.id:
        raise not_found()
    if not access.version_visible(db, tool, version, person, department):
        raise not_found()
    if version.source_type != "URL" or not version.https_url:
        raise conflict("NOT_A_LINK", "该版本是文件资源，不提供外链访问。")
    now = now_utc()
    fact = UsageFact(
        org_id=tool.org_id,
        type="LINK_OPEN",
        tool_id=tool.id,
        version_id=version.id,
        person_id=person.id,
        channel="WEB",
        occurred_at=now,
        provider_dept_id=score.owner_at(db, tool, now),
        consumer_dept_id=department.id if department else None,
        source_ref=new_id("lo"),
    )
    db.add(fact)
    db.commit()
    return {
        "https_url": version.https_url,
        "opened_at": iso(now, settings.time_zone),
        "link_open_id": fact.id,
    }
