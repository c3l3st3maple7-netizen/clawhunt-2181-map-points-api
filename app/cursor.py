"""Opaque keyset-pagination cursors.

A cursor carries the last row's ``(live resource count, enterprise id)`` and a
short fingerprint of the query (street + filters + tenant), signed with HMAC.
Keyset cursors keep paging stable when enterprises are inserted or updated
between two page requests — an offset would duplicate or skip rows.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from uuid import UUID

from . import errors


def query_fingerprint(
    *,
    street_code: str,
    resource_type: str | None,
    category: str | None,
    tags: list[str],
    org_id: str,
    site_id: str,
) -> str:
    payload = json.dumps(
        {
            "street": street_code,
            "type": resource_type,
            "category": category,
            "tags": tags,
            "org": org_id,
            "site": site_id,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _sign(secret: str, body: str) -> str:
    return hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).hexdigest()[:16]


def encode_cursor(
    *, resource_count: int, enterprise_id: UUID, fingerprint: str, secret: str
) -> str:
    payload = {"v": 1, "c": resource_count, "i": str(enterprise_id), "f": fingerprint}
    body = _b64encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return f"{body}.{_sign(secret, body)}"


def decode_cursor(cursor: str, *, fingerprint: str, secret: str) -> tuple[int, UUID]:
    body, _, signature = cursor.partition(".")
    if not body or not signature:
        raise errors.cursor_invalid()
    if not hmac.compare_digest(signature, _sign(secret, body)):
        raise errors.cursor_invalid("cursor signature is invalid")
    try:
        payload = json.loads(_b64decode(body))
        version = payload["v"]
        count = payload["c"]
        ident = UUID(payload["i"])
        stored_fingerprint = payload["f"]
    except Exception:
        raise errors.cursor_invalid() from None
    if version != 1 or not isinstance(count, int) or count < 0:
        raise errors.cursor_invalid()
    if not hmac.compare_digest(str(stored_fingerprint), fingerprint):
        raise errors.cursor_mismatch()
    return count, ident
