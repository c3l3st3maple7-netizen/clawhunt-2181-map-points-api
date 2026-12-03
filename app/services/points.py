"""Points aggregation query (single statement per request — no N+1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Select, Subquery, Text, and_, cast, func, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from ..config import Settings
from ..filters import Filters
from ..geo import BBox
from ..models import Enterprise, EnterpriseGeo, Resource, Street


@dataclass(frozen=True)
class StreetPointRow:
    street_code: str
    street_name: str
    lat: float
    lng: float
    enterprise_count: int
    resource_count: int

    def as_dict(self) -> dict[str, object]:
        return {
            "street_code": self.street_code,
            "street_name": self.street_name,
            "lat": self.lat,
            "lng": self.lng,
            "enterprise_count": self.enterprise_count,
            "resource_count": self.resource_count,
        }


def _live_resource_subquery(filters: Filters, settings: Settings, now: datetime) -> Subquery:
    """Resources that are on the shelf *right now* and match the filters."""

    conditions = [
        Resource.deleted_at.is_(None),
        Resource.org_id == settings.org_id,
        Resource.site_id == settings.site_id,
        Resource.status == "published",
        Resource.review_status == "approved",
        Resource.published_at.is_not(None),
        Resource.published_at <= now,
        Resource.expire_at > now,
    ]
    if filters.resource_type:
        conditions.append(Resource.type == filters.resource_type)
    if filters.category:
        conditions.append(Resource.category == filters.category)
    if filters.tags:
        # JSONB ``?|`` = "array contains any of these strings" (OR semantics).
        conditions.append(Resource.industry_tags.op("?|")(cast(list(filters.tags), ARRAY(Text))))
    # Aggregate per enterprise before joining: the join then carries one row
    # per enterprise instead of one per resource, which keeps the plan cheap
    # even immediately after a bulk load (before autovacuum refreshes stats).
    return (
        select(
            Resource.enterprise_id.label("enterprise_id"),
            func.count(Resource.id).label("resource_count"),
        )
        .where(and_(*conditions))
        .group_by(Resource.enterprise_id)
        .subquery()
    )


def points_statement(tile: BBox, filters: Filters, settings: Settings, now: datetime) -> Select:
    """The single aggregation statement (exposed for EXPLAIN in tooling/tests)."""

    live = _live_resource_subquery(filters, settings, now)
    resource_count = func.coalesce(func.sum(live.c.resource_count), 0)
    enterprise_count = func.count(Enterprise.id)
    min_lng, min_lat, max_lng, max_lat = tile.as_floats()

    stmt = (
        select(
            Street.code.label("street_code"),
            Street.name.label("street_name"),
            Street.lat.label("lat"),
            Street.lng.label("lng"),
            enterprise_count.label("enterprise_count"),
            resource_count.label("resource_count"),
        )
        .join(
            EnterpriseGeo,
            and_(
                EnterpriseGeo.street_code == Street.code,
                EnterpriseGeo.status == "ok",
                EnterpriseGeo.deleted_at.is_(None),
                EnterpriseGeo.org_id == Street.org_id,
                EnterpriseGeo.site_id == Street.site_id,
            ),
        )
        .join(
            Enterprise,
            and_(
                Enterprise.id == EnterpriseGeo.enterprise_id,
                Enterprise.deleted_at.is_(None),
            ),
        )
    )
    if filters.has_resource_filter:
        # A resource filter asks for streets that actually carry a matching
        # resource, so enterprises without one must not produce a point.
        stmt = stmt.join(live, live.c.enterprise_id == Enterprise.id)
    else:
        # Without a filter the ticket asks for "streets that have member
        # enterprises": an enterprise with nothing on the shelf still makes the
        # street a point, with resource_count 0 (mirrors the enterprise-card
        # rule, which also lists zero-resource enterprises when unfiltered).
        stmt = stmt.outerjoin(live, live.c.enterprise_id == Enterprise.id)

    return (
        stmt.where(
            Street.deleted_at.is_(None),
            Street.org_id == settings.org_id,
            Street.site_id == settings.site_id,
            Street.lng >= min_lng,
            Street.lng <= max_lng,
            Street.lat >= min_lat,
            Street.lat <= max_lat,
        )
        .group_by(Street.code, Street.name, Street.lat, Street.lng)
        .order_by(resource_count.desc(), Street.code.asc())
        .limit(settings.safety_max_rows + 1)
    )


def aggregate_points(
    session: Session,
    tile: BBox,
    filters: Filters,
    settings: Settings,
    now: datetime,
) -> tuple[list[StreetPointRow], bool]:
    """Aggregate street points inside the cache tile.

    Returns ``(rows, tile_truncated)``. Rows are ordered by live resource count
    descending with ``street_code`` as the deterministic tie-breaker.
    """

    stmt = points_statement(tile, filters, settings, now)
    raw = session.execute(stmt).all()
    truncated = len(raw) > settings.safety_max_rows
    rows = [
        StreetPointRow(
            street_code=row.street_code,
            street_name=row.street_name,
            lat=float(row.lat),
            lng=float(row.lng),
            enterprise_count=int(row.enterprise_count),
            resource_count=int(row.resource_count),
        )
        for row in raw[: settings.safety_max_rows]
    ]
    return rows, truncated
