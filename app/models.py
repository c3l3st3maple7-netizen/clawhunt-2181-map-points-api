"""SQLAlchemy 2 ORM models for the member map (fictional data only).

Every business table carries the platform's standard audit columns:
id / org_id / site_id / created_at / created_by / updated_at / deleted_at.
Soft deletes are expressed with ``deleted_at IS NULL``.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JSONVariant = JSON().with_variant(JSONB, "postgresql")


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Street(TimestampMixin, Base):
    """A street holds the *only* coordinate a map point may expose."""

    __tablename__ = "map_streets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    district_name: Mapped[str] = mapped_column(String(128), nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (
        Index("uq_map_streets_site_code", "site_id", "code", unique=True),
        Index("ix_map_streets_bbox", "site_id", "lng", "lat"),
    )


class Enterprise(TimestampMixin, Base):
    """Member enterprise.

    ``contact_phone`` and ``office_address`` exist on purpose: the tests prove
    that neither can ever leave through the map-card projection.
    """

    __tablename__ = "enterprises"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    short_name: Mapped[str] = mapped_column(String(128), nullable=False)
    logo_url: Mapped[str] = mapped_column(String(512), nullable=False)
    industry_tags: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    member_level: Mapped[str] = mapped_column(String(16), nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    office_address: Mapped[str | None] = mapped_column(String(255), nullable=True)

    geo: Mapped[EnterpriseGeo | None] = relationship(back_populates="enterprise", uselist=False)
    resources: Mapped[list[Resource]] = relationship(back_populates="enterprise")

    __table_args__ = (Index("ix_enterprises_site_deleted", "site_id", "deleted_at"),)


class EnterpriseGeo(TimestampMixin, Base):
    """Geo-verification record.

    ``lat``/``lng`` here are the enterprise's own coordinates and must never be
    serialised by the map API (the point coordinate is the street centre).
    """

    __tablename__ = "enterprise_geo"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id", ondelete="CASCADE"), nullable=False
    )
    street_code: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ok", server_default="ok"
    )
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lng: Mapped[float | None] = mapped_column(Float, nullable=True)

    enterprise: Mapped[Enterprise] = relationship(back_populates="geo")

    __table_args__ = (
        Index("uq_enterprise_geo_enterprise", "enterprise_id", unique=True),
        Index("ix_enterprise_geo_street_status", "site_id", "street_code", "status"),
    )


class Resource(TimestampMixin, Base):
    """A supply/demand resource published by an enterprise."""

    __tablename__ = "resources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    industry_tags: Mapped[list[str]] = mapped_column(JSONVariant, nullable=False, default=list)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    review_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expire_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    enterprise: Mapped[Enterprise] = relationship(back_populates="resources")

    __table_args__ = (
        Index(
            "ix_resources_live",
            "site_id",
            "enterprise_id",
            "status",
            "review_status",
            "expire_at",
        ),
        Index("ix_resources_tags_gin", "industry_tags", postgresql_using="gin"),
    )


# A tiny helper so tests can assert the exact seven card columns in one place.
ENTERPRISE_CARD_FIELDS = (
    "id",
    "short_name",
    "logo_url",
    "industry_tags",
    "member_level",
    "verified",
    "resource_count",
)

__all__ = [
    "ENTERPRISE_CARD_FIELDS",
    "Base",
    "Enterprise",
    "EnterpriseGeo",
    "Resource",
    "Street",
    "text",
]
