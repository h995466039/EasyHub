"""200-concurrency load test against a seeded scale fixture.

Usage:
    python scripts/load_test.py --concurrency 200 --duration 20 --workers 2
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

BACKEND = Path(__file__).resolve().parent.parent
TOOL_IDS = [f"scale_t_{index:04d}" for index in range(1000)]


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


def choose_endpoint(person_id: str, rng: random.Random):
    tool_id = rng.choice(TOOL_IDS)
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
        "rankings",
        "/api/v1/rankings",
        {"params": {"entity": "person", "metric": "contribution", "period_mode": "current"}},
    )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="e2e/scale.db")
    parser.add_argument(
        "--db-url",
        default=None,
        help="e.g. postgresql+psycopg://user:pass@host:5432/easyhub",
    )
    parser.add_argument("--port", type=int, default=8032)
    parser.add_argument("--concurrency", type=int, default=200)
    parser.add_argument("--duration", type=int, default=20)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--sessions", type=int, default=15)
    parser.add_argument("--warmup", type=int, default=5)
    args = parser.parse_args()
    db = Path(args.db)
    if not db.is_absolute():
        db = BACKEND / db
    if args.db_url is None and not db.exists():
        raise SystemExit(f"missing scale fixture {db}; run scripts/seed_scale.py first")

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
                        name, path, options = choose_endpoint(person_id, warm_rng)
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
                name, path, options = choose_endpoint(person_id, rng)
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
        raw_url = args.db_url or f"sqlite:///{db.as_posix()}"
        if raw_url.startswith("mysql"):
            db_kind = "MySQL"
        elif raw_url.startswith("postgresql"):
            db_kind = "PostgreSQL"
        else:
            db_kind = "SQLite WAL"
        cache_kind = "Redis" if os.getenv("EASYHUB_REDIS_URL") else "memory cache"
        result = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "base_url": base_url,
            "database": db_kind,
            "cache": cache_kind,
            "workers": args.workers,
            "concurrency": args.concurrency,
            "duration_seconds": round(elapsed, 2),
            "sessions": len(pool),
            "requests": total,
            "rps": round(total / elapsed, 1),
            "success_rate": round(successes / max(total, 1) * 100, 2),
            "latency_ms": {
                "p50": round(percentile(latencies, 0.50), 1),
                "p95": round(percentile(latencies, 0.95), 1),
                "p99": round(percentile(latencies, 0.99), 1),
                "max": round(max(latencies) if latencies else 0, 1),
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
        report_path = BACKEND / "e2e" / "load_report.json"
        report_path.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        lines = [
            "# Easy Hub 200 并发负载测试",
            "",
            f"- 时间：{result['generated_at']}",
            f"- 服务：{base_url}（uvicorn {args.workers} workers，{db_kind} + {cache_kind}）",
            f"- 并发：{args.concurrency}，持续 {result['duration_seconds']} s，会话 {len(pool)}",
            f"- 请求：{total}，RPS {result['rps']}，成功率 {result['success_rate']}%",
            f"- P50/P95/P99：{result['latency_ms']['p50']} / {result['latency_ms']['p95']} / "
            f"{result['latency_ms']['p99']} ms，最大 {result['latency_ms']['max']} ms",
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
        (BACKEND / "e2e" / "load_report.md").write_text(
            "\n".join(lines), encoding="utf-8"
        )
        print(
            f"requests={total} rps={result['rps']} success={result['success_rate']}% "
            f"p95={result['latency_ms']['p95']}ms p99={result['latency_ms']['p99']}ms"
        )
        print("report:", report_path)
        for client, _, _ in pool:
            await client.aclose()
        return 0 if result["success_rate"] >= 99 else 1
    finally:
        stop_server(proc)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
