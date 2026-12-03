"""bbox parsing, validation and 0.05° tile snapping.

Parsing uses :class:`decimal.Decimal` so the 2.0° boundary is exact — a span of
``2.0000000001`` is rejected while exactly ``2.0`` is accepted, regardless of
binary floating point representation.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation

from . import errors


@dataclass(frozen=True)
class BBox:
    min_lng: Decimal
    min_lat: Decimal
    max_lng: Decimal
    max_lat: Decimal

    def as_floats(self) -> tuple[float, float, float, float]:
        return float(self.min_lng), float(self.min_lat), float(self.max_lng), float(self.max_lat)

    def contains(self, lat: float, lng: float) -> bool:
        return float(self.min_lat) <= lat <= float(self.max_lat) and float(
            self.min_lng
        ) <= lng <= float(self.max_lng)


def parse_bbox(raw: str | None, max_span: Decimal) -> BBox:
    if raw is None:
        raise errors.malformed()
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) != 4 or any(not part for part in parts):
        raise errors.malformed()
    try:
        values = [Decimal(part) for part in parts]
    except (InvalidOperation, ValueError):
        raise errors.malformed("bbox values must be decimal numbers") from None
    if not all(value.is_finite() for value in values):
        raise errors.malformed("bbox values must be finite numbers")
    min_lng, min_lat, max_lng, max_lat = values
    if min_lng >= max_lng or min_lat >= max_lat:
        raise errors.malformed(
            "bbox minimums must be smaller than maximums (min_lng,min_lat,max_lng,max_lat)"
        )
    if min_lng < -180 or max_lng > 180:
        raise errors.out_of_range("longitude must be within [-180, 180]")
    if min_lat < -90 or max_lat > 90:
        raise errors.out_of_range("latitude must be within [-90, 90]")
    if (max_lng - min_lng) > max_span:
        raise errors.too_large(f"{max_span} degrees of longitude")
    if (max_lat - min_lat) > max_span:
        raise errors.too_large(f"{max_span} degrees of latitude")
    return BBox(min_lng, min_lat, max_lng, max_lat)


def tile_units(bbox: BBox, grid: Decimal) -> tuple[int, int, int, int]:
    """Snap the box *outward* to whole grid cells, in integer grid units."""

    def down(value: Decimal) -> int:
        return int((value / grid).to_integral_value(rounding=ROUND_FLOOR))

    def up(value: Decimal) -> int:
        return int((value / grid).to_integral_value(rounding=ROUND_CEILING))

    return down(bbox.min_lng), down(bbox.min_lat), up(bbox.max_lng), up(bbox.max_lat)


def tile_bounds(units: tuple[int, int, int, int], grid: Decimal) -> BBox:
    min_u_lng, min_u_lat, max_u_lng, max_u_lat = units
    return BBox(
        grid * min_u_lng,
        grid * min_u_lat,
        grid * max_u_lng,
        grid * max_u_lat,
    )


def tile_cells(units: tuple[int, int, int, int]) -> int:
    min_u_lng, min_u_lat, max_u_lng, max_u_lat = units
    return (max_u_lng - min_u_lng) * (max_u_lat - min_u_lat)
