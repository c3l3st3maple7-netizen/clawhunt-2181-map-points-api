"""Street point aggregation: geo status, live resources, count math, coordinates."""

from __future__ import annotations

import uuid

import pytest

from tests.factories import add_enterprise, add_resource, add_street

ENDPOINT = "/api/mini/map/points"
BBOX = "121.40,31.20,121.55,31.35"


def get_points(client, bbox: str = BBOX, **params):
    return client.get(ENDPOINT, params={"bbox": bbox, **params})


def by_code(body: dict) -> dict[str, dict]:
    return {item["street_code"]: item for item in body["items"]}


def seed_two_streets(db, now):
    s1 = add_street(db, "S001", lat=31.2304, lng=121.4737)
    s2 = add_street(db, "S002", lat=31.2504, lng=121.4937)
    e1 = add_enterprise(db, s1, name="虚构甲")
    add_resource(db, e1, now, category="场地", tags=("会议",))
    add_resource(db, e1, now, category="场地", tags=("发布",))
    add_resource(db, e1, now, category="服务", tags=("财税",))
    e2 = add_enterprise(db, s2, name="虚构乙")
    add_resource(db, e2, now, category="服务", tags=("财税",))
    db.commit()
    return s1, s2, e1, e2


def test_counts_are_aggregated_per_street(client, db, db_now):
    seed_two_streets(db, db_now)
    body = get_points(client).json()
    points = by_code(body)
    assert points["S001"]["enterprise_count"] == 1
    assert points["S001"]["resource_count"] == 3
    assert points["S002"]["enterprise_count"] == 1
    assert points["S002"]["resource_count"] == 1


def test_non_ok_geo_enterprise_is_not_counted(client, db, db_now):
    street = add_street(db, "S001")
    add_enterprise(db, street, name="ok-1")
    good = add_enterprise(db, street, name="ok-2")
    add_resource(db, good, db_now)
    failed = add_enterprise(db, street, name="bad", geo_status="failed")
    add_resource(db, failed, db_now)
    add_resource(db, failed, db_now)
    pending = add_enterprise(db, street, name="pending", geo_status="pending")
    add_resource(db, pending, db_now)
    db.commit()

    point = by_code(get_points(client).json())["S001"]
    # Two geo-ok enterprises (ok-1 has nothing on the shelf, ok-2 has one live
    # resource); the failed and pending enterprises contribute to neither count.
    assert point["enterprise_count"] == 2
    assert point["resource_count"] == 1


def test_soft_deleted_enterprise_is_not_counted(client, db, db_now):
    street = add_street(db, "S001")
    alive = add_enterprise(db, street)
    add_resource(db, alive, db_now)
    gone = add_enterprise(db, street, deleted=True)
    add_resource(db, gone, db_now)
    db.commit()

    assert by_code(get_points(client).json())["S001"]["enterprise_count"] == 1


def test_soft_deleted_geo_record_is_not_counted(client, db, db_now):
    street = add_street(db, "S001")
    kept = add_enterprise(db, street)
    add_resource(db, kept, db_now)
    removed_geo = add_enterprise(db, street, geo_deleted=True)
    add_resource(db, removed_geo, db_now)
    db.commit()

    assert by_code(get_points(client).json())["S001"]["enterprise_count"] == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "draft"},
        {"review": "pending"},
        {"review": "rejected"},
        {"status": "offline"},
        {"published_days_ago": -1},  # scheduled for the future
        {"expire_days": -0.01},  # already expired
        {"deleted": True},
    ],
)
def test_inactive_resources_are_not_counted(client, db, db_now, kwargs):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, **kwargs)
    db.commit()

    response = get_points(client)
    assert response.status_code == 200
    # The enterprise still makes the street a member-space point, but nothing is
    # on the shelf, so the resource count is zero.
    point = by_code(response.json())["S001"]
    assert point["enterprise_count"] == 1
    assert point["resource_count"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "draft"},
        {"review": "pending"},
        {"expire_days": -1},
        {"deleted": True},
    ],
)
def test_filtered_view_drops_streets_without_a_matching_resource(client, db, db_now, kwargs):
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now, **kwargs)
    db.commit()

    assert get_points(client).json()["items"][0]["resource_count"] == 0
    assert get_points(client, type="supply").json()["items"] == []


def test_resource_expiring_exactly_now_is_already_expired(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, expire_days=0)
    db.commit()

    assert by_code(get_points(client).json())["S001"]["resource_count"] == 0


def test_resource_published_exactly_now_is_live(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, published_days_ago=0)
    db.commit()

    assert by_code(get_points(client).json())["S001"]["resource_count"] == 1


def test_street_without_any_enterprise_has_no_point(client, db, db_now):
    add_street(db, "S001")
    empty = add_street(db, "S002", lat=31.24, lng=121.48)
    add_enterprise(db, empty, geo_status="failed")
    db.commit()

    assert get_points(client).json()["items"] == []


def test_street_centre_is_used_and_enterprise_coordinates_never_leak(client, db, db_now):
    street = add_street(db, "S001", lat=31.2304, lng=121.4737)
    enterprise = add_enterprise(db, street, ent_lat=12.3456, ent_lng=65.4321)
    add_resource(db, enterprise, db_now)
    db.commit()

    point = by_code(get_points(client).json())["S001"]
    assert point["lat"] == pytest.approx(31.2304)
    assert point["lng"] == pytest.approx(121.4737)
    assert point["lat"] != pytest.approx(12.3456)
    assert point["lng"] != pytest.approx(65.4321)
    assert set(point) == {
        "street_code",
        "street_name",
        "lat",
        "lng",
        "enterprise_count",
        "resource_count",
    }


def test_filters_narrow_counts(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, rtype="supply", category="场地", tags=("会议",))
    add_resource(db, enterprise, db_now, rtype="demand", category="服务", tags=("财税",))
    db.commit()

    assert by_code(get_points(client).json())["S001"]["resource_count"] == 2
    assert by_code(get_points(client, type="demand").json())["S001"]["resource_count"] == 1
    assert by_code(get_points(client, category="服务").json())["S001"]["resource_count"] == 1
    assert by_code(get_points(client, industry_tags="财税").json())["S001"]["resource_count"] == 1
    assert get_points(client, type="supply", category="服务").json()["items"] == []


def test_multiple_tags_match_any(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, tags=("会议",))
    add_resource(db, enterprise, db_now, tags=("财税",))
    add_resource(db, enterprise, db_now, tags=("品牌",))
    db.commit()

    point = by_code(get_points(client, industry_tags="会议,品牌").json())["S001"]
    assert point["resource_count"] == 2


def test_blank_and_duplicate_filters_are_normalised(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, tags=("会议",))
    db.commit()

    for tags in ["", " , ", "会议,会议", " 会议 "]:
        response = get_points(client, industry_tags=tags)
        assert response.status_code == 200, response.text
        assert response.json()["items"][0]["resource_count"] == 1


def test_street_on_bbox_edge_is_included(client, db, db_now):
    edge = add_street(db, "S001", lat=31.20, lng=121.40)
    enterprise = add_enterprise(db, edge)
    add_resource(db, enterprise, db_now)
    outside = add_street(db, "S002", lat=31.35 + 0.0001, lng=121.40)
    add_resource(db, add_enterprise(db, outside), db_now)
    db.commit()

    codes = list(by_code(get_points(client).json()))
    assert codes == ["S001"]


def test_points_are_ordered_by_resource_count_then_code(client, db, db_now):
    for code, resources in [("S003", 1), ("S001", 2), ("S002", 1)]:
        street = add_street(db, code, lat=31.23, lng=121.47)
        enterprise = add_enterprise(db, street)
        for _ in range(resources):
            add_resource(db, enterprise, db_now)
    db.commit()

    codes = [item["street_code"] for item in get_points(client).json()["items"]]
    assert codes == ["S001", "S002", "S003"]


def test_points_are_capped_at_300_with_truncated_flag(client, db, db_now):
    from app.models import Resource

    streets = []
    for index in range(305):
        street = add_street(db, f"T{index:03d}", lat=31.21 + index * 0.0001, lng=121.41)
        streets.append(street)
    db.flush()
    enterprises = []
    for street in streets:
        enterprise = add_enterprise(db, street)
        enterprises.append(enterprise)
    db.flush()
    db.add_all(
        Resource(
            id=uuid.uuid4(),
            org_id=enterprise.org_id,
            site_id=enterprise.site_id,
            enterprise_id=enterprise.id,
            type="supply",
            category="场地",
            industry_tags=["会议"],
            status="published",
            review_status="approved",
            published_at=db_now,
            expire_at=db_now.replace(year=2027),
        )
        for enterprise in enterprises
    )
    db.commit()

    body = get_points(client, bbox="121.40,31.20,121.55,31.35").json()
    assert len(body["items"]) == 300
    assert body["truncated"] is True


def test_exactly_300_points_is_not_truncated(client, db, db_now):
    for index in range(300):
        street = add_street(db, f"U{index:03d}", lat=31.21 + index * 0.0001, lng=121.41)
        enterprise = add_enterprise(db, street)
        add_resource(db, enterprise, db_now)
    db.commit()

    body = get_points(client).json()
    assert len(body["items"]) == 300
    assert body["truncated"] is False


def test_299_points_is_not_truncated(client, db, db_now):
    for index in range(299):
        street = add_street(db, f"V{index:03d}", lat=31.21 + index * 0.0001, lng=121.41)
        enterprise = add_enterprise(db, street)
        add_resource(db, enterprise, db_now)
    db.commit()

    body = get_points(client).json()
    assert len(body["items"]) == 299
    assert body["truncated"] is False


def test_empty_area_returns_empty_list(client, db, db_now):
    street = add_street(db, "S001", lat=31.23, lng=121.47)
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    body = get_points(client, bbox="121.60,31.60,121.70,31.70").json()
    assert body == {"items": [], "truncated": False}
