"""Tool marketplace, detail, versions, favorites, reviews and link opens."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession

from ..config import Settings
from ..deps import get_current_person, get_db, get_optional_person, get_settings
from ..errors import conflict, forbidden, invalid, not_found, unauthenticated
from ..ids import new_id
from ..models import (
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
from ..services import access, catalog, metrics_scope, orgtree, pagination, score, toolstats
from ..services.catalog_query import facets_for, query_tools
from ..services.cache import cache_cleanup, cache_get, cache_set
from ..services.locking import lock_row
from ..services.notify import notify
from ..services.preconditions import etag, if_none_match_star, require_if_match
from ..services.validation import semver_key
from ..security import application_key_from_headers
from ..timeutil import iso, now_utc

router = APIRouter(prefix="/tools", tags=["tools"])

SORTS = {"score", "downloads", "rating", "favorites", "updated_at"}


def _load_tool(db: OrmSession, tool_id: str) -> Tool:
    tool = db.get(Tool, tool_id)
    if tool is None:
        raise not_found()
    return tool


def _require_visible(
    db: OrmSession,
    tool: Tool,
    person: Person,
    department,
    departments=None,
) -> None:
    if tool.org_id != person.org_id or not access.tool_visible(
        db, tool, person, department, departments
    ):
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
@cache_cleanup
def list_tools(
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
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
    if application_key_from_headers(request.headers):
        from .applications import _app_key, app_list_tools

        app = _app_key(request, db, settings)
        return app_list_tools(
            app.id,
            request,
            db,
            settings,
            q=q,
            kind=kind,
            owner_dept_id=owner_dept_id,
            domain_id=domain_id,
            author_id=author_id,
            tag=tag,
            min_rating=min_rating,
            limited_only=limited_only,
            sort=sort,
            cursor=cursor,
            limit=limit,
            include_facets=include_facets,
        )
    if person is None:
        raise unauthenticated()
    if sort not in SORTS:
        raise invalid(
            "不支持的排序方式。",
            [{"path": "sort", "message": "请选择已定义的排序值"}],
        )
    all_departments = orgtree.all_departments(db, person.org_id)
    department = access.primary_department(
        db, person, departments=all_departments
    )
    # Writes bump the shared cache epoch in middleware.  Keeping the key
    # independent of the full catalog snapshot lets cached reads return before
    # loading every authorized tool; a 10k-tool catalog otherwise turns each
    # cache hit into a full-table Python scan.
    cache_key = (
        "tools",
        person.id,
        department.id if department else None,
        db.info.get("audience_inheritance_policy", "strict"),
        settings.file_check_level,
        settings.file_check_policy_revision,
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
    visible = catalog.visible_listed(
        db,
        person,
        department,
        departments=all_departments,
    )
    filtered_page, filtered_total = query_tools(
        db,
        visible,
        person=person,
        q=q,
        kind=kind,
        domain_id=domain_id,
        owner_dept_id=owner_dept_id,
        author_id=author_id,
        tag=tag,
        min_rating=min_rating,
        limited_only=limited_only,
        sort=sort,
        cursor=cursor,
        limit=limit,
        fingerprint_kind="tools",
    )
    cards = tool_cards(
        db,
        filtered_page[0],
        person,
        settings.time_zone,
        department,
        settings=settings,
        all_departments=all_departments,
        include_org_department_lists=False,
    )
    payload = pagination.page_response(cards, filtered_page[1], total=filtered_total)
    if include_facets:
        payload["facets"] = facets_for(
            db,
            visible,
            q=q,
            kind=kind,
            domain_id=domain_id,
            owner_dept_id=owner_dept_id,
            author_id=author_id,
            tag=tag,
            min_rating=min_rating,
            limited_only=limited_only,
        )
    cache_set(request.app, cache_key, payload, settings.cache_ttl_seconds)
    return payload


@router.get("/{tool_id}")
@cache_cleanup
def get_tool(
    tool_id: str,
    request: Request,
    response: Response,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    if application_key_from_headers(request.headers):
        from .applications import _app_key, app_tool_detail

        app = _app_key(request, db, settings)
        payload = app_tool_detail(
            app.id, tool_id, request, db, settings
        )
        tool = db.get(Tool, tool_id)
        if tool is not None:
            response.headers["ETag"] = etag(tool.revision)
        response.headers["Cache-Control"] = "no-store"
        return payload
    if person is None:
        raise unauthenticated()
    tool = _load_tool(db, tool_id)
    all_departments = orgtree.all_departments(db, person.org_id)
    department = access.primary_department(
        db, person, departments=all_departments
    )
    _require_visible(db, tool, person, department, all_departments)
    cache_key = (
        "tool_detail",
        person.id,
        department.id if department else None,
        tool.id,
        tool.revision,
        db.info.get("audience_inheritance_policy", "strict"),
        settings.file_check_level,
        settings.file_check_policy_revision,
    )
    payload = cache_get(request.app, cache_key)
    if payload is None:
        payload = tool_detail(
            db,
            tool,
            person,
            settings.time_zone,
            department,
            settings=settings,
            all_departments=all_departments,
        )
        cache_set(request.app, cache_key, payload, settings.cache_ttl_seconds)
    response.headers["ETag"] = etag(tool.revision)
    response.headers["Cache-Control"] = "no-store"
    return payload


@router.get("/{tool_id}/versions")
def list_versions(
    tool_id: str,
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    if application_key_from_headers(request.headers):
        from .applications import _app_key, app_tool_versions

        app = _app_key(request, db, settings)
        return app_tool_versions(app.id, tool_id, request, db, settings)
    if person is None:
        raise unauthenticated()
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
            version_payload(
                db,
                tool,
                version,
                person,
                settings.time_zone,
                settings=settings,
            )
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
    version_id: str | None = None,
    cursor: str | None = None,
    limit: int | None = 20,
):
    tool = _load_tool(db, tool_id)
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    version_filter = None
    if version_id:
        version_filter = db.get(ToolVersion, version_id)
        if version_filter is None or version_filter.tool_id != tool.id:
            raise not_found("版本不存在或不可见。")
        if not access.version_visible(
            db, tool, version_filter, person, department
        ):
            raise not_found("版本不存在或不可见。")
    stmt = select(Review).where(Review.tool_id == tool.id, Review.state == "ACTIVE")
    if version_filter is not None:
        stmt = stmt.where(Review.version_id == version_filter.id)
    rows = list(
        db.scalars(
            stmt.order_by(Review.updated_at.desc(), Review.id.desc())
        ).all()
    )
    fp = pagination.fingerprint(
        kind="tool.reviews",
        tool=tool.id,
        person=person.id,
        version_id=version_filter.id if version_filter is not None else None,
    )
    window, next_cursor = pagination.paginate(rows, cursor, fp, limit)
    if version_filter is not None:
        count = len(rows)
        total_score = sum(row.score for row in rows)
        average = round(total_score / count, 2) if count else None
    else:
        count, average = _rating(db, tool.id)
    overall_latest = db.scalars(
        select(Review)
        .where(Review.tool_id == tool.id, Review.person_id == person.id)
        .order_by(Review.revision.desc(), Review.id.desc())
    ).first()
    selected_latest = overall_latest
    if (
        version_filter is not None
        and overall_latest is not None
        and overall_latest.version_id != version_filter.id
    ):
        selected_latest = None
    mine = (
        selected_latest
        if selected_latest is not None and selected_latest.state == "ACTIVE"
        else None
    )
    mine_any_version = (
        overall_latest
        if overall_latest is not None and overall_latest.state == "ACTIVE"
        else None
    )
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
        "my_review_state": selected_latest.state if selected_latest is not None else "NONE",
        "my_review_etag": (
            etag(selected_latest.revision) if selected_latest is not None else None
        ),
        "my_review_any_version": (
            review_payload(db, mine_any_version, settings.time_zone)
            if mine_any_version
            else None
        ),
        "my_review_tool_state": (
            overall_latest.state if overall_latest is not None else "NONE"
        ),
        "my_review_tool_etag": (
            etag(overall_latest.revision) if overall_latest is not None else None
        ),
        "my_review_tool_version_id": (
            mine_any_version.version_id if mine_any_version is not None else None
        ),
        "version_id": version_filter.id if version_filter is not None else None,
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
            created_at=now,
            updated_at=now,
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
        review.updated_at = now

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
            created_at=now,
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
    review.updated_at = now
    db.add(
        ReviewRevision(
            review_id=review.id,
            score=review.score,
            text=review.text,
            state="RETRACTED",
            version_id=review.version_id,
            actor_id=person.id,
            created_at=now,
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
    request: Request,
    db: OrmSession = Depends(get_db),
    person: Person | None = Depends(get_optional_person),
    settings: Settings = Depends(get_settings),
):
    if application_key_from_headers(request.headers):
        from .applications import _app_key, _open_link_for_app

        app = _app_key(request, db, settings)
        return _open_link_for_app(app, tool_id, payload, request, db, settings)
    if person is None:
        raise unauthenticated()
    tool = _load_tool(db, tool_id)
    department = access.primary_department(db, person)
    _require_visible(db, tool, person, department)
    if tool.status != "LISTED":
        raise conflict("TOOL_NOT_LISTED", "该工具当前不可访问或已下架。")
    version = db.get(ToolVersion, payload.version_id)
    if version is None or version.tool_id != tool.id:
        raise not_found()
    if version.state != "APPROVED":
        raise not_found()
    if not access.version_visible(db, tool, version, person, department):
        raise not_found()
    if version.source_type != "URL" or not version.https_url:
        raise conflict("NOT_A_LINK", "该版本是文件资源，不提供外链访问。")
    now = now_utc()
    provider_dept_id = score.owner_at(db, tool, now)
    consumer_dept_id = department.id if department else None
    fact = UsageFact(
        org_id=tool.org_id,
        type="LINK_OPEN",
        tool_id=tool.id,
        version_id=version.id,
        person_id=person.id,
        channel="WEB",
        occurred_at=now,
        provider_dept_id=provider_dept_id,
        consumer_dept_id=consumer_dept_id,
        provider_path_ids=metrics_scope.department_path(db, provider_dept_id),
        consumer_path_ids=metrics_scope.department_path(db, consumer_dept_id),
        source_ref=new_id("lo"),
    )
    db.add(fact)
    db.commit()
    return {
        "https_url": version.https_url,
        "opened_at": iso(now, settings.time_zone),
        "link_open_id": fact.id,
    }
