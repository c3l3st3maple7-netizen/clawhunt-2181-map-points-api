"""Response schemas — the public contract, with ``extra="forbid"`` everywhere."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PointOut(BaseModel):
    """One street point. Latitude/longitude are always the street centre."""

    model_config = ConfigDict(extra="forbid")

    street_code: str = Field(description="Street business code (map_streets.code)")
    street_name: str = Field(description="Street display name")
    lat: float = Field(description="Street centre latitude — never an enterprise coordinate")
    lng: float = Field(description="Street centre longitude — never an enterprise coordinate")
    enterprise_count: int = Field(
        ge=1,
        description="Geo-ok enterprises in the street (with a matching resource when filtered)",
    )
    resource_count: int = Field(
        ge=0, description="Matching live resources in the street (0 when none are on the shelf)"
    )


class PointsOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[PointOut]
    truncated: bool = Field(
        default=False,
        description="True when more than 300 street points exist inside the bbox",
    )


class EnterpriseCardOut(BaseModel):
    """Exactly the seven fields the ticket allows: no contact, no office address."""

    model_config = ConfigDict(extra="forbid")

    id: str
    short_name: str
    logo_url: str
    industry_tags: list[str]
    member_level: str
    verified: bool
    resource_count: int = Field(ge=0)


class EnterprisePageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[EnterpriseCardOut]
    next_cursor: str | None = Field(
        default=None,
        description="Opaque keyset cursor; null means this is the last page",
    )


class StreetOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    district_name: str


class ErrorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detail: str = Field(description="Machine-readable error code, e.g. BBOX_TOO_LARGE")
    message: str
