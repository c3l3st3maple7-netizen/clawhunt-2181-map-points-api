"""Filter normalisation shared by the three endpoints."""

from __future__ import annotations

from dataclasses import dataclass

from . import errors


@dataclass(frozen=True)
class Filters:
    resource_type: str | None = None
    category: str | None = None
    tags: tuple[str, ...] = ()

    @property
    def has_resource_filter(self) -> bool:
        return bool(self.resource_type or self.category or self.tags)

    def canonical(self) -> dict[str, object]:
        return {
            "type": self.resource_type,
            "category": self.category,
            "tags": list(self.tags),
        }


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if "\x00" in value:
        raise errors.validation("filter values must not contain NUL characters")
    return value or None


def parse_filters(
    resource_type: str | None,
    category: str | None,
    industry_tags: str | None,
) -> Filters:
    """Trim values, drop empty tags, de-duplicate and sort (cache-key safety)."""

    tags: list[str] = []
    if industry_tags:
        for raw in industry_tags.split(","):
            tag = raw.strip()
            if "\x00" in tag:
                raise errors.validation("filter values must not contain NUL characters")
            if tag and tag not in tags:
                tags.append(tag)
    tags.sort()
    return Filters(
        resource_type=_clean(resource_type),
        category=_clean(category),
        tags=tuple(tags),
    )
