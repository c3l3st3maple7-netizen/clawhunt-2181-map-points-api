"""Cache backends: Redis behaviour (stubbed), degradation and LRU bounds."""

from __future__ import annotations

import json

from app.cache import InMemoryTTLCache, RedisTTLCache, make_cache


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.expirations: dict[str, int | None] = {}
        self.fail = False

    def get(self, key: str):
        if self.fail:
            raise ConnectionError("redis down")
        return self.data.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        if self.fail:
            raise ConnectionError("redis down")
        self.data[key] = value
        self.expirations[key] = ex

    def scan_iter(self, match: str, count: int = 100):
        if self.fail:
            raise ConnectionError("redis down")
        prefix = match.rstrip("*")
        for key in list(self.data):
            if key.startswith(prefix):
                yield key.encode()

    def delete(self, key: str | bytes) -> None:
        if isinstance(key, bytes):
            key = key.decode()
        self.data.pop(key, None)


def test_redis_cache_round_trip_and_ttl():
    client = FakeRedis()
    cache = RedisTTLCache(client, ttl=300, prefix="mini:map:")
    cache.set("points:v1:abc", {"rows": [{"street_code": "S001"}]})
    assert client.expirations["mini:map:points:v1:abc"] == 300
    assert cache.get("points:v1:abc") == {"rows": [{"street_code": "S001"}]}
    assert cache.stats()["hits"] == 1
    assert cache.stats()["backend"] == "redis"


def test_redis_cache_miss_and_clear():
    client = FakeRedis()
    cache = RedisTTLCache(client)
    assert cache.get("missing") is None
    assert cache.stats()["misses"] == 1
    cache.set("a", [1, 2, 3])
    cache.set("b", {"x": 1})
    assert cache.stats()["entries"] == 2
    cache.clear()
    assert cache.stats()["entries"] == 0
    assert "keys" not in cache.stats()


def test_redis_cache_survives_outage():
    client = FakeRedis()
    client.fail = True
    cache = RedisTTLCache(client)
    assert cache.get("anything") is None
    cache.set("anything", {"x": 1})  # must not raise
    cache.clear()  # must not raise
    assert cache.stats()["misses"] == 1


def test_redis_payload_is_json_serialisable():
    client = FakeRedis()
    cache = RedisTTLCache(client)
    payload = {"rows": [{"lat": 31.2304, "count": 2}], "tile_truncated": False}
    cache.set("k", payload)
    assert json.loads(client.data["mini:map:k"]) == payload


def test_in_memory_cache_is_lru_bounded():
    cache = InMemoryTTLCache(ttl=300, max_entries=3)
    for index in range(4):
        cache.set(f"k{index}", index)
    assert cache.stats()["entries"] == 3
    assert cache.get("k0") is None
    assert cache.get("k1") is not None


def test_in_memory_cache_get_refreshes_lru_order():
    cache = InMemoryTTLCache(ttl=300, max_entries=3)
    for index in range(3):
        cache.set(f"k{index}", index)
    cache.get("k0")
    cache.set("k3", 3)
    # k0 was refreshed, so k1 is the evicted entry
    assert cache.get("k0") is not None
    assert cache.get("k1") is None
    assert cache.stats()["entries"] == 3


def test_make_cache_falls_back_to_memory_when_redis_is_unreachable():
    cache = make_cache(ttl=60, redis_url="redis://127.0.0.1:1/0")
    assert cache.backend_name == "memory"


def test_make_cache_without_redis_url_uses_memory():
    assert make_cache(ttl=60, redis_url=None).backend_name == "memory"
