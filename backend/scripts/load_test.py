"""Load test against a seeded scale fixture.

Defaults follow the root specification §10 pilot baseline: 10,000 people,
100 departments, 10,000 tools, 1,000,000 usage facts, 50 concurrent readers,
and ten minutes after warm-up. Search/detail P95 must stay at or below 800 ms
and dashboard P95 at or below 2,000 ms.

Usage:
    python scripts/load_test.py --db-url mysql+pymysql://... \
        --concurrency 50 --duration 600 --workers 4
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text

BACKEND = Path(__file__).resolve().parent.parent
BASELINE_SEARCH_DETAIL_P95_MS = 800.0
BASELINE_DASHBOARD_P95_MS = 2000.0
BASELINE_SUCCESS_RATE = 99.0


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(ratio * len(ordered)) - 1))
    return ordered[index]


def start_server(
    port: int, workers: int, db: Path, db_url: str | None = None
) -> subprocess.Popen:
    log_path = BACKEND / "e2e" / "load-server.log"
    log = open(log_path, "wb")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BACKEND)
    env["PYTHONIOENCODING"] = "utf-8"
    env["EASYHUB_DB_URL"] = db_url or f"sqlite:///{db.as_posix()}"
    env["EASYHUB_STORAGE_DIR"] = str(db.parent / "scale-storage")
    env["EASYHUB_SEED_ON_START"] = "false"
    env["EASYHUB_DEV_MODE"] = "true"
    env["EASYHUB_CACHE_TTL_SECONDS"] = "60"
    env["EASYHUB_THREADPOOL_TOKENS"] = "250"
    env["EASYHUB_DB_POOL_SIZE"] = "20"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--workers",
            str(workers),
            "--log-level",
            "warning",
        ],
        cwd=BACKEND,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/v1/ready", timeout=2
            ) as response:
                if response.status == 200:
                    return proc
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(0.5)
    tail = log_path.read_text(encoding="utf-8", errors="replace")[-4000:]
    stop_server(proc)
    raise RuntimeError(f"server failed to start:\n{tail}")


def stop_server(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


async def login_pool(base_url: str, count_per_person: int = 15):
    pool = []
    persons = [
        ("p_zhou", {"X-Assignment-Id": "a_zhou_ops"}),
        ("p_lin", {}),
        ("p_shen", {"X-Assignment-Id": "a_shen_admin"}),
    ]
    for person_id, headers in persons:
        for _ in range(count_per_person):
            client = httpx.AsyncClient(
                base_url=base_url,
                timeout=httpx.Timeout(30.0),
                limits=httpx.Limits(
                    max_connections=50, max_keepalive_connections=30
                ),
            )
            response = await client.post(
                "/api/v1/auth/dev-login", json={"person_id": person_id}
            )
            if response.status_code != 200:
                raise RuntimeError(
                    f"login {person_id} failed: {response.status_code} {response.text}"
                )
            pool.append((client, person_id, headers))
    return pool


def choose_endpoint(person_id: str, rng: random.Random, tool_ids: list[str]):
    tool_id = rng.choice(tool_ids)
    if person_id == "p_zhou":
        roll = rng.random()
        if roll < 0.30:
            return (
                "tools_list",
                "/api/v1/tools",
                {"params": {"include_facets": "true", "limit": 20}},
            )
        if roll < 0.50:
            return ("tool_detail", f"/api/v1/tools/{tool_id}", {})
        if roll < 0.80:
            return (
                "department_dashboard",
                "/api/v1/dashboards/department",
                {"params": {"direction": "consumer"}},
            )
        if roll < 0.90:
            return ("me", "/api/v1/me", {})
        return (
            "rankings",
            "/api/v1/rankings",
            {"params": {"entity": "tool", "metric": "rating_avg", "period_mode": "current"}},
        )
    if person_id == "p_shen":
        roll = rng.random()
        if roll < 0.40:
            return (
                "statistics",
                "/api/v1/statistics",
                {"params": {"metric": "effective_runs", "group_by": "department"}},
            )
        if roll < 0.70:
            return (
                "tools_list",
                "/api/v1/tools",
                {"params": {"include_facets": "true", "limit": 20}},
            )
        if roll < 0.90:
            return ("tool_detail", f"/api/v1/tools/{tool_id}", {})
        return ("me", "/api/v1/me", {})
    roll = rng.random()
    if roll < 0.45:
        return (
            "tools_list",
            "/api/v1/tools",
            {"params": {"include_facets": "true", "limit": 20}},
        )
    if roll < 0.75:
        return ("tool_detail", f"/api/v1/tools/{tool_id}", {})
    if roll < 0.90:
        return ("me", "/api/v1/me", {})
    return (
        "tools_list",
        "/api/v1/tools",
        {"params": {"include_facets": "true", "limit": 20}},
    )


def fixture_counts(db_url: str) -> dict[str, int | str | None]:
    counts: dict[str, int | str | None] = {}
    engine = create_engine(db_url)
    try:
        with engine.connect() as connection:
            for label, table in (
                ("users", "persons"),
                ("departments", "departments"),
                ("tools", "tools"),
                ("usage_facts", "usage_facts"),
            ):
                counts[label] = int(
                    connection.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
                )
    except Exception as exc:  # noqa: BLE001 - metadata must not change load metrics
        counts["error"] = type(exc).__name__
    finally:
        engine.dispose()
    return counts


def group_p95(
    endpoint_latencies: dict[str, list[float]], names: tuple[str, ...]
) -> float | None:
    values = [value for name in names for value in endpoint_latencies.get(name, [])]
    if not values:
        return None
    return round(percentile(values, 0.95), 1)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="e2e/scale.db")
    parser.add_argument(
        "--db-url",
        default=None,
        help="e.g. postgresql+psycopg://user:pass@host:5432/easyhub",
    )
    parser.add_argument("--port", type=int, default=8032)
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--duration", type=int, default=600)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--sessions", type=int, default=15)
    parser.add_argument("--warmup", type=int, default=10)
    parser.add_argument("--tools", type=int, default=10000)
    parser.add_argument("--report", default="e2e/load_report.json")
    parser.add_argument(
        "--enforce-baseline",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Return non-zero when latency/duration/fixture targets are not met.",
    )
    args = parser.parse_args()
    if args.tools < 1:
        raise SystemExit("--tools must be positive")
    tool_ids = [f"scale_t_{index:04d}" for index in range(args.tools)]
    db = Path(args.db)
    if not db.is_absolute():
        db = BACKEND / db
    if args.db_url is None and not db.exists():
        raise SystemExit(f"missing scale fixture {db}; run scripts/seed_scale.py first")
    raw_url = args.db_url or f"sqlite:///{db.as_posix()}"
    counts = fixture_counts(raw_url)
    print("fixture counts:", json.dumps(counts, ensure_ascii=False))

    print(f"starting uvicorn with {args.workers} worker(s)...")
    proc = start_server(args.port, args.workers, db, args.db_url)
    base_url = f"http://127.0.0.1:{args.port}"
    try:
        pool = await login_pool(base_url, args.sessions)
        print(f"sessions: {len(pool)}")
        if args.warmup:
            by_person = {}
            for client, person_id, headers in pool:
                by_person.setdefault(person_id, (client, headers))
            warm_rng = random.Random(4242)
            for _ in range(args.warmup):
                for person_id, (client, headers) in by_person.items():
                    for _ in range(2):
                        name, path, options = choose_endpoint(
                            person_id, warm_rng, tool_ids
                        )
                        try:
                            await client.get(path, headers=headers, **options)
                        except Exception:  # noqa: BLE001 - warmup is best-effort
                            pass
            print("warmup done")
        latencies: list[float] = []
        endpoint_latencies: dict[str, list[float]] = defaultdict(list)
        endpoint_errors: dict[str, int] = defaultdict(int)
        status_counts: dict[int, int] = defaultdict(int)
        errors: list[str] = []
        started = time.perf_counter()
        deadline = started + args.duration

        async def worker(index: int) -> None:
            rng = random.Random(9000 + index)
            while time.perf_counter() < deadline:
                client, person_id, headers = rng.choice(pool)
                name, path, options = choose_endpoint(person_id, rng, tool_ids)
                request_started = time.perf_counter()
                try:
                    response = await client.get(
                        path, headers=headers, **options
                    )
                    elapsed = (time.perf_counter() - request_started) * 1000
                    latencies.append(elapsed)
                    endpoint_latencies[name].append(elapsed)
                    status_counts[response.status_code] += 1
                    if response.status_code >= 400:
                        endpoint_errors[name] += 1
                        if len(errors) < 30:
                            errors.append(
                                f"{name} {response.status_code} {response.text[:160]}"
                            )
                except Exception as exc:  # noqa: BLE001 - load test records failures
                    endpoint_errors[name] += 1
                    status_counts[0] += 1
                    if len(errors) < 30:
                        errors.append(f"{name} EXC {type(exc).__name__}: {exc}")

        await asyncio.gather(*(worker(index) for index in range(args.concurrency)))
        elapsed = time.perf_counter() - started
        total = sum(status_counts.values())
        successes = sum(
            count for status, count in status_counts.items() if 200 <= status < 400
        )
        if raw_url.startswith("mysql"):
            db_kind = "MySQL"
        elif raw_url.startswith("postgresql"):
            db_kind = "PostgreSQL"
        else:
            db_kind = "SQLite WAL"
        cache_kind = "Redis" if os.getenv("EASYHUB_REDIS_URL") else "memory cache"
        success_rate = round(successes / max(total, 1) * 100, 2)
        search_p95 = group_p95(endpoint_latencies, ("tools_list",))
        detail_p95 = group_p95(endpoint_latencies, ("tool_detail",))
        dashboard_p95 = group_p95(
            endpoint_latencies, ("department_dashboard", "statistics")
        )
        def count_value(label: str) -> int:
            value = counts.get(label)
            return value if isinstance(value, int) else 0

        baseline_checks = {
            "duration_at_least_600_seconds": elapsed >= 600,
            "concurrency_at_least_50": args.concurrency >= 50,
            "fixture_users_at_least_10000": count_value("users") >= 10000,
            "fixture_departments_at_least_100": count_value("departments") >= 100,
            "fixture_tools_at_least_10000": count_value("tools") >= 10000,
            "fixture_facts_at_least_1000000": count_value("usage_facts") >= 1000000,
            "search_p95_within_800ms": (
                search_p95 is not None and search_p95 <= BASELINE_SEARCH_DETAIL_P95_MS
            ),
            "detail_p95_within_800ms": (
                detail_p95 is not None and detail_p95 <= BASELINE_SEARCH_DETAIL_P95_MS
            ),
            "dashboard_p95_within_2000ms": (
                dashboard_p95 is not None
                and dashboard_p95 <= BASELINE_DASHBOARD_P95_MS
            ),
            "success_rate_at_least_99_percent": success_rate >= BASELINE_SUCCESS_RATE,
        }
        baseline_passed = all(baseline_checks.values())
        result = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "base_url": base_url,
            "database": db_kind,
            "cache": cache_kind,
            "fixture": counts,
            "workers": args.workers,
            "concurrency": args.concurrency,
            "duration_seconds": round(elapsed, 2),
            "duration_target_seconds": args.duration,
            "warmup_cycles": args.warmup,
            "sessions": len(pool),
            "requests": total,
            "rps": round(total / elapsed, 1),
            "success_rate": success_rate,
            "latency_ms": {
                "p50": round(percentile(latencies, 0.50), 1),
                "p95": round(percentile(latencies, 0.95), 1),
                "p99": round(percentile(latencies, 0.99), 1),
                "max": round(max(latencies) if latencies else 0, 1),
            },
            "groups": {
                "search": {
                    "target_p95_ms": BASELINE_SEARCH_DETAIL_P95_MS,
                    "p95_ms": search_p95,
                },
                "detail": {
                    "target_p95_ms": BASELINE_SEARCH_DETAIL_P95_MS,
                    "p95_ms": detail_p95,
                },
                "dashboard": {
                    "target_p95_ms": BASELINE_DASHBOARD_P95_MS,
                    "p95_ms": dashboard_p95,
                },
            },
            "baseline": {
                "passed": baseline_passed,
                "enforced": args.enforce_baseline,
                "checks": baseline_checks,
            },
            "status_counts": {str(key): value for key, value in sorted(status_counts.items())},
            "endpoints": {
                name: {
                    "requests": len(values),
                    "errors": endpoint_errors.get(name, 0),
                    "p50_ms": round(percentile(values, 0.50), 1),
                    "p95_ms": round(percentile(values, 0.95), 1),
                    "p99_ms": round(percentile(values, 0.99), 1),
                }
                for name, values in sorted(endpoint_latencies.items())
            },
            "errors": errors,
        }
        report_path = Path(args.report)
        if not report_path.is_absolute():
            report_path = BACKEND / report_path
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        lines = [
            "# Easy Hub 负载测试（根规格 §10 基线）",
            "",
            f"- 时间：{result['generated_at']}",
            f"- 服务：{base_url}（uvicorn {args.workers} workers，{db_kind} + {cache_kind}）",
            f"- 数据：{json.dumps(counts, ensure_ascii=False)}",
            f"- 并发：{args.concurrency}，预热 {args.warmup} 轮后持续 {result['duration_seconds']} s，会话 {len(pool)}",
            f"- 请求：{total}，RPS {result['rps']}，成功率 {result['success_rate']}%",
            f"- P50/P95/P99：{result['latency_ms']['p50']} / {result['latency_ms']['p95']} / "
            f"{result['latency_ms']['p99']} ms，最大 {result['latency_ms']['max']} ms",
            f"- 搜索 P95：{search_p95} ms（目标 ≤800 ms）；详情 P95：{detail_p95} ms（目标 ≤800 ms）；工作台 P95：{dashboard_p95} ms（目标 ≤2000 ms）",
            f"- 基线判定：{'通过' if baseline_passed else '未通过'}（enforce={args.enforce_baseline}）",
            "",
            "| 端点 | 请求 | 错误 | P50 | P95 | P99 |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for name, stats in result["endpoints"].items():
            lines.append(
                f"| {name} | {stats['requests']} | {stats['errors']} | "
                f"{stats['p50_ms']} | {stats['p95_ms']} | {stats['p99_ms']} |"
            )
        lines.append("")
        lines.append("状态码：" + json.dumps(result["status_counts"], ensure_ascii=False))
        if errors:
            lines.append("")
            lines.append("## 错误样本")
            lines.append("")
            lines.extend(f"- `{item}`" for item in errors)
        lines.append("")
        lines.append("## 基线检查")
        lines.append("")
        lines.extend(
            f"- [{'x' if passed else ' '}] {name}"
            for name, passed in baseline_checks.items()
        )
        report_path.with_suffix(".md").write_text(
            "\n".join(lines), encoding="utf-8"
        )
        print(
            f"requests={total} rps={result['rps']} success={result['success_rate']}% "
            f"p95={result['latency_ms']['p95']}ms p99={result['latency_ms']['p99']}ms"
        )
        print(
            f"groups search={search_p95}ms detail={detail_p95}ms "
            f"dashboard={dashboard_p95}ms baseline={baseline_passed}"
        )
        print("report:", report_path)
        for client, _, _ in pool:
            await client.aclose()
        return 0 if (
            result["success_rate"] >= BASELINE_SUCCESS_RATE
            and (baseline_passed or not args.enforce_baseline)
        ) else 1
    finally:
        stop_server(proc)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
