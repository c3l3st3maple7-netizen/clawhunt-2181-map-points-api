"""Alembic round-trip proof (upgrade -> downgrade -> upgrade) on PostgreSQL 16.

Usage:
    python scripts/pg_roundtrip.py             # starts a throw-away PG16 cluster
    PG_ADMIN_URL=postgresql+psycopg://... python scripts/pg_roundtrip.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command

ROOT = Path(__file__).resolve().parents[1]
DB_NAME = os.getenv("ROUNDTRIP_DB", "clawhunt_2181_rt")


def start_pgserver():
    import pgserver

    data_dir = os.getenv("PG_DATA_DIR") or tempfile.mkdtemp(prefix="pg-rt-2181-")
    server = pgserver.get_server(data_dir, cleanup_mode="stop")
    return server, server.get_uri()


def admin_engine(uri: str):
    if uri.startswith("postgresql://"):
        uri = "postgresql+psycopg://" + uri[len("postgresql://") :]
    return create_engine(uri, isolation_level="AUTOCOMMIT")


def database_url_from(admin_uri: str) -> str:
    base, _, query = admin_uri.partition("?")
    base = base.rsplit("/", 1)[0]
    return f"{base}/{DB_NAME}" + (f"?{query}" if query else "")


def main() -> int:
    server = None
    admin_url = os.getenv("PG_ADMIN_URL")
    if not admin_url:
        server, admin_url = start_pgserver()
    if admin_url.startswith("postgresql://"):
        admin_url = "postgresql+psycopg://" + admin_url[len("postgresql://") :]

    engine = admin_engine(admin_url)
    with engine.connect() as connection:
        version = connection.execute(text("SELECT version()")).scalar()
        connection.execute(text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{DB_NAME}"'))
    print(f"PostgreSQL: {version}")
    print(f"database: {DB_NAME}")

    url = database_url_from(admin_url)
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        command.upgrade(cfg, "head")
        print("upgrade head: OK")
        command.downgrade(cfg, "base")
        print("downgrade base: OK")
        tables_after_downgrade = inspect(create_engine(url)).get_table_names()
        assert "map_streets" not in tables_after_downgrade, tables_after_downgrade
        print("tables removed on downgrade: OK")
        command.upgrade(cfg, "head")
        print("upgrade head (round trip): OK")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous

    inspector = inspect(create_engine(url))
    tables = sorted(inspector.get_table_names())
    indexes = sorted(
        index["name"]
        for table in ("map_streets", "enterprises", "enterprise_geo", "resources")
        for index in inspector.get_indexes(table)
    )
    print(f"tables: {', '.join(tables)}")
    print(f"indexes: {', '.join(indexes)}")
    expected = {"map_streets", "enterprises", "enterprise_geo", "resources", "alembic_version"}
    assert set(tables) == expected, tables
    with create_engine(url).connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    print(f"alembic revision: {revision}")
    assert revision == "0001_initial"

    engine.dispose()
    if server is not None:
        server.cleanup()
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
