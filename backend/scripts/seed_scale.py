"""Generate a repeatable scale fixture for the root spec §10 load baseline.

Usage:
    python scripts/seed_scale.py --db-url mysql+pymysql://... \
        --users 10000 --departments 100 --tools 10000 --facts 1000000

Defaults match the root specification's pilot baseline: 10,000 people,
100 scale departments, 10,000 tools and 1,000,000 usage facts.
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy import insert, select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings
from app.database import init_db, make_engine, make_session_factory
from app.models import (
    Assignment,
    Department,
    Favorite,
    Membership,
    Person,
    Review,
    ScoreEntry,
    Tool,
    ToolVersion,
    UsageFact,
)
from app.seed import ORG_ID, seed_all
from app.timeutil import now_utc
from app.services.validation import normalize_key

DOMAINS = ["domain_office", "domain_dev", "domain_design", "domain_data", "domain_ops"]
KINDS = ["SKILL", "MCP", "UTILITY", "SCRIPT"]


def chunks(rows, size=5000):
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="e2e/scale.db")
    parser.add_argument(
        "--db-url",
        default=None,
        help="e.g. postgresql+psycopg://user:pass@host:5432/easyhub",
    )
    parser.add_argument("--users", type=int, default=10000)
    parser.add_argument("--departments", type=int, default=100)
    parser.add_argument("--tools", type=int, default=10000)
    parser.add_argument("--facts", type=int, default=1000000)
    parser.add_argument("--seed", type=int, default=20261213)
    args = parser.parse_args()
    if args.users < 1 or args.tools < 1 or args.facts < 0 or args.departments < 1:
        parser.error("users, tools and departments must be positive; facts cannot be negative")

    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = Path(__file__).resolve().parent.parent / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if args.db_url is None and db_path.exists():
        db_path.unlink()
    storage = db_path.parent / "scale-storage"
    db_url = args.db_url or f"sqlite:///{db_path.as_posix()}"
    settings = Settings(
        db_url=db_url,
        storage_dir=storage,
        seed_on_start=True,
    )
    engine = make_engine(settings)
    init_db(engine)
    factory = make_session_factory(engine)
    rng = random.Random(args.seed)
    now = now_utc()
    db = factory()
    try:
        seed_all(db, settings)
        print("base seed ready")

        scale_departments = []
        top_level_count = min(10, args.departments)
        for index in range(args.departments):
            if index < top_level_count:
                parent_id = "__ROOT__"
                name = f"压测一级部门{index + 1:02d}"
            else:
                parent_index = (index - top_level_count) % top_level_count
                parent_id = f"scale_d_{parent_index:03d}"
                name = f"压测团队{index - top_level_count + 1:03d}"
            scale_departments.append(
                {
                    "id": f"scale_d_{index:03d}",
                    "org_id": ORG_ID,
                    "code": f"SCALE{index:03d}",
                    "name": name,
                    "normalized_name": normalize_key(name),
                    "parent_id": parent_id,
                    "path_ids": [],
                    "status": "ACTIVE",
                    "revision": 1,
                    "created_at": now - timedelta(days=900),
                    "updated_at": now - timedelta(days=900),
                }
            )
        for row in scale_departments:
            if row["parent_id"] == "__ROOT__":
                row["parent_id"] = "dep_root"
                row["path_ids"] = ["dep_root", row["id"]]
            else:
                row["path_ids"] = ["dep_root", row["parent_id"], row["id"]]
        for batch in chunks(scale_departments, 1000):
            db.execute(insert(Department), batch)
        db.commit()
        dept_path_map = {
            row.id: list(row.path_ids or [row.id])
            for row in db.scalars(
                select(Department).where(Department.org_id == ORG_ID)
            ).all()
        }
        scale_dept_ids = [row["id"] for row in scale_departments]
        print(f"scale departments: {len(scale_departments)} (plus seeded organization tree)")

        people = []
        memberships = []
        assignments = []
        user_ids = []
        user_dept = {}
        for index in range(args.users):
            person_id = f"scale_p_{index:04d}"
            dept = scale_dept_ids[index % len(scale_dept_ids)]
            user_ids.append(person_id)
            user_dept[person_id] = dept
            people.append(
                {
                    "id": person_id,
                    "org_id": ORG_ID,
                    "display_name": f"压测员工{index:03d}",
                    "status": "ACTIVE",
                    "job_title": "示例员工",
                }
            )
            memberships.append(
                {
                    "id": f"scale_m_{index:04d}",
                    "org_id": ORG_ID,
                    "person_id": person_id,
                    "department_id": dept,
                    "is_primary": True,
                    "valid_from": now - timedelta(days=900),
                }
            )
            assignments.append(
                {
                    "id": f"scale_a_{index:04d}",
                    "org_id": ORG_ID,
                    "person_id": person_id,
                    "role_id": "r_staff",
                    "scope_kind": "SELF",
                    "scope_id": person_id,
                    "scope_label": "本人",
                    "valid_from": now - timedelta(days=900),
                    "include_descendants": False,
                }
            )
        for batch in chunks(people, 2000):
            db.execute(insert(Person), batch)
        for batch in chunks(memberships, 2000):
            db.execute(insert(Membership), batch)
        for batch in chunks(assignments, 2000):
            db.execute(insert(Assignment), batch)
        db.commit()
        print(f"users: {len(people)}")

        tools = []
        versions = []
        tool_ids = []
        tool_meta = {}
        for index in range(args.tools):
            tool_id = f"scale_t_{index:04d}"
            version_id = f"scale_v_{index:04d}"
            creator = user_ids[index % len(user_ids)]
            owner = user_dept[creator]
            published = now - timedelta(days=rng.randint(1, 28), minutes=rng.randint(0, 500))
            kind = KINDS[index % len(KINDS)]
            tool_ids.append(tool_id)
            tool_meta[tool_id] = (owner, published)
            tools.append(
                {
                    "id": tool_id,
                    "org_id": ORG_ID,
                    "kind": kind,
                    "name": f"压测工具 {index:04d}",
                    "summary": f"用于 200 并发验证的工具 {index}",
                    "instructions": "打开后按说明使用。",
                    "domain_id": DOMAINS[index % len(DOMAINS)],
                    "tags": ["压测", KINDS[index % len(KINDS)]],
                    "icon_key": "modules",
                    "creator_id": creator,
                    "origin_dept_id": owner,
                    "owner_dept_id": owner,
                    "maintainer_id": creator,
                    "status": "LISTED",
                    "current_version_id": version_id,
                    "audience_mode": "ORG",
                    "audience_department_ids": [],
                    "first_listed_at": published,
                    "revision": 1,
                    "created_at": published,
                    "updated_at": published,
                }
            )
            versions.append(
                {
                    "id": version_id,
                    "tool_id": tool_id,
                    "semver": "1.0.0",
                    "change_note": "scale fixture",
                    "source_type": "URL",
                    "https_url": f"https://example.org/scale/{index}",
                    "manifest": {"environment": "Windows 11", "data_access": "只读"},
                    "state": "APPROVED",
                    "audience_mode": "ORG",
                    "audience_department_ids": [],
                    "submitted_by_id": creator,
                    "submitted_at": published,
                    "published_at": published,
                    "revision": 1,
                    "created_at": published,
                    "updated_at": published,
                }
            )
        for batch in chunks(tools, 1000):
            db.execute(insert(Tool), batch)
        for batch in chunks(versions, 1000):
            db.execute(insert(ToolVersion), batch)
        db.commit()
        print(f"tools: {len(tools)}")

        reviews = []
        favorites = []
        for index, tool_id in enumerate(tool_ids):
            reviewer = user_ids[(index + 1) % len(user_ids)]
            favorite_user = user_ids[(index + 2) % len(user_ids)]
            reviews.append(
                {
                    "id": f"scale_rv_{index:05d}",
                    "org_id": ORG_ID,
                    "tool_id": tool_id,
                    "person_id": reviewer,
                    "version_id": f"scale_v_{index:04d}",
                    "score": rng.choice([4, 5]),
                    "text": "压测评价",
                    "state": "ACTIVE",
                    "revision": 1,
                    "created_at": now - timedelta(days=rng.randint(1, 20)),
                    "updated_at": now - timedelta(days=rng.randint(1, 20)),
                }
            )
            favorites.append(
                {
                    "id": f"scale_fav_{index:05d}",
                    "org_id": ORG_ID,
                    "tool_id": tool_id,
                    "person_id": favorite_user,
                    "active": True,
                    "saved_at": now - timedelta(days=rng.randint(1, 20)),
                    "revision": 1,
                    "created_at": now - timedelta(days=rng.randint(1, 20)),
                    "updated_at": now - timedelta(days=rng.randint(1, 20)),
                }
            )
        for batch in chunks(reviews, 2000):
            db.execute(insert(Review), batch)
        for batch in chunks(favorites, 2000):
            db.execute(insert(Favorite), batch)
        db.commit()
        print(f"reviews: {len(reviews)}, favorites: {len(favorites)}")

        score_rows = []
        for index, tool_id in enumerate(tool_ids):
            owner, published = tool_meta[tool_id]
            score_rows.append(
                {
                    "id": f"scale_sc_{index:05d}",
                    "org_id": ORG_ID,
                    "person_id": tools[index]["creator_id"],
                    "tool_id": tool_id,
                    "department_id": owner,
                    "department_path_ids": dept_path_map.get(owner, [owner]),
                    "reason": "FIRST_LISTED",
                    "delta": 20,
                    "rule_version": "v1",
                    "cause_id": f"scale_first_listed:{tool_id}",
                    "occurred_at": published,
                }
            )
        for batch in chunks(score_rows, 2000):
            db.execute(insert(ScoreEntry), batch)
        db.commit()
        print(f"score entries: {len(score_rows)}")

        def fact_stream():
            for index in range(args.facts):
                tool_id = rng.choice(tool_ids)
                owner, _published = tool_meta[tool_id]
                person_id = rng.choice(user_ids)
                consumer = user_dept[person_id]
                occurred = now - timedelta(
                    days=rng.randint(0, 29),
                    hours=rng.randint(0, 23),
                    minutes=rng.randint(0, 59),
                )
                yield {
                    "id": f"scale_fact_{index:07d}",
                    "org_id": ORG_ID,
                    "execution_id": f"scale_run_{index:07d}",
                    "type": "USE_SUCCEEDED",
                    "tool_id": tool_id,
                    "version_id": f"scale_v_{int(tool_id.split('_')[-1]):04d}",
                    "person_id": person_id,
                    "channel": "REST",
                    "occurred_at": occurred,
                    "provider_dept_id": owner,
                    "consumer_dept_id": consumer,
                    "provider_path_ids": dept_path_map.get(owner, [owner]),
                    "consumer_path_ids": dept_path_map.get(consumer, [consumer]),
                    "status": "accepted",
                    "payload": {},
                }

        for batch in chunks(fact_stream(), 5000):
            db.execute(insert(UsageFact), batch)
        db.commit()
        print(f"usage facts: {args.facts}")
        print("scale fixture ready:", args.db_url or db_path)
        return 0
    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
