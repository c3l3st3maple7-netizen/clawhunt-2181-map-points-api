"""Ticket-shape contract: the exact request/response shapes the ticket shows.

The four acceptance criteria are covered elsewhere; this module pins the parts
of the ticket that a client would hit literally, e.g. the empty filter
parameters and the empty cursor in the documented URLs.
"""

from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.factories import add_enterprise, add_resource, add_street

POINTS = "/api/mini/map/points"
BBOX = "121.40,31.20,121.55,31.35"


def test_empty_filter_parameters_are_accepted_as_the_ticket_url_shows(client, db, db_now):
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    unfiltered = client.get(POINTS, params={"bbox": BBOX})
    empty = client.get(
        POINTS,
        params={"bbox": BBOX, "type": "", "category": "", "industry_tags": ""},
    )
    assert empty.status_code == 200, empty.text
    assert empty.json() == unfiltered.json()


def test_empty_cursor_is_the_first_page(client, db, db_now):
    street = add_street(db, "S001")
    for _ in range(12):
        add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    endpoint = "/api/mini/map/streets/S001/enterprises"
    first = client.get(endpoint, params={"cursor": ""})
    assert first.status_code == 200, first.text
    assert len(first.json()["items"]) == 10
    assert client.get(endpoint).json() == first.json()


def test_points_envelope_only_carries_items_and_truncated(client, db, db_now):
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    body = client.get(POINTS, params={"bbox": BBOX}).json()
    assert set(body) == {"items", "truncated"}
    assert set(body["items"][0]) == {
        "street_code",
        "street_name",
        "lat",
        "lng",
        "enterprise_count",
        "resource_count",
    }


def test_two_degree_square_is_accepted_on_both_axes_and_edges_are_inclusive(client, db, db_now):
    # Exactly 2.0° on longitude and latitude; the far corner street is inside.
    corner = add_street(db, "S900", lat=33.0, lng=123.0)
    add_resource(db, add_enterprise(db, corner), db_now)
    db.commit()

    response = client.get(POINTS, params={"bbox": "121.0,31.0,123.0,33.0"})
    assert response.status_code == 200, response.text
    assert [item["street_code"] for item in response.json()["items"]] == ["S900"]


def test_unknown_filter_value_is_empty_result_not_an_error(client, db, db_now):
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    for params in (
        {"type": "nope"},
        {"category": "nope"},
        {"industry_tags": "nope"},
    ):
        response = client.get(POINTS, params={"bbox": BBOX, **params})
        assert response.status_code == 200, response.text
        assert response.json()["items"] == []
    cards = client.get("/api/mini/map/streets/S001/enterprises", params={"type": "nope"})
    assert cards.status_code == 200
    assert cards.json()["items"] == []


def test_street_code_lookup_is_case_sensitive(client, db, db_now):
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    assert client.get("/api/mini/map/streets/s001/enterprises").status_code == 404
    assert client.get("/api/mini/map/streets/S001/enterprises").status_code == 200


def test_cards_project_the_stored_values_one_to_one(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(
        db,
        street,
        name="虚构品牌",
        tags=("制造", "智能硬件"),
        level="premium",
        verified=True,
    )
    add_resource(db, enterprise, db_now)
    db.commit()

    card = client.get("/api/mini/map/streets/S001/enterprises").json()["items"][0]
    assert card["id"] == str(enterprise.id)
    assert card["short_name"] == "虚构品牌"
    assert card["logo_url"] == enterprise.logo_url
    assert card["industry_tags"] == ["制造", "智能硬件"]
    assert card["member_level"] == "premium"
    assert card["verified"] is True


def test_dictionary_is_a_plain_array_as_the_ticket_returns(client, db):
    add_street(db, "S002", name="二路", district="乙区")
    add_street(db, "S001", name="一路", district="甲区")
    db.commit()

    body = client.get("/api/mini/map/streets").json()
    assert isinstance(body, list)
    assert [item["code"] for item in body] == ["S001", "S002"]
    assert set(body[0]) == {"code", "name", "district_name"}


def test_the_300_point_cap_cannot_be_configured_upward():
    secret = "test-cursor-secret-0123456789"
    db = "postgresql+psycopg://test/test"
    Settings(max_points=300, cursor_secret=secret, database_url=db).validate()
    Settings(max_points=50, cursor_secret=secret, database_url=db).validate()
    for invalid in (0, 301, 10_000):
        with pytest.raises(ValueError):
            Settings(max_points=invalid, cursor_secret=secret, database_url=db).validate()


def test_page_size_ceiling_comes_from_configuration(
    settings, session_factory, cache, clock, db, db_now
):
    street = add_street(db, "S001")
    for _ in range(8):
        add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    app = create_app(
        dataclasses.replace(settings, max_page_size=5, default_page_size=5),
        session_factory=session_factory,
        cache=cache,
        clock=clock,
    )
    endpoint = "/api/mini/map/streets/S001/enterprises"
    with TestClient(app) as client:
        assert client.get(endpoint, params={"limit": 5}).status_code == 200
        over = client.get(endpoint, params={"limit": 6})
        assert over.status_code == 422, over.text
        assert over.json()["detail"] == "VALIDATION_ERROR"
        assert len(client.get(endpoint).json()["items"]) == 5
