"""FastAPI application entrypoint for the member mini-map API."""

from __future__ import annotations

import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .cache import Cache, make_cache
from .config import Settings
from .db import make_engine, make_session_factory
from .errors import ApiError
from .routers.mini_map import get_session
from .routers.mini_map import router as map_router


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    session_factory: sessionmaker[Session] | None = None,
    cache: Cache | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()

    if session_factory is None:
        engine = engine or make_engine(settings.database_url)
        session_factory = make_session_factory(engine)
    if cache is None:
        cache = make_cache(
            ttl=settings.cache_ttl_seconds,
            redis_url=settings.redis_url,
            max_entries=settings.max_cache_entries,
        )

    app = FastAPI(
        title="Member Space · Mini Map API (S3-MINI-042)",
        version="1.0.0",
        description=(
            "Guest-accessible endpoints behind the member mini-program map. "
            "Points are street centres only; enterprise coordinates, contact details "
            "and office addresses are never exposed."
        ),
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = session_factory
    app.state.cache = cache
    app.state.clock = clock or (lambda: datetime.now(UTC))

    app.include_router(map_router)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.code, "message": exc.message},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "detail": "VALIDATION_ERROR",
                "message": "request parameters are invalid",
                "errors": [
                    {"loc": list(item.get("loc", [])), "msg": item.get("msg", "")}
                    for item in exc.errors()
                ],
            },
        )

    if settings.debug:
        # The debug routes are not registered at all unless MAP_DEBUG=true, so a
        # production deployment has no such paths to probe. The read-only route
        # returns counters only (never cache key material); clearing the cache is
        # destructive and additionally needs the MAP_DEBUG_TOKEN header.
        debug_router = APIRouter(prefix="/_debug", tags=["debug"])

        def require_debug_token(request: Request) -> None:
            supplied = request.headers.get("X-Debug-Token", "")
            expected = request.app.state.settings.debug_token
            if not expected or not secrets.compare_digest(supplied, expected):
                raise ApiError(
                    403, "DEBUG_TOKEN_REQUIRED", "a valid X-Debug-Token header is required"
                )

        @debug_router.get("/cache")
        def cache_state() -> dict[str, Any]:
            return cache.stats()

        @debug_router.delete("/cache")
        def cache_clear(_: None = Depends(require_debug_token)) -> dict[str, str]:
            cache.clear()
            return {"status": "cleared"}

        app.include_router(debug_router)

    @app.get("/healthz", tags=["ops"])
    def healthz(session: Session = Depends(get_session)) -> dict[str, str]:
        session.execute(text("SELECT 1"))
        return {"status": "ok", "database": "ok", "cache": cache.backend_name}

    return app


_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """Build the ASGI application lazily, so importing this module needs no configuration.

    ``uvicorn app.main:app`` still resolves the attribute; the settings (and therefore
    DATABASE_URL / MAP_CURSOR_SECRET) are read at that point, and a missing variable
    fails at startup with an explicit message instead of a hard-coded default.
    """
    global _app
    if name == "app":
        if _app is None:
            _app = create_app()
        return _app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
