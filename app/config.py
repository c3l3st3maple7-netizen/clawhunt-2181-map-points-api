"""Runtime configuration (environment variables only — never hard-coded secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

# Fictional tenant identifiers used by the demo seed. Overridable per deployment.
DEFAULT_ORG_ID = UUID("11111111-1111-4111-8111-111111111111")
DEFAULT_SITE_ID = UUID("22222222-2222-4222-8222-222222222222")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Every tunable the map endpoints depend on."""

    database_url: str = ""
    redis_url: str | None = None
    cache_ttl_seconds: int = 300
    grid_degrees: Decimal = Decimal("0.05")
    max_span_degrees: Decimal = Decimal("2.0")
    max_points: int = 300
    default_page_size: int = 10
    max_page_size: int = 50
    # Hard ceiling on aggregated street rows loaded per cache tile (memory guard).
    safety_max_rows: int = 5000
    max_cache_entries: int = 512
    org_id: UUID = field(default_factory=lambda: DEFAULT_ORG_ID)
    site_id: UUID = field(default_factory=lambda: DEFAULT_SITE_ID)
    # Secrets have no default on purpose: every deployment (and every test) must
    # supply them through the environment, so a forgotten variable fails loudly
    # instead of silently signing cursors with a value that is in the repository.
    cursor_secret: str = ""
    debug: bool = False
    # Required as soon as MAP_DEBUG=true: the destructive cache-clear route is
    # only reachable with this token, and the read-only route never returns key material.
    debug_token: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        database_url = (os.getenv("DATABASE_URL") or "").strip()
        if not database_url:
            raise ValueError(
                "DATABASE_URL must be set through the environment; this service ships no default"
            )
        cursor_secret = (os.getenv("MAP_CURSOR_SECRET") or "").strip()
        if not cursor_secret:
            raise ValueError(
                "MAP_CURSOR_SECRET must be set through the environment; "
                "this service ships no default"
            )
        return cls(
            database_url=database_url,
            redis_url=os.getenv("REDIS_URL") or None,
            cache_ttl_seconds=int(os.getenv("MAP_CACHE_TTL_SECONDS", "300")),
            max_points=int(os.getenv("MAP_MAX_POINTS", "300")),
            org_id=UUID(os.getenv("MAP_ORG_ID", str(DEFAULT_ORG_ID))),
            site_id=UUID(os.getenv("MAP_SITE_ID", str(DEFAULT_SITE_ID))),
            cursor_secret=cursor_secret,
            debug=_env_bool("MAP_DEBUG", False),
            debug_token=(os.getenv("MAP_DEBUG_TOKEN") or "").strip(),
        )

    def validate(self) -> None:
        if not self.database_url:
            raise ValueError("DATABASE_URL is required")
        if not self.cursor_secret:
            raise ValueError("MAP_CURSOR_SECRET is required")
        if len(self.cursor_secret) < 16:
            raise ValueError("MAP_CURSOR_SECRET must be at least 16 characters")
        if self.debug and not self.debug_token:
            raise ValueError("MAP_DEBUG_TOKEN is required when MAP_DEBUG is true")
        if self.cache_ttl_seconds <= 0:
            raise ValueError("MAP_CACHE_TTL_SECONDS must be positive")
        # The ticket fixes the cap at 300 points per response; configuration may
        # lower it for a deployment but must never raise it.
        if not (1 <= self.max_points <= 300):
            raise ValueError("MAP_MAX_POINTS must be between 1 and 300")
        if self.grid_degrees <= 0:
            raise ValueError("grid_degrees must be positive")
        if self.max_span_degrees <= 0:
            raise ValueError("max_span_degrees must be positive")
        if self.max_page_size < 1:
            raise ValueError("max_page_size must be positive")
        if not (1 <= self.default_page_size <= self.max_page_size):
            raise ValueError("default_page_size must be between 1 and max_page_size")
