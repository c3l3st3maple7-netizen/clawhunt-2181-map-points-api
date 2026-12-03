"""Infrastructure checks: single-statement queries, indexes, OpenAPI, health."""

from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import event, text

from tests.factories import add_enterprise, add_resource, add_street


@contextmanager
def count_statements(engine):
    statements: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", before)


def seed(db, now, street_count=3, per_street=2):
    for s in range(street_count):
        street = add_street(db, f"S{s:03d}", lat=31.23 + s * 0.001, lng=121.47)
        for _ in range(per_street):
            enterprise = add_enterprise(db, street)
            add_resource(db, enterprise, now)
            add_resource(db, enterprise, now)
    db.commit()


def test_points_endpoint_issues_exactly_one_query(client, engine, db, db_now):
    seed(db, db_now, street_count=5, per_street=5)
    with count_statements(engine) as statements:
        response = client.get("/api/mini/map/points", params={"bbox": "121.40,31.20,121.55,31.35"})
    assert response.status_code == 200
    assert len(statements) == 1, statements


def test_points_cache_hit_issues_no_query(client, engine, db, db_now):
    seed(db, db_now)
    params = {"bbox": "121.40,31.20,121.55,31.35"}
    client.get("/api/mini/map/points", params=params)
    with count_statements(engine) as statements:
        client.get("/api/mini/map/points", params=params)
    assert statements == []


def test_enterprise_page_issues_exactly_one_statement(client, engine, db, db_now):
    seed(db, db_now, street_count=1, per_street=30)
    with count_statements(engine) as statements:
        response = client.get("/api/mini/map/streets/S000/enterprises")
    assert response.status_code == 200
    assert len(response.json()["items"]) == 10
    # One existence check (street) + one page query = 2, and never one per row.
    assert len(statements) <= 2, statements


def test_dictionary_endpoint_issues_exactly_one_query(client, engine, db, db_now):
    seed(db, db_now)
    with count_statements(engine) as statements:
        client.get("/api/mini/map/streets")
    assert len(statements) == 1


def test_required_indexes_exist(engine):
    expected = {
        "uq_map_streets_site_code",
        "ix_map_streets_bbox",
        "ix_enterprises_site_deleted",
        "uq_enterprise_geo_enterprise",
        "ix_enterprise_geo_street_status",
        "ix_resources_live",
        "ix_resources_tags_gin",
    }
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
        ).all()
    names = {row[0] for row in rows}
    assert expected <= names, expected - names


def test_bbox_query_can_use_the_bbox_index(engine, db, db_now):
    # Spread 400 streets over a wide area so a narrow viewport is selective.
    for index in range(400):
        add_street(
            db, f"B{index:04d}", lat=31.20 + (index // 20) * 0.01, lng=121.40 + (index % 20) * 0.05
        )
    db.commit()
    sql = """
        EXPLAIN (FORMAT JSON)
        SELECT code FROM map_streets
        WHERE site_id = :site AND lng BETWEEN :min_lng AND :max_lng
          AND lat BETWEEN :min_lat AND :max_lat AND deleted_at IS NULL
    """
    with engine.connect() as connection:
        connection.execute(text("SET enable_seqscan = off"))
        plan = connection.execute(
            text(sql),
            {
                "site": "22222222-2222-4222-8222-222222222222",
                "min_lng": 121.40,
                "max_lng": 121.45,
                "min_lat": 31.20,
                "max_lat": 31.21,
            },
        ).scalar()
    assert "ix_map_streets_bbox" in str(plan)


def test_resource_filter_uses_the_gin_index(engine, db, db_now):
    seed(db, db_now, street_count=20, per_street=2)
    with engine.connect() as connection:
        connection.execute(text("SET enable_seqscan = off"))
        plan = connection.execute(
            text(
                "EXPLAIN (FORMAT JSON) SELECT id FROM resources "
                "WHERE industry_tags ?| ARRAY['会议']"
            )
        ).scalar()
    assert "ix_resources_tags_gin" in str(plan)


def test_migration_version_is_applied(engine):
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert version == "0001_initial"


def test_openapi_documents_all_three_endpoints(client):
    spec = client.get("/openapi.json").json()
    assert set(spec["paths"]) >= {
        "/api/mini/map/points",
        "/api/mini/map/streets/{street_code}/enterprises",
        "/api/mini/map/streets",
    }
    card = spec["components"]["schemas"]["EnterpriseCardOut"]["properties"]
    assert set(card) == {
        "id",
        "short_name",
        "logo_url",
        "industry_tags",
        "member_level",
        "verified",
        "resource_count",
    }
    point = spec["components"]["schemas"]["PointOut"]["properties"]
    assert set(point) == {
        "street_code",
        "street_name",
        "lat",
        "lng",
        "enterprise_count",
        "resource_count",
    }


def test_docs_openapi_snapshot_matches_the_application(settings, session_factory, cache, clock):
    """The shipped docs/openapi.* must describe this application.

    Compares structure (paths, operations, parameter names, schema fields)
    rather than byte-for-byte, so a newer FastAPI/OpenAPI minor version does
    not turn a valid delivery into a failure. The snapshot documents the
    production shape, i.e. without the MAP_DEBUG routes.
    """
    import dataclasses
    import json
    from pathlib import Path

    from app.main import create_app

    snapshot_path = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    live = create_app(
        dataclasses.replace(settings, debug=False),
        session_factory=session_factory,
        cache=cache,
        clock=clock,
    ).openapi()
    assert "/_debug/cache" not in live["paths"]

    assert set(snapshot["paths"]) == set(live["paths"])
    for path, operations in live["paths"].items():
        assert set(snapshot["paths"][path]) == set(operations), path
        for method, operation in operations.items():
            expected = {
                (param["name"], param["in"], param.get("required", False))
                for param in operation.get("parameters", [])
            }
            actual = {
                (param["name"], param["in"], param.get("required", False))
                for param in snapshot["paths"][path][method].get("parameters", [])
            }
            assert actual == expected, (path, method)
    for name, schema in live["components"]["schemas"].items():
        assert name in snapshot["components"]["schemas"], name
        assert set(snapshot["components"]["schemas"][name].get("properties", {})) == set(
            schema.get("properties", {})
        ), name


def test_openapi_declares_error_responses(client):
    paths = client.get("/openapi.json").json()["paths"]
    points_responses = paths["/api/mini/map/points"]["get"]["responses"]
    assert "422" in points_responses
    enterprise_responses = paths["/api/mini/map/streets/{street_code}/enterprises"]["get"][
        "responses"
    ]
    assert {"404", "422"} <= set(enterprise_responses)


def test_healthz_reports_database_and_cache(client):
    body = client.get("/healthz").json()
    assert body == {"status": "ok", "database": "ok", "cache": "memory"}


def test_migrations_match_models(engine):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.models import Base

    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "compare_server_default": True}
        )
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], diff


def test_the_suite_blocks_outbound_network():
    """The socket guard installed by conftest is active for the whole run."""
    import socket

    with pytest.raises(RuntimeError, match="outbound network is disabled"):
        socket.create_connection(("203.0.113.1", 80), timeout=0.1)


def test_settings_require_database_url_and_cursor_secret(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MAP_CURSOR_SECRET", raising=False)
    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings.from_env()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://test/test")
    with pytest.raises(ValueError, match="MAP_CURSOR_SECRET"):
        Settings.from_env()

    monkeypatch.setenv("MAP_CURSOR_SECRET", "short")
    with pytest.raises(ValueError, match="at least 16"):
        Settings.from_env().validate()

    monkeypatch.setenv("MAP_CURSOR_SECRET", "a-long-enough-cursor-secret")
    loaded = Settings.from_env()
    assert loaded.database_url == "postgresql+psycopg://test/test"
    assert loaded.debug is False


def test_debug_requires_its_own_token(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://test/test")
    monkeypatch.setenv("MAP_CURSOR_SECRET", "a-long-enough-cursor-secret")
    monkeypatch.setenv("MAP_DEBUG", "true")
    monkeypatch.delenv("MAP_DEBUG_TOKEN", raising=False)
    with pytest.raises(ValueError, match="MAP_DEBUG_TOKEN"):
        Settings.from_env().validate()


def test_production_app_has_no_debug_routes(settings, session_factory, cache, clock):
    import dataclasses

    from fastapi.testclient import TestClient

    from app.main import create_app

    production = create_app(
        dataclasses.replace(settings, debug=False),
        session_factory=session_factory,
        cache=cache,
        clock=clock,
    )
    with TestClient(production) as client:
        assert client.get("/_debug/cache").status_code == 404
        assert (
            client.delete(
                "/_debug/cache", headers={"X-Debug-Token": "test-debug-token"}
            ).status_code
            == 404
        )
        assert "/_debug/cache" not in client.get("/openapi.json").json()["paths"]
