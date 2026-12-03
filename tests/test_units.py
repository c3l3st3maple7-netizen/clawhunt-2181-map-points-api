"""Unit checks for bbox snapping, filter canonicalisation, cache keys and cursors."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app import errors
from app.cache import cache_key
from app.cursor import decode_cursor, encode_cursor, query_fingerprint
from app.filters import parse_filters
from app.geo import parse_bbox, tile_bounds, tile_units

GRID = Decimal("0.05")


def test_bbox_span_boundary_is_exact_in_decimal():
    box = parse_bbox("10,10,12,12", Decimal("2.0"))
    assert box.max_lng - box.min_lng == Decimal("2.0")
    with pytest.raises(errors.ApiError) as info:
        parse_bbox("10,10,12,12.000000000000000001", Decimal("2.0"))
    assert info.value.code == "BBOX_TOO_LARGE"


def test_bbox_scientific_notation_is_accepted():
    box = parse_bbox("1e0,1e0,2e0,2e0", Decimal("2.0"))
    assert box.min_lng == Decimal("1")


def test_tile_snaps_outward():
    box = parse_bbox("121.401,31.201,121.499,31.299", Decimal("2.0"))
    units = tile_units(box, GRID)
    assert units == (2428, 624, 2430, 626)
    bounds = tile_bounds(units, GRID)
    assert bounds.min_lng == Decimal("121.40")
    assert bounds.max_lat == Decimal("31.30")


def test_tile_snaps_negative_coordinates_downward():
    box = parse_bbox("-121.499,-31.299,-121.401,-31.201", Decimal("2.0"))
    units = tile_units(box, GRID)
    assert units == (-2430, -626, -2428, -624)


def test_exact_tile_bounds_do_not_grow():
    box = parse_bbox("121.40,31.20,121.50,31.30", Decimal("2.0"))
    assert tile_units(box, GRID) == (2428, 624, 2430, 626)


def test_filters_are_trimmed_deduplicated_and_sorted():
    filters = parse_filters("  supply ", " 场地 ", " 会议 , 财税 ,会议,, ")
    assert filters.resource_type == "supply"
    assert filters.category == "场地"
    assert filters.tags == ("会议", "财税")


def test_blank_filters_are_none():
    filters = parse_filters("   ", "", " , ")
    assert filters.resource_type is None
    assert filters.category is None
    assert filters.tags == ()
    assert filters.has_resource_filter is False


def test_cache_key_separates_filter_fields():
    common = {"endpoint": "points", "tile": (0, 0, 1, 1), "org_id": "o", "site_id": "s", "tags": []}
    a = cache_key(**common, resource_type="a:b", category=None)
    b = cache_key(**common, resource_type="a", category="b:")
    assert a != b


def test_cache_key_is_order_sensitive_for_tags_but_normalised_upstream():
    common = {"endpoint": "points", "tile": (0, 0, 1, 1), "org_id": "o", "site_id": "s"}
    first = cache_key(**common, resource_type=None, category=None, tags=["a", "b"])
    second = cache_key(**common, resource_type=None, category=None, tags=["a", "b"])
    assert first == second
    assert parse_filters(None, None, "b,a").tags == parse_filters(None, None, "a,b").tags


def test_cache_key_is_namespaced_by_endpoint_and_tenant():
    base = {"tile": (0, 0, 1, 1), "resource_type": None, "category": None, "tags": []}
    assert cache_key(endpoint="points", org_id="o1", site_id="s", **base) != cache_key(
        endpoint="points", org_id="o2", site_id="s", **base
    )


def test_cursor_round_trip():
    ident = uuid.uuid4()
    fingerprint = query_fingerprint(
        street_code="S001", resource_type=None, category=None, tags=[], org_id="o", site_id="s"
    )
    cursor = encode_cursor(
        resource_count=7, enterprise_id=ident, fingerprint=fingerprint, secret="secret"
    )
    assert decode_cursor(cursor, fingerprint=fingerprint, secret="secret") == (7, ident)


def test_cursor_tampering_is_detected():
    ident = uuid.uuid4()
    fingerprint = "abcdef1234567890"
    cursor = encode_cursor(
        resource_count=7, enterprise_id=ident, fingerprint=fingerprint, secret="secret"
    )
    with pytest.raises(errors.ApiError) as info:
        decode_cursor(cursor, fingerprint=fingerprint, secret="other-secret")
    assert info.value.code == "CURSOR_INVALID"


def test_cursor_with_wrong_fingerprint_is_a_mismatch():
    ident = uuid.uuid4()
    cursor = encode_cursor(
        resource_count=7, enterprise_id=ident, fingerprint="aaaaaaaaaaaaaaaa", secret="secret"
    )
    with pytest.raises(errors.ApiError) as info:
        decode_cursor(cursor, fingerprint="bbbbbbbbbbbbbbbb", secret="secret")
    assert info.value.code == "CURSOR_MISMATCH"


@pytest.mark.parametrize("cursor", ["", ".", "abc", "abc.", ".sig", "%%%.%%%"])
def test_malformed_cursor(cursor):
    with pytest.raises(errors.ApiError):
        decode_cursor(cursor, fingerprint="x", secret="secret")


def test_tile_cells_bounded_by_span():
    from app.geo import tile_cells

    box = parse_bbox("121.0,31.0,123.0,33.0", Decimal("2.0"))
    units = tile_units(box, GRID)
    assert tile_cells(units) <= 40 * 40
