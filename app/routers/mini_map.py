"""Member mini map API — S3-MINI-042."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import errors
from ..cache import Cache, cache_key
from ..config import Settings
from ..cursor import decode_cursor, encode_cursor, query_fingerprint
from ..filters import parse_filters
from ..geo import parse_bbox, tile_bounds, tile_units
from ..models import Street
from ..schemas import (
    EnterpriseCardOut,
    EnterprisePageOut,
    PointOut,
    PointsOut,
    StreetOut,
)
from ..services.enterprises import enterprise_page, street_exists
from ..services.points import aggregate_points

router = APIRouter(prefix="/api/mini/map", tags=["mini-map"])

CACHE_VERSION = 1


def get_session(request: Request) -> Iterator[Session]:
    factory = request.app.state.sessionmaker
    session = factory()
    try:
        yield session
    finally:
        session.close()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_cache(request: Request) -> Cache:
    return request.app.state.cache


def get_now(request: Request) -> datetime:
    clock = request.app.state.clock
    now = clock()
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


@router.get(
    "/points",
    response_model=PointsOut,
    summary="Street points inside the viewport",
    responses={
        422: {"description": "BBOX_MALFORMED / BBOX_OUT_OF_RANGE / BBOX_TOO_LARGE"},
    },
)
def points(
    bbox: str = Query(
        ...,
        description="min_lng,min_lat,max_lng,max_lat — WGS84; each axis span ≤ 2°",
        examples=["121.40,31.20,121.50,31.30"],
    ),
    type: str | None = Query(default=None, description="Resource type filter (supply / demand)"),
    category: str | None = Query(default=None, description="Resource category filter"),
    industry_tags: str | None = Query(
        default=None, description="Comma-separated industry tags — matches any (OR)"
    ),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    cache: Cache = Depends(get_cache),
    now: datetime = Depends(get_now),
) -> PointsOut:
    filters = parse_filters(type, category, industry_tags)
    box = parse_bbox(bbox, settings.max_span_degrees)
    units = tile_units(box, settings.grid_degrees)
    key = cache_key(
        endpoint="points",
        tile=units,
        org_id=str(settings.org_id),
        site_id=str(settings.site_id),
        resource_type=filters.resource_type,
        category=filters.category,
        tags=list(filters.tags),
        version=CACHE_VERSION,
    )

    payload: dict[str, Any]
    cached = cache.get(key)
    if cached is None:
        # The tile is the cache unit: compute once for the snapped tile and
        # every viewport inside the same cell is served from it.
        rows, tile_truncated = aggregate_points(
            session, tile_bounds(units, settings.grid_degrees), filters, settings, now
        )
        payload = {"rows": [row.as_dict() for row in rows], "tile_truncated": tile_truncated}
        cache.set(key, payload, ttl=settings.cache_ttl_seconds)
    else:
        payload = cached

    visible = [row for row in payload["rows"] if box.contains(row["lat"], row["lng"])]
    truncated = bool(payload["tile_truncated"]) or len(visible) > settings.max_points
    items = [PointOut(**row) for row in visible[: settings.max_points]]
    return PointsOut(items=items, truncated=truncated)


@router.get(
    "/streets/{street_code}/enterprises",
    response_model=EnterprisePageOut,
    summary="Enterprise cards of one street (cursor paginated)",
    responses={
        404: {"description": "STREET_NOT_FOUND"},
        422: {"description": "CURSOR_INVALID / CURSOR_MISMATCH"},
    },
)
def street_enterprises(
    street_code: str,
    cursor: str | None = Query(default=None, description="Opaque cursor from next_cursor"),
    limit: int | None = Query(
        default=None,
        ge=1,
        description="Page size (default 10, never above the configured maximum of 50)",
    ),
    type: str | None = Query(default=None),
    category: str | None = Query(default=None),
    industry_tags: str | None = Query(default=None),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    now: datetime = Depends(get_now),
) -> EnterprisePageOut:
    filters = parse_filters(type, category, industry_tags)
    page_size = settings.default_page_size if limit is None else limit
    if page_size > settings.max_page_size:
        raise errors.validation(f"limit must not exceed {settings.max_page_size}")
    # PostgreSQL text cannot carry NUL; reject it as a validation error instead
    # of letting the driver raise a 500.
    if "\x00" in street_code:
        raise errors.validation("street_code must not contain NUL characters")
    if not street_exists(session, street_code, settings):
        raise errors.street_not_found(street_code)

    fingerprint = query_fingerprint(
        street_code=street_code,
        resource_type=filters.resource_type,
        category=filters.category,
        tags=list(filters.tags),
        org_id=str(settings.org_id),
        site_id=str(settings.site_id),
    )
    keyset: tuple[int, UUID] | None = None
    if cursor:
        keyset = decode_cursor(cursor, fingerprint=fingerprint, secret=settings.cursor_secret)

    rows, has_more = enterprise_page(
        session,
        street_code=street_code,
        filters=filters,
        settings=settings,
        now=now,
        limit=page_size,
        cursor=keyset,
    )
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = encode_cursor(
            resource_count=last.resource_count,
            enterprise_id=last.id,
            fingerprint=fingerprint,
            secret=settings.cursor_secret,
        )
    return EnterprisePageOut(
        items=[
            EnterpriseCardOut(
                id=str(row.id),
                short_name=row.short_name,
                logo_url=row.logo_url,
                industry_tags=row.industry_tags,
                member_level=row.member_level,
                verified=row.verified,
                resource_count=row.resource_count,
            )
            for row in rows
        ],
        next_cursor=next_cursor,
    )


@router.get(
    "/streets",
    response_model=list[StreetOut],
    summary="Street dictionary for filter panels and enterprise maintenance",
)
def streets(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> list[StreetOut]:
    stmt = (
        select(Street.code, Street.name, Street.district_name)
        .where(
            Street.org_id == settings.org_id,
            Street.site_id == settings.site_id,
            Street.deleted_at.is_(None),
        )
        .order_by(Street.code.asc())
    )
    return [
        StreetOut(code=row.code, name=row.name, district_name=row.district_name)
        for row in session.execute(stmt).all()
    ]
