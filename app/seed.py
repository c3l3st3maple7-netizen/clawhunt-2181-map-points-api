"""Fictional demo data (no real person or company is represented).

Run ``python -m app.seed`` after ``alembic upgrade head`` for a browsable demo.
The automated tests seed their own fixtures; this module is only for local runs.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import DEFAULT_ORG_ID, DEFAULT_SITE_ID, Settings
from .db import make_engine, make_session_factory
from .models import Enterprise, EnterpriseGeo, Resource, Street

ORG = DEFAULT_ORG_ID
SITE = DEFAULT_SITE_ID


def _street(code: str, name: str, district: str, lat: float, lng: float) -> Street:
    return Street(
        id=uuid4(),
        org_id=ORG,
        site_id=SITE,
        code=code,
        name=name,
        district_name=district,
        lat=lat,
        lng=lng,
    )


def _enterprise(
    name: str,
    street: str,
    tags: list[str],
    level: str = "plus",
    verified: bool = True,
    geo_status: str = "ok",
    phone: str = "100-0000-0000",
    address: str = "虚构大道 1 号",
) -> tuple[Enterprise, EnterpriseGeo]:
    enterprise = Enterprise(
        id=uuid4(),
        org_id=ORG,
        site_id=SITE,
        short_name=name,
        logo_url=f"https://img.example.invalid/{uuid4()}.png",
        industry_tags=tags,
        member_level=level,
        verified=verified,
        contact_phone=phone,
        office_address=address,
    )
    geo = EnterpriseGeo(
        id=uuid4(),
        org_id=ORG,
        site_id=SITE,
        enterprise_id=enterprise.id,
        street_code=street,
        status=geo_status,
        lat=31.2,
        lng=121.4,
    )
    return enterprise, geo


def _resource(
    enterprise: Enterprise,
    rtype: str,
    category: str,
    tags: list[str],
    now: datetime,
    *,
    status: str = "published",
    review: str = "approved",
    days: int = 30,
) -> Resource:
    return Resource(
        id=uuid4(),
        org_id=ORG,
        site_id=SITE,
        enterprise_id=enterprise.id,
        type=rtype,
        category=category,
        industry_tags=tags,
        status=status,
        review_status=review,
        published_at=now - timedelta(days=1),
        expire_at=now + timedelta(days=days),
    )


def seed(session: Session, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    if session.execute(select(Street.id).limit(1)).first() is not None:
        return

    streets = [
        _street("S001", "虚构一路", "虚构区", 31.2304, 121.4737),
        _street("S002", "虚构二路", "虚构区", 31.2504, 121.4937),
        _street("S003", "虚构三路", "虚构区", 31.2404, 121.4637),
        _street("S004", "样例四路", "样例区", 37.5665, 126.9780),
        _street("S005", "样例五路", "样例区", 37.5705, 126.9820),
        _street("S006", "演示六路", "演示区", 35.1796, 129.0756),
        _street("S007", "演示七路", "演示区", 35.1836, 129.0796),
        _street("S008", "远郊八路", "远郊区", 40.1000, 130.0000),
    ]
    session.add_all(streets)
    session.flush()

    spec = [
        ("虚构甲企业", "S001", ["制造", "智能硬件"], "premium", True, "ok"),
        ("虚构乙企业", "S001", ["咨询"], "basic", False, "ok"),
        ("虚构丙企业", "S001", ["财税"], "plus", True, "failed"),
        ("虚构丁企业", "S002", ["供应链"], "plus", True, "ok"),
        ("虚构戊企业", "S002", ["制造"], "basic", True, "ok"),
        ("样例己企业", "S003", ["设计"], "plus", True, "ok"),
        ("样例庚企业", "S004", ["软件"], "premium", True, "ok"),
        ("样例辛企业", "S004", ["软件", "咨询"], "plus", False, "ok"),
        ("样例壬企业", "S005", ["物流"], "basic", True, "ok"),
        ("演示癸企业", "S006", ["文旅"], "plus", True, "ok"),
        ("演示子企业", "S007", ["制造"], "plus", True, "ok"),
        ("远郊丑企业", "S008", ["农业"], "basic", True, "ok"),
    ]
    enterprises: dict[str, Enterprise] = {}
    for name, street, tags, level, verified, geo in spec:
        enterprise, geo_row = _enterprise(name, street, tags, level, verified, geo)
        session.add_all([enterprise, geo_row])
        enterprises[name] = enterprise
    session.flush()

    resource_spec: list[tuple[str, str, str, list[str], dict[str, Any]]] = [
        ("虚构甲企业", "supply", "场地", ["会议"], {}),
        ("虚构甲企业", "supply", "场地", ["发布"], {}),
        ("虚构甲企业", "demand", "服务", ["财税"], {}),
        ("虚构甲企业", "supply", "服务", ["财税"], {"status": "offline"}),
        ("虚构甲企业", "supply", "服务", ["财税"], {"days": -2}),
        ("虚构乙企业", "supply", "服务", ["财税"], {}),
        ("虚构乙企业", "demand", "资金", ["投资"], {"review": "pending"}),
        ("虚构丁企业", "supply", "供应链", ["采购"], {}),
        ("虚构戊企业", "demand", "场地", ["会议"], {}),
        ("样例己企业", "supply", "设计", ["品牌"], {}),
        ("样例庚企业", "supply", "软件", ["SaaS"], {}),
        ("样例庚企业", "supply", "软件", ["SaaS"], {}),
        ("样例辛企业", "demand", "咨询", ["战略"], {}),
        ("样例壬企业", "supply", "物流", ["仓储"], {}),
        ("演示癸企业", "supply", "文旅", ["研学"], {}),
        ("演示子企业", "supply", "制造", ["代工"], {"status": "draft"}),
        ("远郊丑企业", "supply", "农业", ["种植"], {}),
    ]
    for name, rtype, category, tags, options in resource_spec:
        session.add(_resource(enterprises[name], rtype, category, tags, now, **options))
    session.commit()


def main() -> None:
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    with factory() as session:
        seed(session)
    print("seeded fictional map data")


if __name__ == "__main__":
    main()
