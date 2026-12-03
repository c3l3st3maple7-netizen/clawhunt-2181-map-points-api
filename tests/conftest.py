"""Shared pytest fixtures: a real PostgreSQL 16 database + FastAPI client.

The suite runs against PostgreSQL 16, as the ticket requires. Two ways to
provide it:

* ``TEST_DATABASE_URL`` — an already running server (docker compose / CI).
* otherwise ``pgserver`` starts a throw-away PG16 cluster locally and the
  dedicated database ``clawhunt_2181`` is created inside it.

Alembic migrations (not ``create_all``) build the schema, so the migration
itself is exercised on every run.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command
from app.cache import InMemoryTTLCache
from app.config import Settings
from app.db import make_session_factory
from app.main import create_app

DB_NAME = "clawhunt_2181"
ROOT = Path(__file__).resolve().parents[1]


class Clock:
    """Controllable wall clock for cache-boundary tests."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now.fromtimestamp(self.now.timestamp() + seconds, tz=UTC)


class MonotonicClock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


@pytest.fixture(scope="session", autouse=True)
def no_external_network() -> Iterator[None]:
    """Prove the suite is offline: any non-loopback TCP connection raises.

    The ``pgserver`` wheel bundles the PostgreSQL 16 binaries and talks to them over a
    local socket, so the whole run needs no network at all. The guard is installed
    before any test (and before the temporary cluster starts) and is asserted by
    ``tests/test_infra.py::test_the_suite_blocks_outbound_network``.
    """
    import socket

    real_connect = socket.socket.connect
    loopback = {"127.0.0.1", "::1", "localhost", "0.0.0.0", "::"}

    def guarded(self: socket.socket, address: Any) -> Any:
        if self.family == socket.AF_UNIX:
            return real_connect(self, address)
        host = address[0] if isinstance(address, tuple) else address
        if isinstance(host, str) and (host in loopback or host.startswith("127.")):
            return real_connect(self, address)
        raise RuntimeError(f"outbound network is disabled during the test suite: {address!r}")

    socket.socket.connect = guarded  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.socket.connect = real_connect  # type: ignore[method-assign]


def _pg_url_from_server(server: Any) -> str:
    uri = server.get_uri()
    if uri.startswith("postgresql://"):
        uri = "postgresql+psycopg://" + uri[len("postgresql://") :]
    base, _, query = uri.partition("?")
    base = base.rsplit("/", 1)[0]
    return f"{base}/{DB_NAME}" + (f"?{query}" if query else "")


def _create_database(server: Any) -> None:
    admin_uri = server.get_uri()
    if admin_uri.startswith("postgresql://"):
        admin_uri = "postgresql+psycopg://" + admin_uri[len("postgresql://") :]
    temp_engine = create_engine(admin_uri, isolation_level="AUTOCOMMIT")
    try:
        with temp_engine.connect() as connection:
            exists = connection.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": DB_NAME}
            ).first()
            if not exists:
                connection.execute(text(f'CREATE DATABASE "{DB_NAME}"'))
    finally:
        temp_engine.dispose()


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    explicit = os.getenv("TEST_DATABASE_URL")
    if explicit:
        yield explicit
        return

    try:
        import pgserver
    except ImportError:  # pragma: no cover
        pytest.skip("PostgreSQL 16 is required: set TEST_DATABASE_URL or install pgserver")

    explicit_dir = os.getenv("PG_DATA_DIR")
    data_dir = explicit_dir or tempfile.mkdtemp(
        prefix="pg-2181-", dir=os.getenv("PG_TMPDIR") or tempfile.gettempdir()
    )
    server = pgserver.get_server(data_dir, cleanup_mode="stop")
    try:
        _create_database(server)
        yield _pg_url_from_server(server)
    finally:
        if not explicit_dir:
            server.cleanup()


@pytest.fixture(scope="session")
def migrated_url(database_url: str) -> str:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    try:
        command.upgrade(cfg, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
    return database_url


@pytest.fixture(scope="session")
def engine(migrated_url: str) -> Iterator[Engine]:
    engine = create_engine(migrated_url, pool_pre_ping=True, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return make_session_factory(engine)


@pytest.fixture()
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    session = session_factory()
    session.execute(
        text(
            "TRUNCATE TABLE resources, enterprise_geo, enterprises, map_streets "
            "RESTART IDENTITY CASCADE"
        )
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def clock() -> Clock:
    return Clock(datetime(2026, 12, 3, 12, 0, tzinfo=UTC))


@pytest.fixture()
def cache_clock() -> MonotonicClock:
    return MonotonicClock()


@pytest.fixture()
def settings(migrated_url: str) -> Settings:
    return Settings(
        database_url=migrated_url,
        debug=True,
        cache_ttl_seconds=300,
        cursor_secret="test-cursor-secret-0123456789",
        debug_token="test-debug-token",
    )


@pytest.fixture()
def cache(settings: Settings, cache_clock: MonotonicClock) -> InMemoryTTLCache:
    return InMemoryTTLCache(ttl=settings.cache_ttl_seconds, clock=cache_clock)


@pytest.fixture()
def app(
    settings: Settings,
    session_factory: sessionmaker[Session],
    cache: InMemoryTTLCache,
    clock: Clock,
):
    return create_app(settings, session_factory=session_factory, cache=cache, clock=clock)


@pytest.fixture()
def client(app, db) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def db_now(clock: Clock) -> datetime:
    return clock.now
