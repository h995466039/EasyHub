"""Read-through cache with a process-local fallback and an optional Redis L2.

The cache is intentionally small: report endpoints tolerate a few seconds of
staleness, while writes bump a shared epoch so the next read recomputes. With
Redis configured, multiple Uvicorn workers share both values and invalidation.
If Redis is unavailable at startup, the application falls back to the in-process
cache instead of failing requests.
"""

from __future__ import annotations

import hashlib
import functools
import inspect
import json
import logging
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger("easyhub.cache")

_FLIGHT_LOCK_TTL_MS = 60000
_FLIGHT_WAIT_SECONDS = 28.0
_FLIGHT_POLL_SECONDS = 0.08
_flight_guard = threading.Lock()
_local_flights: dict[tuple[int, str], "_LocalFlight"] = {}
_local = threading.local()


class _LocalFlight:
    def __init__(self, owner: int, epoch: int) -> None:
        self.owner = owner
        self.epoch = epoch
        self.event = threading.Event()
        self.done = False
        self.failed = False


@dataclass(frozen=True)
class _FlightToken:
    epoch: int
    lock_key: str | None
    token: str
    flight_key: tuple[int, str, int]
    cache: Any
    flight: _LocalFlight | None = None


def _thread_tokens() -> dict[tuple[int, str], "_FlightToken"]:
    tokens = getattr(_local, "tokens", None)
    if tokens is None:
        tokens = {}
        _local.tokens = tokens
    return tokens


def _flight_key(cache: Any, key: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            key,
            ensure_ascii=False,
            default=str,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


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
        return self.get_at_epoch(key, self.epoch())

    def get_at_epoch(self, key: Any, epoch: int) -> Any | None:
        return self._l1.get((epoch, key))

    def set(self, key: Any, value: Any, ttl: float) -> None:
        self.set_at_epoch(key, value, ttl, self.epoch())

    def set_at_epoch(self, key: Any, value: Any, ttl: float, epoch: int) -> None:
        self._l1.set((epoch, key), value, ttl)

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
        return self._key_for_epoch(self.epoch(), key)

    def _key_for_epoch(self, epoch: int, key: Any) -> str:
        payload = json.dumps(
            [epoch, key],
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
        return self.get_at_epoch(key, self.epoch())

    def get_at_epoch(self, key: Any, epoch: int) -> Any | None:
        full = self._key_for_epoch(epoch, key)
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
        self.set_at_epoch(key, value, ttl, self.epoch())

    def set_at_epoch(self, key: Any, value: Any, ttl: float, epoch: int) -> None:
        if ttl <= 0:
            return
        full = self._key_for_epoch(epoch, key)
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

    def _flight_lock_key(self, key: Any) -> str:
        return self._key(key) + ":flight"

    def try_flight_lock(self, key: Any, token: str) -> bool:
        return self.try_flight_lock_key(self._flight_lock_key(key), token)

    def try_flight_lock_key(self, lock_key: str, token: str) -> bool:
        return bool(
            self._client.set(
                lock_key,
                token,
                nx=True,
                px=_FLIGHT_LOCK_TTL_MS,
            )
        )

    def release_flight_lock(self, key: Any, token: str) -> None:
        self.release_flight_lock_key(self._flight_lock_key(key), token)

    def release_flight_lock_key(self, lock_key: str, token: str) -> None:
        from redis.exceptions import WatchError

        with self._client.pipeline() as pipe:
            while True:
                try:
                    pipe.watch(lock_key)
                    if pipe.get(lock_key) != token:
                        pipe.unwatch()
                        return
                    pipe.multi()
                    pipe.delete(lock_key)
                    pipe.execute()
                    return
                except WatchError:
                    continue

    def flight_lock_exists(self, key: Any) -> bool:
        return self.flight_lock_exists_key(self._flight_lock_key(key))

    def flight_lock_exists_key(self, lock_key: str) -> bool:
        return bool(self._client.exists(lock_key))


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
    cache = app.state.cache
    hit = cache.get(key)
    if hit is not None:
        return hit
    if isinstance(cache, RedisCache):
        try:
            return _redis_flight_get(cache, key)
        except Exception as exc:  # noqa: BLE001 - cache cannot break requests
            cache._warn(f"redis flight coordination failed: {exc}")
    return _local_flight_get(cache, key)


def _redis_flight_get(cache: RedisCache, key: Any) -> Any | None:
    fingerprint = _flight_key(cache, key)
    token_slot = (id(cache), fingerprint)
    tokens = _thread_tokens()
    if token_slot in tokens:
        return None
    deadline = time.monotonic() + _FLIGHT_WAIT_SECONDS
    while True:
        epoch = cache.epoch()
        full_key = cache._key_for_epoch(epoch, key)
        lock_key = full_key + ":flight"
        token = secrets.token_hex(16)
        if cache.try_flight_lock_key(lock_key, token):
            try:
                if cache.epoch() != epoch:
                    cache.release_flight_lock_key(lock_key, token)
                    continue
                hit = cache.get_at_epoch(key, epoch)
                if hit is not None:
                    cache.release_flight_lock_key(lock_key, token)
                    return hit
                tokens[token_slot] = _FlightToken(
                    epoch=epoch,
                    lock_key=lock_key,
                    token=token,
                    flight_key=(id(cache), fingerprint, epoch),
                    cache=cache,
                )
                return None
            except BaseException:
                try:
                    cache.release_flight_lock_key(lock_key, token)
                except Exception:  # noqa: BLE001 - preserve original exception
                    pass
                raise
        while time.monotonic() < deadline:
            time.sleep(_FLIGHT_POLL_SECONDS)
            if cache.epoch() != epoch:
                break
            hit = cache.get_at_epoch(key, epoch)
            if hit is not None:
                return hit
            if not cache.flight_lock_exists_key(lock_key):
                break
        if time.monotonic() >= deadline:
            return None


def _local_flight_get(cache: Any, key: Any) -> Any | None:
    fingerprint = _flight_key(cache, key)
    token_slot = (id(cache), fingerprint)
    if token_slot in _thread_tokens():
        return None
    owner_thread = threading.get_ident()
    deadline = time.monotonic() + _FLIGHT_WAIT_SECONDS
    while True:
        epoch = cache.epoch()
        local_key = (id(cache), fingerprint, epoch)
        with _flight_guard:
            flight = _local_flights.get(local_key)
            if flight is None:
                flight = _LocalFlight(owner_thread, epoch)
                _local_flights[local_key] = flight
                is_owner = True
            else:
                is_owner = flight.owner == owner_thread
        if is_owner:
            hit = cache.get_at_epoch(key, epoch)
            if hit is not None:
                with _flight_guard:
                    current = _local_flights.get(local_key)
                    if current is flight:
                        _local_flights.pop(local_key, None)
                        flight.done = True
                        flight.event.set()
                return hit
            _thread_tokens()[token_slot] = _FlightToken(
                epoch=epoch,
                lock_key=None,
                token="",
                flight_key=local_key,
                cache=cache,
                flight=flight,
            )
            return None
        remaining = deadline - time.monotonic()
        if remaining > 0:
            flight.event.wait(timeout=remaining)
        if flight.failed:
            continue
        hit = cache.get_at_epoch(key, epoch)
        if hit is not None:
            return hit
        if flight.done:
            return None
        if time.monotonic() >= deadline:
            with _flight_guard:
                if _local_flights.get(local_key) is flight:
                    _local_flights.pop(local_key, None)
                    replacement = _LocalFlight(owner_thread, epoch)
                    _local_flights[local_key] = replacement
                    _thread_tokens()[token_slot] = _FlightToken(
                        epoch=epoch,
                        lock_key=None,
                        token="",
                        flight_key=local_key,
                        cache=cache,
                        flight=replacement,
                    )
                    return None
            continue


def cache_set(app, key: Any, value: Any, ttl: float) -> None:
    cache = app.state.cache
    fingerprint = _flight_key(cache, key)
    token_slot = (id(cache), fingerprint)
    token = _thread_tokens().pop(token_slot, None)
    stale = False
    if ttl > 0:
        if token is None:
            cache.set(key, value, ttl)
        else:
            try:
                stale = cache.epoch() != token.epoch
            except Exception:  # noqa: BLE001
                stale = False
            if not stale:
                cache.set_at_epoch(key, value, ttl, token.epoch)
    if token is not None and isinstance(cache, RedisCache) and token.lock_key:
        try:
            cache.release_flight_lock_key(token.lock_key, token.token)
        except Exception as exc:  # noqa: BLE001
            cache._warn(f"redis flight release failed: {exc}")
    if token is not None:
        with _flight_guard:
            if (
                token.flight is not None
                and _local_flights.get(token.flight_key) is token.flight
            ):
                _local_flights.pop(token.flight_key, None)
        if token.flight is not None:
            token.flight.failed = stale
            token.flight.done = not stale
            token.flight.event.set()


def cache_abort(app, key: Any) -> None:
    """Release a failed cache fill so waiters can retry immediately."""
    cache = app.state.cache
    fingerprint = _flight_key(cache, key)
    token_slot = (id(cache), fingerprint)
    token = _thread_tokens().pop(token_slot, None)
    if token is not None and isinstance(cache, RedisCache) and token.lock_key:
        try:
            cache.release_flight_lock_key(token.lock_key, token.token)
        except Exception as exc:  # noqa: BLE001
            cache._warn(f"redis flight release failed: {exc}")
    if token is not None:
        with _flight_guard:
            if (
                token.flight is not None
                and _local_flights.get(token.flight_key) is token.flight
            ):
                _local_flights.pop(token.flight_key, None)
        if token.flight is not None:
            token.flight.failed = True
            token.flight.event.set()


def cache_abort_thread() -> None:
    """Abort any flight owned by the current request thread."""
    tokens = getattr(_local, "tokens", None)
    if not tokens:
        return
    pending = list(tokens.values())
    tokens.clear()
    for token in pending:
        cache = token.cache
        if isinstance(cache, RedisCache) and token.lock_key:
            try:
                cache.release_flight_lock_key(token.lock_key, token.token)
            except Exception as exc:  # noqa: BLE001
                cache._warn(f"redis flight release failed: {exc}")
        with _flight_guard:
            if (
                token.flight is not None
                and _local_flights.get(token.flight_key) is token.flight
            ):
                _local_flights.pop(token.flight_key, None)
        if token.flight is not None:
            token.flight.failed = True
            token.flight.event.set()


def cache_cleanup(func: Callable[..., Any]) -> Callable[..., Any]:
    """Release singleflight ownership when a cached endpoint raises."""

    # Resolve postponed annotations with the endpoint's own module globals.
    # FastAPI inspects the wrapper's globals, which cannot see Request/Session
    # imported by the router module unless we expose the evaluated signature.
    evaluated_signature = inspect.signature(func, eval_str=True)

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except BaseException:
            cache_abort_thread()
            raise

    wrapper.__signature__ = evaluated_signature
    wrapper.__annotations__ = {
        name: parameter.annotation
        for name, parameter in evaluated_signature.parameters.items()
    }
    return wrapper


def invalidate_cache(app) -> None:
    app.state.cache.bump()
    with _flight_guard:
        flights = list(_local_flights.values())
        _local_flights.clear()
    for flight in flights:
        flight.failed = True
        flight.event.set()


def cached(app, key: Any, ttl: float, factory: Callable[[], Any]) -> Any:
    if ttl <= 0:
        return factory()
    hit = cache_get(app, key)
    if hit is not None:
        return hit
    try:
        value = factory()
    except BaseException:
        cache_abort(app, key)
        raise
    cache_set(app, key, value, ttl)
    return value
