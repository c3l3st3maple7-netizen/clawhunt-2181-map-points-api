"""Fictional data builders used by the tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.config import DEFAULT_ORG_ID, DEFAULT_SITE_ID
from app.models import Enterprise, EnterpriseGeo, Resource, Street

ORG = DEFAULT_ORG_ID
SITE = DEFAULT_SITE_ID


def add_street(
    session: Session,
    code: str,
    *,
    lat: float = 31.2304,
    lng: float = 121.4737,
    name: str | None = None,
    district: str = "虚构区",
    deleted: bool = False,
    org_id: uuid.UUID = ORG,
    site_id: uuid.UUID = SITE,
) -> Street:
    street = Street(
        id=uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        code=code,
        name=name or f"虚构{code}路",
        district_name=district,
        lat=lat,
        lng=lng,
        deleted_at=datetime(2026, 12, 1) if deleted else None,
    )
    session.add(street)
    return street


def add_enterprise(
    session: Session,
    street: Street | str,
    *,
    name: str | None = None,
    tags: tuple[str, ...] = ("制造",),
    level: str = "plus",
    verified: bool = True,
    geo_status: str = "ok",
    geo_deleted: bool = False,
    deleted: bool = False,
    phone: str = "138-0000-0000",
    address: str = "虚构大道 100 号 8 层",
    ent_lat: float = 12.3456,
    ent_lng: float = 65.4321,
    enterprise_id: uuid.UUID | None = None,
    org_id: uuid.UUID = ORG,
    site_id: uuid.UUID = SITE,
) -> Enterprise:
    code = street if isinstance(street, str) else street.code
    enterprise = Enterprise(
        id=enterprise_id or uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        short_name=name or f"虚构企业{uuid.uuid4().hex[:6]}",
        logo_url="https://img.example.invalid/logo.png",
        industry_tags=list(tags),
        member_level=level,
        verified=verified,
        contact_phone=phone,
        office_address=address,
        deleted_at=datetime(2026, 12, 1) if deleted else None,
    )
    geo = EnterpriseGeo(
        id=uuid.uuid4(),
        org_id=org_id,
        site_id=site_id,
        enterprise_id=enterprise.id,
        street_code=code,
        status=geo_status,
        lat=ent_lat,
        lng=ent_lng,
        deleted_at=datetime(2026, 12, 1) if geo_deleted else None,
    )
    session.add_all([enterprise, geo])
    return enterprise


def add_resource(
    session: Session,
    enterprise: Enterprise,
    now: datetime,
    *,
    rtype: str = "supply",
    category: str = "场地",
    tags: tuple[str, ...] = ("会议",),
    status: str = "published",
    review: str = "approved",
    published_days_ago: float = 1,
    expire_days: float = 30,
    deleted: bool = False,
) -> Resource:
    resource = Resource(
        id=uuid.uuid4(),
        org_id=enterprise.org_id,
        site_id=enterprise.site_id,
        enterprise_id=enterprise.id,
        type=rtype,
        category=category,
        industry_tags=list(tags),
        status=status,
        review_status=review,
        published_at=now - timedelta(days=published_days_ago),
        expire_at=now + timedelta(days=expire_days),
        deleted_at=now if deleted else None,
    )
    session.add(resource)
    return resource


def add_resources(
    session: Session, enterprise: Enterprise, now: datetime, count: int, **kwargs
) -> list[Resource]:
    return [add_resource(session, enterprise, now, **kwargs) for _ in range(count)]
