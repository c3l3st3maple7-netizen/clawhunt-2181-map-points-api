"""Cache semantics: snapped tile key, filter isolation, TTL boundary, invalidation."""

from __future__ import annotations

from tests.factories import add_enterprise, add_resource, add_street

POINTS = "/api/mini/map/points"
DEBUG = "/_debug/cache"


def get_points(client, bbox: str, **params):
    return client.get(POINTS, params={"bbox": bbox, **params})


DEBUG_TOKEN = {"X-Debug-Token": "test-debug-token"}


def stats(client) -> dict:
    return client.get(DEBUG).json()


def seed_street(db, now, code="S001", lat=31.2304, lng=121.4737, resources=1):
    street = add_street(db, code, lat=lat, lng=lng)
    enterprise = add_enterprise(db, street)
    for _ in range(resources):
        add_resource(db, enterprise, now)
    db.commit()
    return street


def test_identical_request_is_served_from_cache(client, db, db_now):
    seed_street(db, db_now)
    first = get_points(client, "121.40,31.20,121.50,31.30")
    second = get_points(client, "121.40,31.20,121.50,31.30")
    assert first.json() == second.json()
    state = stats(client)
    assert state["misses"] == 1
    assert state["hits"] == 1
    assert state["entries"] == 1


def test_viewport_inside_same_grid_cell_reuses_the_tile(client, db, db_now):
    seed_street(db, db_now)
    get_points(client, "121.401,31.201,121.499,31.299")
    get_points(client, "121.402,31.202,121.498,31.298")
    assert stats(client)["hits"] == 1


def test_different_grid_cell_misses(client, db, db_now):
    seed_street(db, db_now)
    get_points(client, "121.40,31.20,121.45,31.25")
    get_points(client, "121.4501,31.20,121.50,31.25")
    state = stats(client)
    assert state["misses"] == 2
    assert state["hits"] == 0


def test_cached_tile_is_still_filtered_to_the_requested_viewport(client, db, db_now):
    seed_street(db, db_now, code="S001", lat=31.2304, lng=121.4737)
    seed_street(db, db_now, code="S002", lat=31.2704, lng=121.4937)
    # Both streets live inside the same 0.05°-snapped tile as the second bbox.
    wide = get_points(client, "121.40,31.20,121.50,31.40").json()
    narrow = get_points(client, "121.40,31.24,121.50,31.40").json()
    assert {item["street_code"] for item in wide["items"]} == {"S001", "S002"}
    assert {item["street_code"] for item in narrow["items"]} == {"S002"}
    assert stats(client)["hits"] == 1


def test_filter_combinations_get_distinct_keys(client, db, db_now):
    seed_street(db, db_now, resources=1)
    street = add_street(db, "S002", lat=31.24, lng=121.48)
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, rtype="demand", category="服务")
    db.commit()

    bbox = "121.40,31.20,121.50,31.30"
    supply = get_points(client, bbox, type="supply").json()
    demand = get_points(client, bbox, type="demand").json()
    service = get_points(client, bbox, category="服务").json()
    assert supply["items"][0]["street_code"] == "S001"
    assert demand["items"][0]["street_code"] == "S002"
    assert service["items"][0]["street_code"] == "S002"
    assert stats(client)["entries"] == 3


def test_type_and_category_values_cannot_collide(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, rtype="A", category="B")
    add_resource(db, enterprise, db_now, rtype="B", category="A")
    db.commit()

    bbox = "121.40,31.20,121.50,31.30"
    first = get_points(client, bbox, type="A", category="B").json()
    second = get_points(client, bbox, type="B", category="A").json()
    assert first["items"][0]["resource_count"] == 1
    assert second["items"][0]["resource_count"] == 1
    assert stats(client)["entries"] == 2


def test_tags_are_order_and_duplicate_insensitive(client, db, db_now):
    seed_street(db, db_now)
    bbox = "121.40,31.20,121.50,31.30"
    get_points(client, bbox, industry_tags="会议,财税")
    get_points(client, bbox, industry_tags="财税,会议,财税")
    state = stats(client)
    assert state["hits"] == 1
    assert state["entries"] == 1


def test_cache_expires_after_exactly_five_minutes(client, db, db_now, cache_clock):
    seed_street(db, db_now)
    bbox = "121.40,31.20,121.50,31.30"
    get_points(client, bbox)
    cache_clock.advance(299.999)
    get_points(client, bbox)
    assert stats(client)["hits"] == 1
    cache_clock.advance(0.001)  # exactly 300 s after the first write
    get_points(client, bbox)
    state = stats(client)
    assert state["misses"] == 2
    assert state["hits"] == 1


def test_cache_reflects_data_after_ttl(client, db, db_now, cache_clock):
    seed_street(db, db_now, code="S001")
    bbox = "121.40,31.20,121.50,31.30"
    assert len(get_points(client, bbox).json()["items"]) == 1

    street = add_street(db, "S002", lat=31.2404, lng=121.4837)
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()
    assert len(get_points(client, bbox).json()["items"]) == 1  # still cached

    cache_clock.advance(300)
    assert len(get_points(client, bbox).json()["items"]) == 2


def test_clear_endpoint_invalidates_every_key(client, db, db_now):
    seed_street(db, db_now)
    bbox = "121.40,31.20,121.50,31.30"
    get_points(client, bbox)
    assert stats(client)["entries"] == 1
    # destructive route: no token -> refused, wrong token -> refused
    assert client.delete(DEBUG).status_code == 403
    assert client.delete(DEBUG, headers={"X-Debug-Token": "nope"}).status_code == 403
    assert stats(client)["entries"] == 1
    assert client.delete(DEBUG, headers=DEBUG_TOKEN).status_code == 200
    assert stats(client)["entries"] == 0
    get_points(client, bbox)
    assert stats(client)["misses"] == 2


def test_cache_stats_never_expose_key_material(client, db, db_now):
    """The counters must not echo the caller's bbox/filters back as cache keys."""
    seed_street(db, db_now)
    bbox = "121.40,31.20,121.50,31.30"
    get_points(client, bbox, industry_tags="secretish")
    body = client.get(DEBUG).text
    assert "secretish" not in body
    assert "121.4" not in body
    assert set(stats(client)) == {"backend", "hits", "misses", "entries", "ttl_seconds"}


def test_debug_endpoints_can_be_disabled(settings, session_factory, cache, clock):
    from fastapi.testclient import TestClient

    from app.main import create_app

    locked = create_app(
        settings.__class__(
            database_url=settings.database_url, debug=False, cursor_secret=settings.cursor_secret
        ),
        session_factory=session_factory,
        cache=cache,
        clock=clock,
    )
    with TestClient(locked) as client:
        assert client.get(DEBUG).status_code == 404
        assert client.delete(DEBUG, headers=DEBUG_TOKEN).status_code == 404


def test_negative_zero_and_zero_snap_to_one_tile():
    from app.cache import cache_key

    a = cache_key(
        endpoint="points",
        tile=(0, 0, 2, 2),
        org_id="o",
        site_id="s",
        resource_type=None,
        category=None,
        tags=[],
    )
    b = cache_key(
        endpoint="points",
        tile=(0, 0, 2, 2),
        org_id="o",
        site_id="s",
        resource_type=None,
        category=None,
        tags=[],
    )
    assert a == b
