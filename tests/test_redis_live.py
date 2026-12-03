"""Real Redis integration — opt-in.

The unit suite exercises the Redis backend with an in-process fake so it runs
anywhere. Set ``TEST_REDIS_URL`` (for example ``redis://127.0.0.1:6379/15``) to
run these checks against an actual Redis server, including the native TTL, the
namespaced invalidation and the endpoint path.

    redis-server --port 56379 --save '' --appendonly no --daemonize yes
    TEST_REDIS_URL=redis://127.0.0.1:56379/0 pytest tests/test_redis_live.py
"""

from __future__ import annotations

import dataclasses
import os

import pytest

from app.cache import RedisTTLCache, make_cache

REDIS_URL = os.getenv("TEST_REDIS_URL")
pytestmark = pytest.mark.skipif(
    not REDIS_URL, reason="TEST_REDIS_URL is not set (real Redis integration)"
)

PREFIX = "mini:map:"


@pytest.fixture()
def redis_client():
    import redis

    client = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=1, socket_timeout=1)
    client.ping()
    for key in client.scan_iter(match=f"{PREFIX}*", count=500):
        client.delete(key)
    yield client
    for key in client.scan_iter(match=f"{PREFIX}*", count=500):
        client.delete(key)
    client.close()


@pytest.fixture()
def real_cache(redis_client):
    cache = make_cache(ttl=300, redis_url=REDIS_URL)
    assert cache.backend_name == "redis"
    return cache


def test_make_cache_uses_the_live_server(real_cache):
    assert isinstance(real_cache, RedisTTLCache)
    assert real_cache.stats()["backend"] == "redis"


def test_round_trip_and_native_ttl(real_cache, redis_client):
    payload = {"rows": [{"street_code": "S001", "lat": 31.2304}], "tile_truncated": False}
    real_cache.set("points:v1:abc", payload)

    ttl = redis_client.ttl(f"{PREFIX}points:v1:abc")
    assert 0 < ttl <= 300
    assert real_cache.get("points:v1:abc") == payload
    assert real_cache.stats()["hits"] == 1

    # A second set refreshes the TTL rather than keeping the first expiration.
    real_cache.set("points:v1:abc", payload)
    assert redis_client.ttl(f"{PREFIX}points:v1:abc") > 0


def test_clear_removes_only_the_cache_namespace(real_cache, redis_client):
    real_cache.set("points:v1:a", {"rows": []})
    redis_client.set("unrelated:key", "kept")

    real_cache.clear()

    assert real_cache.get("points:v1:a") is None
    assert redis_client.get("unrelated:key") == b"kept"
    redis_client.delete("unrelated:key")


def test_corrupt_entry_is_a_miss_not_an_error(real_cache, redis_client):
    redis_client.set(f"{PREFIX}points:v1:bad", b"not-json")
    assert real_cache.get("points:v1:bad") is None


def test_outage_degrades_to_cache_misses():
    import redis

    broken = redis.Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    cache = RedisTTLCache(broken, ttl=300)
    assert cache.get("anything") is None
    cache.set("anything", {"x": 1})  # must not raise
    cache.clear()  # must not raise


def test_points_endpoint_is_served_from_real_redis(settings, session_factory, clock, db, db_now):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.factories import add_enterprise, add_resource, add_street

    cache = make_cache(ttl=300, redis_url=REDIS_URL)
    assert cache.backend_name == "redis"
    cache.clear()
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    app = create_app(
        dataclasses.replace(settings, redis_url=REDIS_URL),
        session_factory=session_factory,
        cache=cache,
        clock=clock,
    )
    params = {"bbox": "121.40,31.20,121.55,31.35"}
    with TestClient(app) as client:
        first = client.get("/api/mini/map/points", params=params)
        second = client.get("/api/mini/map/points", params=params)
        state = client.get("/_debug/cache").json()

    assert first.status_code == 200, first.text
    assert first.json() == second.json()
    assert first.json()["items"][0]["street_code"] == "S001"
    assert state["backend"] == "redis"
    assert state["misses"] == 1
    assert state["hits"] == 1
    assert state["entries"] == 1
    keys = list(cache.client.scan_iter(match=f"{cache.prefix}*"))
    assert len(keys) == 1
    ttl = cache.client.ttl(keys[0])
    assert 0 < ttl <= 300
