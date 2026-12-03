"""Street dictionary endpoint."""

from __future__ import annotations

from tests.factories import add_street

ENDPOINT = "/api/mini/map/streets"


def test_dictionary_returns_code_name_district(client, db):
    add_street(db, "S002", name="虚构二路", district="样例区")
    add_street(db, "S001", name="虚构一路", district="虚构区")
    db.commit()

    body = client.get(ENDPOINT).json()
    assert body == [
        {"code": "S001", "name": "虚构一路", "district_name": "虚构区"},
        {"code": "S002", "name": "虚构二路", "district_name": "样例区"},
    ]


def test_dictionary_excludes_soft_deleted_streets(client, db):
    add_street(db, "S001")
    add_street(db, "S099", deleted=True)
    db.commit()

    codes = [item["code"] for item in client.get(ENDPOINT).json()]
    assert codes == ["S001"]


def test_dictionary_is_empty_when_no_streets(client, db):
    assert client.get(ENDPOINT).json() == []


def test_dictionary_has_exactly_three_fields(client, db):
    add_street(db, "S001")
    db.commit()
    item = client.get(ENDPOINT).json()[0]
    assert set(item) == {"code", "name", "district_name"}
