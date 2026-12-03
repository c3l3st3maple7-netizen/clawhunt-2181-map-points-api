"""Street enterprise cards with keyset pagination (one SQL statement per page)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..filters import Filters
from ..models import Enterprise, EnterpriseGeo, Street
from .points import _live_resource_subquery


@dataclass(frozen=True)
class EnterpriseRow:
    id: UUID
    short_name: str
    logo_url: str
    industry_tags: list[str]
    member_level: str
    verified: bool
    resource_count: int


def street_exists(session: Session, street_code: str, settings: Settings) -> bool:
    stmt = select(Street.id).where(
        Street.code == street_code,
        Street.org_id == settings.org_id,
        Street.site_id == settings.site_id,
        Street.deleted_at.is_(None),
    )
    return session.execute(stmt).first() is not None


def enterprise_page(
    session: Session,
    *,
    street_code: str,
    filters: Filters,
    settings: Settings,
    now: datetime,
    limit: int,
    cursor: tuple[int, UUID] | None,
) -> tuple[list[EnterpriseRow], bool]:
    """Return one page and whether another page exists.

    Without any resource filter every geo-ok enterprise of the street is
    listed (possibly with ``resource_count == 0``). With a filter, only
    enterprises that have at least one matching live resource are returned.
    """

    live = _live_resource_subquery(filters, settings, now)
    resource_count = func.coalesce(func.sum(live.c.resource_count), 0)

    inner = (
        select(
            Enterprise.id.label("id"),
            Enterprise.short_name.label("short_name"),
            Enterprise.logo_url.label("logo_url"),
            Enterprise.industry_tags.label("industry_tags"),
            Enterprise.member_level.label("member_level"),
            Enterprise.verified.label("verified"),
            resource_count.label("resource_count"),
        )
        .join(
            EnterpriseGeo,
            and_(
                EnterpriseGeo.enterprise_id == Enterprise.id,
                EnterpriseGeo.status == "ok",
                EnterpriseGeo.deleted_at.is_(None),
                EnterpriseGeo.org_id == Enterprise.org_id,
                EnterpriseGeo.site_id == Enterprise.site_id,
            ),
        )
        .outerjoin(live, live.c.enterprise_id == Enterprise.id)
        .where(
            Enterprise.deleted_at.is_(None),
            Enterprise.org_id == settings.org_id,
            Enterprise.site_id == settings.site_id,
            EnterpriseGeo.street_code == street_code,
        )
        .group_by(Enterprise.id)
    )
    if filters.has_resource_filter:
        inner = inner.having(resource_count > 0)
    sub = inner.subquery()

    stmt = select(sub).order_by(sub.c.resource_count.desc(), sub.c.id.asc())
    if cursor is not None:
        last_count, last_id = cursor
        stmt = stmt.where(
            or_(
                sub.c.resource_count < last_count,
                and_(sub.c.resource_count == last_count, sub.c.id > last_id),
            )
        )
    stmt = stmt.limit(limit + 1)
    raw = session.execute(stmt).all()
    has_more = len(raw) > limit
    rows = [
        EnterpriseRow(
            id=row.id,
            short_name=row.short_name,
            logo_url=row.logo_url,
            industry_tags=list(row.industry_tags or []),
            member_level=row.member_level,
            verified=bool(row.verified),
            resource_count=int(row.resource_count),
        )
        for row in raw[:limit]
    ]
    return rows, has_more
