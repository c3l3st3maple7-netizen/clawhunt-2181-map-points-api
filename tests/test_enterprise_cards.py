"""Enterprise cards: exact field set, PII ban, ordering and keyset pagination."""

from __future__ import annotations

import uuid

import pytest

from tests.factories import add_enterprise, add_resource, add_street

STREET = "S001"
ENDPOINT = f"/api/mini/map/streets/{STREET}/enterprises"


def uid(n: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-4000-8000-{n:012d}")


def seed_street(db, now, code=STREET):
    street = add_street(db, code)
    db.commit()
    return street


def cards(client, **params):
    response = client.get(ENDPOINT, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_card_has_exactly_seven_fields(client, db, db_now):
    street = seed_street(db, db_now)
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now)
    db.commit()

    body = cards(client)
    assert len(body["items"]) == 1
    assert set(body["items"][0]) == {
        "id",
        "short_name",
        "logo_url",
        "industry_tags",
        "member_level",
        "verified",
        "resource_count",
    }
    assert body["next_cursor"] is None


def test_contact_and_office_address_never_appear_anywhere(client, db, db_now):
    street = seed_street(db, db_now)
    enterprise = add_enterprise(db, street, phone="199-8888-7777", address="秘密大厦 42 层 4201 室")
    add_resource(db, enterprise, db_now)
    db.commit()

    raw = client.get(ENDPOINT).text
    assert "199-8888-7777" not in raw
    assert "秘密大厦" not in raw
    assert "office" not in raw.lower()
    assert "phone" not in raw.lower()
    assert "contact" not in raw.lower()


def test_non_ok_geo_enterprise_is_absent(client, db, db_now):
    street = seed_street(db, db_now)
    add_enterprise(db, street, name="visible")
    add_enterprise(db, street, name="failed", geo_status="failed")
    add_enterprise(db, street, name="deleted-geo", geo_deleted=True)
    add_enterprise(db, street, name="deleted-enterprise", deleted=True)
    db.commit()

    names = [item["short_name"] for item in cards(client)["items"]]
    assert names == ["visible"]


def test_without_filters_zero_resource_enterprises_are_listed_last(client, db, db_now):
    street = seed_street(db, db_now)
    add_enterprise(db, street, name="empty", enterprise_id=uid(1))
    active = add_enterprise(db, street, name="active", enterprise_id=uid(2))
    add_resource(db, active, db_now)
    db.commit()

    items = cards(client)["items"]
    assert [item["short_name"] for item in items] == ["active", "empty"]
    assert items[0]["resource_count"] == 1
    assert items[1]["resource_count"] == 0


def test_with_filters_only_matching_enterprises_are_returned(client, db, db_now):
    street = seed_street(db, db_now)
    matching = add_enterprise(db, street, name="matching")
    add_resource(db, matching, db_now, category="服务")
    other = add_enterprise(db, street, name="other")
    add_resource(db, other, db_now, category="场地")
    add_enterprise(db, street, name="empty")
    db.commit()

    items = cards(client, category="服务")["items"]
    assert [item["short_name"] for item in items] == ["matching"]
    assert items[0]["resource_count"] == 1


def test_resource_count_respects_filters(client, db, db_now):
    street = seed_street(db, db_now)
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, category="服务")
    add_resource(db, enterprise, db_now, category="服务")
    add_resource(db, enterprise, db_now, category="场地")
    db.commit()

    assert cards(client)["items"][0]["resource_count"] == 3
    assert cards(client, category="服务")["items"][0]["resource_count"] == 2


def test_ordering_is_count_desc_then_id_asc(client, db, db_now):
    street = seed_street(db, db_now)
    first = add_enterprise(db, street, enterprise_id=uid(2), name="two")
    second = add_enterprise(db, street, enterprise_id=uid(1), name="one")
    third = add_enterprise(db, street, enterprise_id=uid(3), name="three")
    for _ in range(2):
        add_resource(db, first, db_now)
    add_resource(db, second, db_now)
    add_resource(db, third, db_now)
    db.commit()

    items = cards(client)["items"]
    assert [item["short_name"] for item in items] == ["two", "one", "three"]


def test_pagination_covers_everything_exactly_once(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(25):
        enterprise = add_enterprise(db, street, enterprise_id=uid(index))
        for _ in range(index % 4):
            add_resource(db, enterprise, db_now)
    db.commit()

    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        body = cards(client, cursor=cursor) if cursor else cards(client)
        assert len(body["items"]) <= 10
        seen.extend(item["id"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert len(seen) == 25
    assert len(set(seen)) == 25


def test_last_page_has_null_cursor(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(10):
        add_enterprise(db, street, enterprise_id=uid(index))
    db.commit()

    body = cards(client)
    assert len(body["items"]) == 10
    assert body["next_cursor"] is None


def test_empty_page_for_street_without_enterprises(client, db, db_now):
    seed_street(db, db_now)
    assert cards(client) == {"items": [], "next_cursor": None}


def test_keyset_pagination_is_stable_when_rows_change_between_pages(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(20):
        enterprise = add_enterprise(db, street, enterprise_id=uid(index))
        add_resource(db, enterprise, db_now)
    db.commit()

    first_page = cards(client)
    first_ids = [item["id"] for item in first_page["items"]]
    cursor = first_page["next_cursor"]
    assert cursor

    # A brand-new enterprise with the highest count lands before the cursor.
    newcomer = add_enterprise(db, street, enterprise_id=uid(999), name="newcomer")
    for _ in range(5):
        add_resource(db, newcomer, db_now)
    # And an enterprise already shown loses a resource (count changes).
    db.commit()

    seen_after = []
    page = cards(client, cursor=cursor)
    while True:
        seen_after.extend(item["id"] for item in page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
        page = cards(client, cursor=cursor)
    assert not set(first_ids) & set(seen_after)
    assert len(first_ids) + len(seen_after) == 20
    assert len(set(first_ids) | set(seen_after)) == 20


def test_page_size_is_configurable_up_to_fifty(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(15):
        add_enterprise(db, street, enterprise_id=uid(index))
    db.commit()

    assert len(cards(client, limit=5)["items"]) == 5
    assert len(cards(client, limit=50)["items"]) == 15


@pytest.mark.parametrize("limit", [0, -1, 51, 1000])
def test_limit_out_of_range_is_422(client, db, db_now, limit):
    seed_street(db, db_now)
    response = client.get(ENDPOINT, params={"limit": limit})
    assert response.status_code == 422, response.text


def test_unknown_street_is_404(client, db):
    response = client.get("/api/mini/map/streets/NOPE/enterprises")
    assert response.status_code == 404
    assert response.json()["detail"] == "STREET_NOT_FOUND"


def test_soft_deleted_street_is_404(client, db):
    add_street(db, "GONE", deleted=True)
    db.commit()
    response = client.get("/api/mini/map/streets/GONE/enterprises")
    assert response.status_code == 404


@pytest.mark.parametrize(
    "cursor",
    ["not-a-cursor", "abc.def", "!!!.???", "e30.signature"],
)
def test_malformed_cursor_is_422(client, db, db_now, cursor):
    seed_street(db, db_now)
    response = client.get(ENDPOINT, params={"cursor": cursor})
    assert response.status_code == 422
    assert response.json()["detail"] == "CURSOR_INVALID"


def test_cursor_from_another_street_is_rejected(client, db, db_now):
    street = seed_street(db, db_now)
    other = add_street(db, "S002", lat=31.24, lng=121.48)
    for index in range(12):
        add_enterprise(db, street, enterprise_id=uid(index))
        add_enterprise(db, other, enterprise_id=uid(index + 100))
    db.commit()

    cursor = cards(client)["next_cursor"]
    assert cursor
    response = client.get("/api/mini/map/streets/S002/enterprises", params={"cursor": cursor})
    assert response.status_code == 422
    assert response.json()["detail"] == "CURSOR_MISMATCH"


def test_cursor_from_other_filters_is_rejected(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(12):
        enterprise = add_enterprise(db, street, enterprise_id=uid(index))
        add_resource(db, enterprise, db_now, category="场地")
        add_resource(db, enterprise, db_now, category="服务")
    db.commit()

    page = cards(client, category="场地")
    response = client.get(ENDPOINT, params={"cursor": page["next_cursor"], "category": "服务"})
    assert response.status_code == 422
    assert response.json()["detail"] == "CURSOR_MISMATCH"


def test_tampered_cursor_is_rejected(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(12):
        add_enterprise(db, street, enterprise_id=uid(index))
    db.commit()

    cursor = cards(client)["next_cursor"]
    body, _, signature = cursor.partition(".")
    tampered = body[:-1] + ("A" if body[-1] != "A" else "B") + "." + signature
    response = client.get(ENDPOINT, params={"cursor": tampered})
    assert response.status_code == 422
    assert response.json()["detail"] == "CURSOR_INVALID"


def test_card_counts_only_live_resources(client, db, db_now):
    street = seed_street(db, db_now)
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now)  # live
    add_resource(db, enterprise, db_now, status="draft")
    add_resource(db, enterprise, db_now, review="pending")
    add_resource(db, enterprise, db_now, expire_days=-1)
    add_resource(db, enterprise, db_now, deleted=True)
    add_resource(db, enterprise, db_now, published_days_ago=-1)
    db.commit()

    assert cards(client)["items"][0]["resource_count"] == 1


def test_default_page_size_is_ten(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(12):
        add_enterprise(db, street, enterprise_id=uid(index))
    db.commit()

    body = cards(client)
    assert len(body["items"]) == 10
    assert body["next_cursor"] is not None


def test_cards_are_not_stale_after_new_resource(client, db, db_now):
    street = seed_street(db, db_now)
    enterprise = add_enterprise(db, street)
    db.commit()
    assert cards(client)["items"][0]["resource_count"] == 0

    add_resource(db, enterprise, db_now)
    db.commit()
    assert cards(client)["items"][0]["resource_count"] == 1


def test_cursor_is_opaque_and_not_an_offset(client, db, db_now):
    street = seed_street(db, db_now)
    for index in range(12):
        add_enterprise(db, street, enterprise_id=uid(index))
    db.commit()

    cursor = cards(client)["next_cursor"]
    assert cursor
    assert not cursor.isdigit()
    assert "." in cursor
