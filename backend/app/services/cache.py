"""Read-through cache with a process-local fallback and an optional Redis L2.

The cache is intentionally small: report endpoints tolerate a few seconds of
staleness, while writes bump a shared epoch so the next read recomputes. With
Redis configured, multiple Uvicorn workers share both values and invalidation.
If Redis is unavailable at startup, the application falls back to the in-process
cache instead of failing requests.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Callable

logger = logging.getLogger("easyhub.cache")


class TTLCache:
    def __init__(self, max_entries: int = 500) -> None:
        self._lock = threading.Lock()
        self._values: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._max_entries = max_entries

    def get(self, key: Any) -> Any | None:
        now = time.monotonic()
        with self._lock:
            item = self._values.get(key)
            if item is None:
                return None
            expires, value = item
            if expires <= now:
                self._values.pop(key, None)
                return None
            self._values.move_to_end(key)
            return value

    def set(self, key: Any, value: Any, ttl: float) -> None:
        if ttl <= 0:
            return
        with self._lock:
            self._values[key] = (time.monotonic() + ttl, value)
            self._values.move_to_end(key)
            while len(self._values) > self._max_entries:
                self._values.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._values.clear()


class MemoryCache:
    """Process-local backend used for tests and Redis fallback."""

    name = "memory"

    def __init__(self, max_entries: int = 500) -> None:
        self._l1 = TTLCache(max_entries)
        self._epoch = 0
        self._lock = threading.Lock()

    def epoch(self) -> int:
        with self._lock:
            return self._epoch

    def bump(self) -> int:
        with self._lock:
            self._epoch += 1
            return self._epoch

    def get(self, key: Any) -> Any | None:
        return self._l1.get((self.epoch(), key))

    def set(self, key: Any, value: Any, ttl: float) -> None:
        self._l1.set((self.epoch(), key), value, ttl)

    def clear(self) -> None:
        self._l1.clear()

    def close(self) -> None:
        self.clear()

    def status(self) -> str:
        return "memory"


class RedisCache(MemoryCache):
    """Redis L2 with a tiny in-process L1; falls back to L1 on Redis errors."""

    name = "redis"

    def __init__(
        self,
        url: str,
        *,
        prefix: str,
        max_entries: int = 500,
        timeout: float = 0.5,
    ) -> None:
        super().__init__(max_entries)
        import redis

        self._client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=timeout,
            socket_connect_timeout=timeout,
            health_check_interval=30,
        )
        self._prefix = prefix.rstrip(":") + ":"
        self._epoch_key = self._prefix + "epoch"
        self._last_warning = 0.0

    def _warn(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_warning > 30:
            self._last_warning = now
            logger.warning(message)

    def _key(self, key: Any) -> str:
        payload = json.dumps(
            [self.epoch(), key],
            ensure_ascii=False,
            default=str,
            sort_keys=True,
            separators=(",", ":"),
        )
        return self._prefix + "v:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def epoch(self) -> int:
        try:
            value = self._client.get(self._epoch_key)
            if value is not None:
                with self._lock:
                    self._epoch = int(value)
                return self._epoch
        except Exception as exc:  # noqa: BLE001 - cache outage must not fail requests
            self._warn(f"redis epoch read failed: {exc}")
        return super().epoch()

    def bump(self) -> int:
        try:
            value = self._client.incr(self._epoch_key)
            with self._lock:
                self._epoch = int(value)
            return int(value)
        except Exception as exc:  # noqa: BLE001
            self._warn(f"redis epoch bump failed: {exc}")
            return super().bump()

    def get(self, key: Any) -> Any | None:
        full = self._key(key)
        local = self._l1.get(full)
        if local is not None:
            return local
        try:
            raw = self._client.get(full)
            if raw is None:
                return None
            value = json.loads(raw)
            self._l1.set(full, value, 5)
            return value
        except Exception as exc:  # noqa: BLE001
            self._warn(f"redis get failed: {exc}")
            return None

    def set(self, key: Any, value: Any, ttl: float) -> None:
        full = self._key(key)
        self._l1.set(full, value, min(ttl, 5))
        try:
            self._client.setex(
                full,
                max(1, int(ttl)),
                json.dumps(value, ensure_ascii=False, default=str),
            )
        except Exception as exc:  # noqa: BLE001
            self._warn(f"redis set failed: {exc}")

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:  # noqa: BLE001
            pass
        super().close()

    def status(self) -> str:
        try:
            return "redis" if self._client.ping() else "degraded"
        except Exception:  # noqa: BLE001
            return "degraded"


def build_cache(settings) -> MemoryCache:
    max_entries = getattr(settings, "cache_max_entries", 500)
    url = getattr(settings, "redis_url", None)
    if not url:
        return MemoryCache(max_entries)
    prefix = getattr(settings, "cache_namespace", "easyhub") or "easyhub"
    try:
        cache = RedisCache(
            url,
            prefix=prefix,
            max_entries=max_entries,
            timeout=getattr(settings, "redis_timeout", 0.5),
        )
        if cache.status() != "redis":
            raise RuntimeError("redis ping failed")
        return cache
    except Exception as exc:  # noqa: BLE001
        logger.warning("redis unavailable, using in-process cache: %s", exc)
        return MemoryCache(max_entries)


def cache_get(app, key: Any) -> Any | None:
    return app.state.cache.get(key)


def cache_set(app, key: Any, value: Any, ttl: float) -> None:
    app.state.cache.set(key, value, ttl)


def invalidate_cache(app) -> None:
    app.state.cache.bump()


def cached(app, key: Any, ttl: float, factory: Callable[[], Any]) -> Any:
    if ttl <= 0:
        return factory()
    hit = cache_get(app, key)
    if hit is not None:
        return hit
    value = factory()
    cache_set(app, key, value, ttl)
    return value
