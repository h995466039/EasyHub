from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import fakeredis
from sqlalchemy import create_engine
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from app.config import Settings
from app.models import Base
from app.services.cache import (
    MemoryCache,
    RedisCache,
    build_cache,
    cache_get,
    cache_set,
    cached,
    invalidate_cache,
)
from app.services.metrics_sql import local_date_expr


def test_memory_cache_epoch_invalidates():
    cache = MemoryCache(10)
    cache.set("k", {"v": 1}, 30)
    assert cache.get("k") == {"v": 1}
    cache.bump()
    assert cache.get("k") is None


def test_redis_cache_shared_across_instances(monkeypatch):
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)
    import redis

    monkeypatch.setattr(redis.Redis, "from_url", lambda *args, **kwargs: client)
    first = RedisCache("redis://unused", prefix="easyhub-test", max_entries=10)
    second = RedisCache("redis://unused", prefix="easyhub-test", max_entries=10)
    first.set("dashboard", {"value": 42}, 30)
    assert second.get("dashboard") == {"value": 42}
    first.bump()
    assert second.get("dashboard") is None
    first.close()
    second.close()


def test_redis_cache_zero_ttl_does_not_store(monkeypatch):
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)
    import redis

    monkeypatch.setattr(redis.Redis, "from_url", lambda *args, **kwargs: client)
    cache = RedisCache("redis://unused", prefix="zero-ttl", max_entries=10)
    cache.set("key", {"value": 1}, 0)
    assert cache.get("key") is None
    cache.close()


def test_cache_ttl_configuration_defaults_to_five_minute_statistics(monkeypatch):
    monkeypatch.delenv("EASYHUB_CACHE_TTL_SECONDS", raising=False)
    monkeypatch.delenv("EASYHUB_STATISTICS_CACHE_TTL_SECONDS", raising=False)
    defaults = Settings.from_env()
    assert defaults.cache_ttl_seconds == 15
    assert defaults.statistics_cache_ttl_seconds == 300

    monkeypatch.setenv("EASYHUB_STATISTICS_CACHE_TTL_SECONDS", "420")
    overridden = Settings.from_env()
    assert overridden.statistics_cache_ttl_seconds == 420


def test_manual_cache_fill_with_zero_ttl_releases_flight_without_storing():
    app = _app_with_cache(MemoryCache(20))
    assert cache_get(app, "disabled-key") is None
    cache_set(app, "disabled-key", {"value": 1}, 0)
    assert cache_get(app, "disabled-key") is None
    cache_set(app, "disabled-key", {"value": 2}, 0)


def test_build_cache_uses_real_redis_protocol():
    server = fakeredis.TcpFakeServer(("127.0.0.1", 0))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        settings = Settings(
            db_url="sqlite:///:memory:",
            redis_url=f"redis://{host}:{port}/0",
            cache_namespace="easyhub-test",
        )
        cache = build_cache(settings)
        assert cache.name == "redis"
        assert cache.status() == "redis"
        cache.set("key", {"ok": True}, 30)
        assert cache.get("key") == {"ok": True}
        cache.bump()
        assert cache.get("key") is None
        cache.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_mysql_schema_compiles():
    dialect = mysql.dialect()
    for table in Base.metadata.sorted_tables:
        statement = str(CreateTable(table).compile(dialect=dialect))
        assert statement
    assert len(Base.metadata.tables) >= 28


def test_mysql_local_date_expression_compiles():
    engine = create_engine("mysql+pymysql://user:pass@127.0.0.1:3306/easyhub")

    class Bind:
        def get_bind(self):
            return engine

    expression = local_date_expr(Bind(), "Asia/Shanghai")
    compiled = str(expression.compile(dialect=engine.dialect))
    assert "date_add" in compiled.lower()
    assert "interval" in compiled.lower()


def _app_with_cache(cache):
    return SimpleNamespace(state=SimpleNamespace(cache=cache))


def _thread_result(target):
    result = {}

    def runner():
        try:
            result["value"] = target()
        except BaseException as exc:  # noqa: BLE001 - surfaced by assertion
            result["error"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    return thread, result


def test_local_cache_singleflight_computes_once():
    app = _app_with_cache(MemoryCache(20))
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def factory():
        calls.append(1)
        entered.set()
        release.wait(timeout=3)
        return {"value": 42}

    first, first_result = _thread_result(
        lambda: cached(app, "same-key", 30, factory)
    )
    assert entered.wait(timeout=3)
    second, second_result = _thread_result(
        lambda: cached(app, "same-key", 30, lambda: {"value": 99})
    )
    time.sleep(0.1)
    release.set()
    first.join(timeout=3)
    second.join(timeout=3)

    assert not first.is_alive() and not second.is_alive()
    assert "error" not in first_result and "error" not in second_result
    assert first_result["value"] == {"value": 42}
    assert second_result["value"] == {"value": 42}
    assert len(calls) == 1


def test_local_cache_failure_releases_waiters():
    app = _app_with_cache(MemoryCache(20))
    entered = threading.Event()
    fail_now = threading.Event()

    def failing():
        entered.set()
        fail_now.wait(timeout=3)
        raise RuntimeError("boom")

    first, first_result = _thread_result(
        lambda: cached(app, "failure-key", 30, failing)
    )
    assert entered.wait(timeout=3)
    second, second_result = _thread_result(
        lambda: cached(app, "failure-key", 30, lambda: {"ok": True})
    )
    time.sleep(0.1)
    started = time.monotonic()
    fail_now.set()
    first.join(timeout=3)
    second.join(timeout=3)

    assert isinstance(first_result.get("error"), RuntimeError)
    assert second_result.get("value") == {"ok": True}
    assert time.monotonic() - started < 2


def test_redis_singleflight_and_failure_release(monkeypatch):
    server = fakeredis.FakeServer()
    client = fakeredis.FakeRedis(server=server, decode_responses=True)
    import redis

    monkeypatch.setattr(redis.Redis, "from_url", lambda *args, **kwargs: client)
    first_cache = RedisCache("redis://unused", prefix="flight", max_entries=20)
    second_cache = RedisCache("redis://unused", prefix="flight", max_entries=20)
    first_app = _app_with_cache(first_cache)
    second_app = _app_with_cache(second_cache)
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def factory():
        calls.append(1)
        entered.set()
        release.wait(timeout=3)
        return {"shared": True}

    first, first_result = _thread_result(
        lambda: cached(first_app, "redis-key", 30, factory)
    )
    assert entered.wait(timeout=3)
    second, second_result = _thread_result(
        lambda: cached(second_app, "redis-key", 30, lambda: {"shared": False})
    )
    time.sleep(0.15)
    release.set()
    first.join(timeout=3)
    second.join(timeout=3)
    assert first_result.get("value") == {"shared": True}
    assert second_result.get("value") == {"shared": True}
    assert len(calls) == 1

    entered.clear()
    fail_now = threading.Event()

    def failing():
        entered.set()
        fail_now.wait(timeout=3)
        raise RuntimeError("redis-factory-failed")

    failing_thread, failing_result = _thread_result(
        lambda: cached(first_app, "redis-failure", 30, failing)
    )
    assert entered.wait(timeout=3)
    retry_thread, retry_result = _thread_result(
        lambda: cached(second_app, "redis-failure", 30, lambda: {"retry": True})
    )
    time.sleep(0.15)
    started = time.monotonic()
    fail_now.set()
    failing_thread.join(timeout=3)
    retry_thread.join(timeout=3)
    assert isinstance(failing_result.get("error"), RuntimeError)
    assert retry_result.get("value") == {"retry": True}
    assert time.monotonic() - started < 2
    first_cache.close()
    second_cache.close()


def test_invalidation_prevents_stale_flight_from_poisoning_new_epoch():
    app = _app_with_cache(MemoryCache(20))
    entered = threading.Event()
    release = threading.Event()

    def stale_factory():
        entered.set()
        release.wait(timeout=3)
        return {"version": "stale"}

    old_thread, old_result = _thread_result(
        lambda: cached(app, "epoch-key", 30, stale_factory)
    )
    assert entered.wait(timeout=3)
    invalidate_cache(app)
    fresh = cached(app, "epoch-key", 30, lambda: {"version": "fresh"})
    assert fresh == {"version": "fresh"}
    release.set()
    old_thread.join(timeout=3)
    assert old_result.get("value") == {"version": "stale"}
    assert app.state.cache.get("epoch-key") == {"version": "fresh"}


def test_timeout_takeover_does_not_clear_replacement_flight(monkeypatch):
    import app.services.cache as cache_module

    monkeypatch.setattr(cache_module, "_FLIGHT_WAIT_SECONDS", 0.5)
    app = _app_with_cache(MemoryCache(20))
    first_entered = threading.Event()
    first_release = threading.Event()
    second_entered = threading.Event()
    second_release = threading.Event()
    third_entered = threading.Event()

    def first_factory():
        first_entered.set()
        first_release.wait(timeout=3)
        raise RuntimeError("old owner failed")

    def second_factory():
        second_entered.set()
        second_release.wait(timeout=3)
        return {"value": "second"}

    def third_factory():
        third_entered.set()
        return {"value": "third"}

    first, first_result = _thread_result(
        lambda: cached(app, "takeover-key", 30, first_factory)
    )
    assert first_entered.wait(timeout=2)
    second, second_result = _thread_result(
        lambda: cached(app, "takeover-key", 30, second_factory)
    )
    assert second_entered.wait(timeout=2)
    third, third_result = _thread_result(
        lambda: cached(app, "takeover-key", 30, third_factory)
    )
    time.sleep(0.05)
    first_release.set()
    first.join(timeout=2)
    assert isinstance(first_result.get("error"), RuntimeError)
    time.sleep(0.1)
    assert not third_entered.is_set()
    second_release.set()
    second.join(timeout=2)
    third.join(timeout=2)

    assert second_result.get("value") == {"value": "second"}
    assert third_result.get("value") == {"value": "second"}
    assert not third_entered.is_set()


def test_cache_cleanup_aborts_flight_when_endpoint_raises():
    import app.services.cache as cache_module

    app = _app_with_cache(MemoryCache(20))
    entered = threading.Event()
    fail_now = threading.Event()

    @cache_module.cache_cleanup
    def failing_endpoint():
        hit = cache_module.cache_get(app, "cleanup-key")
        if hit is None:
            entered.set()
            fail_now.wait(timeout=3)
            raise RuntimeError("endpoint failed")
        return hit

    first, first_result = _thread_result(failing_endpoint)
    assert entered.wait(timeout=2)
    second, second_result = _thread_result(
        lambda: cached(
            app,
            "cleanup-key",
            30,
            lambda: {"value": "recovered"},
        )
    )
    time.sleep(0.1)
    fail_now.set()
    first.join(timeout=3)
    second.join(timeout=3)

    assert isinstance(first_result.get("error"), RuntimeError)
    assert second_result.get("value") == {"value": "recovered"}

    @cache_module.cache_cleanup
    def direct_failure():
        assert cache_module.cache_get(app, "token-key") is None
        raise RuntimeError("boom")

    tokens_before = set(cache_module._thread_tokens())
    flights_before = set(cache_module._local_flights)
    try:
        direct_failure()
    except RuntimeError:
        pass
    assert set(cache_module._thread_tokens()) == tokens_before
    assert set(cache_module._local_flights) == flights_before
