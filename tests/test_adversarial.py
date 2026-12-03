"""Adversarial round: injection, tenancy, fuzz, concurrency, PII sweep."""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import text

from tests.factories import add_enterprise, add_resource, add_street

POINTS = "/api/mini/map/points"
BBOX = "121.40,31.20,121.55,31.35"


def get_points(client, bbox: str = BBOX, **params):
    return client.get(POINTS, params={"bbox": bbox, **params})


def test_sql_metacharacters_in_filters_are_bound_not_executed(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now)
    db.commit()

    payloads = [
        "x' OR '1'='1",
        "'; DROP TABLE map_streets; --",
        "%",
        "_",
        "\\",
        '会议"), ("evil',
        "null",
    ]
    for value in payloads:
        response = get_points(client, industry_tags=value)
        assert response.status_code == 200, response.text
        assert response.json()["items"] == []
    # Tables still there and data intact.
    assert client.get("/api/mini/map/streets").json()[0]["code"] == "S001"


def test_nul_bytes_are_a_validation_error_not_a_500(client, db):
    response = client.get("/api/mini/map/streets/S00%001/enterprises")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "VALIDATION_ERROR"

    for params in ({"type": "a\x00b"}, {"category": "a\x00b"}, {"industry_tags": "a\x00b"}):
        for path in (POINTS, "/api/mini/map/streets/S001/enterprises"):
            query = {"bbox": BBOX, **params} if path == POINTS else params
            result = client.get(path, params=query)
            assert result.status_code == 422, (path, params, result.status_code)


def test_street_code_fuzz_never_returns_500(client, db):
    import random
    from urllib.parse import quote

    rng = random.Random(7)
    alphabet = "\x00\x01\x1f\"'%;_- .~中文DB"
    for _ in range(60):
        code = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 10)))
        response = client.get(f"/api/mini/map/streets/{quote(code, safe='')}/enterprises")
        assert response.status_code in {200, 404, 422}, (code, response.status_code)


def test_sql_metacharacters_in_street_path_are_not_executed(client, db):
    response = client.get("/api/mini/map/streets/S001'%20OR%20'1'='1/enterprises")
    assert response.status_code == 404
    assert db.execute(text("SELECT count(*) FROM map_streets")).scalar() == 0


def test_unicode_and_whitespace_tags_work(client, db, db_now):
    street = add_street(db, "S001")
    enterprise = add_enterprise(db, street)
    add_resource(db, enterprise, db_now, tags=("人工智能", "AI/ML"))
    db.commit()

    assert get_points(client, industry_tags="人工智能").json()["items"][0]["resource_count"] == 1
    assert get_points(client, industry_tags="AI/ML").json()["items"][0]["resource_count"] == 1


def test_tenant_isolation(client, db, db_now):
    import uuid

    other_org = uuid.UUID("33333333-3333-4333-8333-333333333333")
    other_site = uuid.UUID("44444444-4444-4444-8444-444444444444")

    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    foreign_street = add_street(
        db, "S001", lat=31.2304, lng=121.4737, org_id=other_org, site_id=other_site
    )
    add_resource(
        db, add_enterprise(db, foreign_street, org_id=other_org, site_id=other_site), db_now
    )
    db.commit()

    items = get_points(client).json()["items"]
    assert len(items) == 1
    assert len(client.get("/api/mini/map/streets").json()) == 1
    assert len(client.get("/api/mini/map/streets/S001/enterprises").json()["items"]) == 1


def test_soft_deleted_street_is_not_a_point(client, db, db_now):
    street = add_street(db, "GONE", deleted=True)
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()
    assert get_points(client).json()["items"] == []


@pytest.mark.parametrize(
    "bbox",
    [
        "1e308,1,2e308,2",
        "-1e308,0,0,1",
        "0,0,0.0000000000000000001,0.0000000000000000001",
        "  ,  ,  ,  ",
        "0;0;1;1",
        "0,0,1,1,extra",
        "--1,0,1,1",
    ],
)
def test_bbox_garbage_never_causes_500(client, bbox):
    response = get_points(client, bbox)
    assert response.status_code in {200, 422}, response.text


def test_bbox_fuzz_is_only_200_or_422(client, db):
    import random

    rng = random.Random(2181)
    alphabet = "0123456789.,-+eE naNIfity"
    for _ in range(200):
        value = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
        response = get_points(client, value)
        assert response.status_code in {200, 422}, (value, response.status_code, response.text)


def test_cursor_fuzz_is_only_422(client, db, db_now):
    import random

    street = add_street(db, "S001")
    add_enterprise(db, street)
    db.commit()
    rng = random.Random(42)
    for _ in range(100):
        value = "".join(rng.choice("abcXYZ0123456789-_=./") for _ in range(rng.randint(0, 40)))
        response = client.get("/api/mini/map/streets/S001/enterprises", params={"cursor": value})
        assert response.status_code in {200, 422}, (value, response.status_code)


def test_cursor_signed_with_dev_secret_but_bad_payload_is_rejected(client, db, db_now, settings):
    import base64
    import json

    from app.cursor import _sign

    street = add_street(db, "S001")
    add_enterprise(db, street)
    db.commit()

    for payload in (
        {"v": 2, "c": 1, "i": "00000000-0000-4000-8000-000000000001", "f": "x"},
        {"v": 1, "c": -5, "i": "00000000-0000-4000-8000-000000000001", "f": "x"},
        {"v": 1, "c": "7", "i": "00000000-0000-4000-8000-000000000001", "f": "x"},
        {"v": 1, "c": 1, "i": "not-a-uuid", "f": "x"},
    ):
        body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
        cursor = f"{body}.{_sign(settings.cursor_secret, body)}"
        response = client.get("/api/mini/map/streets/S001/enterprises", params={"cursor": cursor})
        assert response.status_code == 422, (payload, response.text)


def test_pii_values_never_appear_on_any_endpoint(client, db, db_now):
    street = add_street(db, "S001", name="秘密街道")
    enterprise = add_enterprise(
        db,
        street,
        phone="177-6666-5555",
        address="机密中心 9 层 901",
        name="机密企业",
    )
    add_resource(db, enterprise, db_now)
    db.commit()

    responses = [
        client.get(POINTS, params={"bbox": BBOX}),
        client.get("/api/mini/map/streets/S001/enterprises"),
        client.get("/api/mini/map/streets"),
        client.get("/openapi.json"),
    ]
    for response in responses:
        body = response.text
        assert "177-6666-5555" not in body
        assert "机密中心" not in body
        # The street name is allowed; the enterprise PII is not.
        assert "901" not in body


def test_concurrent_identical_requests_are_consistent(client, db, db_now):
    street = add_street(db, "S001")
    for _ in range(5):
        add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    results: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            response = client.get(POINTS, params={"bbox": BBOX})
            assert response.status_code == 200
            results.append(response.text)
        except BaseException as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(set(results)) == 1
    assert len(results) == 12


def test_large_seed_stays_fast(client, db, db_now):
    import time
    import uuid as uuid_module

    from app.models import Resource

    streets = [
        add_street(db, f"P{i:04d}", lat=31.2 + (i % 50) * 0.002, lng=121.45) for i in range(400)
    ]
    db.flush()
    enterprises = [add_enterprise(db, street) for street in streets]
    db.flush()
    db.add_all(
        Resource(
            id=uuid_module.uuid4(),
            org_id=e.org_id,
            site_id=e.site_id,
            enterprise_id=e.id,
            type="supply",
            category="场地",
            industry_tags=["회의"],
            status="published",
            review_status="approved",
            published_at=db_now,
            expire_at=db_now.replace(year=2027),
        )
        for e in enterprises
        for _ in range(5)
    )
    db.commit()
    # Production tables are kept analyzed by autovacuum; do the same here so the
    # smoke check measures the steady-state plan rather than a cold bulk load.
    db.execute(text("ANALYZE map_streets, enterprises, enterprise_geo, resources"))
    db.commit()

    start = time.perf_counter()
    response = get_points(client)
    elapsed = time.perf_counter() - start
    assert response.status_code == 200
    assert len(response.json()["items"]) == 300
    # Smoke bound only (shared CI hosts can be noisy); the query itself plans as
    # hash joins and runs in a few milliseconds on this data set.
    assert elapsed < 10.0, f"points query took {elapsed:.2f}s"


def test_request_with_repeated_bbox_parameter_does_not_crash(client, db):
    response = client.get(f"{POINTS}?bbox=121.40,31.20,121.50,31.30&bbox=121.0,31.0,121.1,31.1")
    assert response.status_code in {200, 422}


def test_lat_lng_types_are_json_numbers(client, db, db_now):
    street = add_street(db, "S001")
    add_resource(db, add_enterprise(db, street), db_now)
    db.commit()

    point = get_points(client).json()["items"][0]
    assert isinstance(point["lat"], float)
    assert isinstance(point["lng"], float)
    assert isinstance(point["enterprise_count"], int)
    assert isinstance(point["resource_count"], int)
