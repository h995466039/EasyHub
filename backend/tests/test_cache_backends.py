from __future__ import annotations

import threading

import fakeredis
from sqlalchemy import create_engine
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from app.config import Settings
from app.models import Base
from app.services.cache import MemoryCache, RedisCache, build_cache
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
