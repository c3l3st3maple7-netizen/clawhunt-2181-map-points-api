"""bbox contract: malformed, out of range, and the exact 2.0° boundary."""

from __future__ import annotations

import pytest

ENDPOINT = "/api/mini/map/points"


def get(client, bbox: str | None, **params):
    query = dict(params)
    if bbox is not None:
        query["bbox"] = bbox
    return client.get(ENDPOINT, params=query)


def assert_error(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["detail"] == code
    assert body["message"]


def test_span_exactly_two_degrees_is_accepted(client):
    response = get(client, "121.0,31.0,123.0,33.0")
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "truncated": False}


def test_longitude_span_one_ulp_over_two_degrees_is_422(client):
    response = get(client, "121.0,31.0,123.0000000001,33.0")
    assert_error(response, 422, "BBOX_TOO_LARGE")


def test_latitude_span_over_two_degrees_is_422(client):
    response = get(client, "121.0,31.0,122.0,33.0000000001")
    assert_error(response, 422, "BBOX_TOO_LARGE")


def test_inverted_longitude_is_422(client):
    assert_error(get(client, "122.0,31.0,121.0,32.0"), 422, "BBOX_MALFORMED")


def test_inverted_latitude_is_422(client):
    assert_error(get(client, "121.0,32.0,122.0,31.0"), 422, "BBOX_MALFORMED")


def test_zero_span_is_422(client):
    assert_error(get(client, "121.0,31.0,121.0,31.0"), 422, "BBOX_MALFORMED")


def test_missing_bbox_is_422(client):
    assert_error(get(client, None), 422, "VALIDATION_ERROR")


@pytest.mark.parametrize(
    "value",
    [
        "121.0,31.0,122.0",
        "121.0,31.0,122.0,32.0,33.0",
        "121.0,31.0,122.0,",
        "a,31.0,122.0,32.0",
        "nan,31.0,122.0,32.0",
        "121.0,inf,122.0,32.0",
        "-inf,31.0,122.0,32.0",
    ],
)
def test_malformed_values_are_422(client, value):
    assert_error(get(client, value), 422, "BBOX_MALFORMED")


def test_longitude_out_of_range_is_422(client):
    assert_error(get(client, "-181.0,31.0,-179.0,32.0"), 422, "BBOX_OUT_OF_RANGE")


def test_latitude_out_of_range_is_422(client):
    assert_error(get(client, "121.0,-91.0,122.0,-90.0"), 422, "BBOX_OUT_OF_RANGE")


def test_whitespace_is_tolerated(client):
    response = get(client, " 121.0 , 31.0 , 122.0 , 32.0 ")
    assert response.status_code == 200, response.text


def test_both_axes_checked_independently(client):
    # lng span is fine, lat span is not
    assert_error(get(client, "121.0,31.0,122.0,33.5"), 422, "BBOX_TOO_LARGE")
    # lat span is fine, lng span is not
    assert_error(get(client, "121.0,31.0,123.5,32.0"), 422, "BBOX_TOO_LARGE")
