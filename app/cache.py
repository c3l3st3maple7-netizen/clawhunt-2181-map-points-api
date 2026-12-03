"""Five-minute point cache.

Two interchangeable backends implement the same tiny interface:

* :class:`InMemoryTTLCache` — process-local, LRU-bounded, injectable clock
  (used by the test-suite and by single-process development runs).
* :class:`RedisTTLCache` — the production backend named in the ticket (TTL is
  enforced by Redis itself; the local counters still expose hit/miss stats).

The cache key is built by :func:`cache_key` from the *snapped* bbox tile plus
the canonicalised filter set, namespaced per org/site and hashed, so filter
combinations can never collide even when they contain the separator characters.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, Protocol


class Cache(Protocol):
    backend_name: str

    def get(self, key: str) -> Any | None: ...

    def set(self, key: str, value: Any, ttl: int | None = None) -> None: ...

    def clear(self) -> None: ...

    def stats(self) -> dict[str, Any]: ...


class InMemoryTTLCache:
    backend_name = "memory"

    def __init__(
        self,
        ttl: int = 300,
        clock: Callable[[], float] = time.monotonic,
        max_entries: int = 512,
    ) -> None:
        self.ttl = ttl
        self.clock = clock
        self.max_entries = max_entries
        self._data: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is not None:
                created, value = entry
                # Exactly ``ttl`` seconds old counts as expired.
                if self.clock() - created < self.ttl:
                    self.hits += 1
                    self._data.move_to_end(key)
                    return value
                del self._data[key]
            self.misses += 1
            return None

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        with self._lock:
            self._data[key] = (self.clock(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def stats(self) -> dict[str, Any]:
        # Deliberately returns no key material: cache keys derive from the caller's
        # bbox and filters, so listing them would echo other callers' parameters.
        with self._lock:
            return {
                "backend": self.backend_name,
                "hits": self.hits,
                "misses": self.misses,
                "entries": len(self._data),
                "ttl_seconds": self.ttl,
            }


class RedisTTLCache:
    """Redis-backed cache. A Redis outage degrades to cache misses, never 5xx."""

    backend_name = "redis"

    def __init__(self, client: Any, ttl: int = 300, prefix: str = "mini:map:") -> None:
        self.client = client
        self.ttl = ttl
        self.prefix = prefix
        self.hits = 0
        self.misses = 0

    def _full(self, key: str) -> str:
        return f"{self.prefix}{key}"

    def get(self, key: str) -> Any | None:
        try:
            raw = self.client.get(self._full(key))
        except Exception:  # pragma: no cover - depends on external Redis
            self.misses += 1
            return None
        if raw is None:
            self.misses += 1
            return None
        self.hits += 1
        try:
            return json.loads(raw)
        except (TypeError, ValueError):  # pragma: no cover - corrupt entry
            self.misses += 1
            return None

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        try:
            self.client.set(self._full(key), json.dumps(value), ex=ttl or self.ttl)
        except Exception:  # pragma: no cover - depends on external Redis
            pass

    def clear(self) -> None:
        try:
            for key in self.client.scan_iter(match=f"{self.prefix}*", count=500):
                self.client.delete(key)
        except Exception:  # pragma: no cover
            pass

    def stats(self) -> dict[str, Any]:
        entries = 0
        try:
            for _ in self.client.scan_iter(match=f"{self.prefix}*", count=100):
                entries += 1
                if entries >= 10_000:
                    break
        except Exception:  # pragma: no cover
            pass
        return {
            "backend": self.backend_name,
            "hits": self.hits,
            "misses": self.misses,
            "entries": entries,
            "ttl_seconds": self.ttl,
        }


def make_cache(
    ttl: int,
    redis_url: str | None,
    max_entries: int = 512,
) -> Cache:
    if redis_url:
        try:
            import redis  # imported lazily so Redis stays optional

            client = redis.Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
            client.ping()
            return RedisTTLCache(client, ttl=ttl)
        except Exception:  # pragma: no cover - depends on external Redis
            pass
    return InMemoryTTLCache(ttl=ttl, max_entries=max_entries)


def cache_key(
    *,
    endpoint: str,
    tile: tuple[int, int, int, int],
    org_id: str,
    site_id: str,
    resource_type: str | None,
    category: str | None,
    tags: list[str],
    version: int = 1,
) -> str:
    """Deterministic, collision-free key.

    The payload is canonical JSON (sorted keys, no whitespace) and then hashed,
    so values containing ``:``/``,``/``|`` cannot be confused with separators.
    The 0.05° tile is expressed in integer grid units to avoid float formatting
    drift (``-0.0`` vs ``0.0`` producing two keys).
    """

    payload = {
        "v": version,
        "endpoint": endpoint,
        "tile": list(tile),
        "org": org_id,
        "site": site_id,
        "type": resource_type,
        "category": category,
        "tags": tags,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"{endpoint}:v{version}:{digest}"
