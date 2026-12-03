# S3-MINI-042 · Member-space mini map API

Guest-accessible map endpoints for the member mini-program: street points
aggregated from enterprises and live resources, per-street enterprise cards,
and the street dictionary.

Stack: **Python 3.11+ · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 · Redis**
(all names, companies and coordinates in this repository are fictional test data).

---

## 1. Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/mini/map/points` | Street points inside the viewport |
| GET | `/api/mini/map/streets/{street_code}/enterprises` | Enterprise cards of one street (cursor paginated) |
| GET | `/api/mini/map/streets` | Street dictionary (`code`, `name`, `district_name`) |

### GET /api/mini/map/points

```
GET /api/mini/map/points?bbox=min_lng,min_lat,max_lng,max_lat
    &type=&category=&industry_tags=
```

* `bbox` — WGS84 `min_lng,min_lat,max_lng,max_lat`; minimums must be smaller
  than maximums. **Each axis may span at most 2.0°** (exactly 2.0 is allowed;
  2.0000000001 is not). Longitude is limited to ±180, latitude to ±90.
* `type`, `category` — exact match on a live resource.
* `industry_tags` — comma-separated, matches **any** tag (OR).
* Returns `{ "items": [{street_code, street_name, lat, lng, enterprise_count,
  resource_count}], "truncated": bool }`, at most **300** points. `truncated`
  is `true` when more than 300 points exist inside the bbox.

  The envelope carries the truncation flag the 300-point cap needs; the point
  objects themselves carry exactly the six ticket fields. (The enterprise list
  is wrapped the same way because a cursor needs a place to live; the street
  dictionary is a plain array.)
* `lat`/`lng` are **always the `map_streets` centre**. The API never reads or
  exposes an enterprise coordinate (the geo table does hold one, and the tests
  prove it cannot leak).
* Only enterprises with `enterprise_geo.status = 'ok'` (not soft-deleted) are
  counted, and only resources that are live *at the request time*:
  `status='published' AND review_status='approved' AND published_at <= now
  < expire_at` and `deleted_at IS NULL`. A street with no geo-ok enterprise
  yields no point.
* **Without a resource filter** every street that holds a geo-ok enterprise is
  a point; `resource_count` is `0` when nothing is on the shelf, exactly as the
  enterprise list also lists zero-resource enterprises when unfiltered.
  **With a filter** only streets that carry at least one matching live resource
  are returned, and `enterprise_count` counts the enterprises that carry one.
  Points are ordered by `resource_count` descending, `street_code` ascending,
  so zero-resource streets never push resource-carrying streets out of the
  300-point cap.

Errors: `422` with `{"detail": "BBOX_MALFORMED" | "BBOX_OUT_OF_RANGE" |
"BBOX_TOO_LARGE" | "VALIDATION_ERROR", "message": "..."}`.

### GET /api/mini/map/streets/{street_code}/enterprises

```
GET /api/mini/map/streets/S001/enterprises?cursor=&limit=10&type=&category=&industry_tags=
```

* Cards carry **exactly** `id, short_name, logo_url, industry_tags,
  member_level, verified, resource_count`. No contact details, no office
  address, no enterprise coordinates — `extra="forbid"` schemas plus a PII
  sweep test enforce this.
* Sorted by live `resource_count` **descending**, with `id` ascending as the
  deterministic tie-breaker.
* Keyset cursor (`next_cursor`), default page size 10 and a configured maximum
  of 50 (`limit`). The cursor is signed (HMAC) and bound to the street + filter
  combination; tampering or reuse with other parameters returns `422
  CURSOR_INVALID` / `CURSOR_MISMATCH`. An empty `cursor=` is the first page, as
  in the ticket's URL.
* Without resource filters, geo-ok enterprises with zero live resources are
  still listed (count 0). With filters, only enterprises that have at least
  one matching live resource are returned.
* Unknown or soft-deleted street: `404 STREET_NOT_FOUND`.

### GET /api/mini/map/streets

Returns `[{code, name, district_name}]` ordered by `code`, excluding
soft-deleted streets. Used by the filter panel and enterprise maintenance.

Ops endpoints: `GET /healthz` (DB check) is always available. `GET /_debug/cache`
(hit/miss/entry counters) and `DELETE /_debug/cache` (invalidate) are **not
registered at all** unless `MAP_DEBUG=true`, so a production deploy has no such
path even to probe (404, and absent from OpenAPI). The counters never return
cache keys (they derive from callers' bboxes and filters); clearing is
destructive and additionally requires the `X-Debug-Token` header matching
`MAP_DEBUG_TOKEN` — without it the answer is `403 DEBUG_TOKEN_REQUIRED`.

OpenAPI: served at `/docs` and `/openapi.json`; exported snapshots live in
`docs/openapi.json` and `docs/openapi.yaml`.

---

## 2. Caching (5 minutes, 0.05° grid)

* The bbox is snapped **outward** to whole 0.05° cells and expressed in integer
  grid units; the cache key is the canonical JSON of
  `{endpoint, version, tile, org, site, type, category, tags}` hashed with
  SHA-256. This makes filter values containing `:`, `,` or `|` collision-free
  and treats `-0.0` and `0.0` as one cell.
* Filter values are trimmed, de-duplicated and sorted before keying, so
  `tags=b,a` and `tags=a,b,a` hit the same entry.
* The cached value is the **tile** aggregation. Every response is still
  filtered down to the caller's exact bbox before the 300-point cap, so a
  cached wide viewport can never leak streets outside a narrower one.
* TTL is 300 s (`MAP_CACHE_TTL_SECONDS`). An entry is expired at exactly 300 s.
  In-memory backend is LRU-bounded (512 entries) and thread-safe; production
  uses Redis (`REDIS_URL`), where a Redis outage degrades to cache misses
  rather than 5xx. Because the tile is cached, a resource whose `expire_at`
  passes inside the window can still be counted for up to TTL — the cache
  trades at most 5 minutes of freshness for load protection, as the ticket
  specifies. The Redis path is also exercised against a **real server** (native
  TTL, namespaced invalidation, endpoint path) in `docs/redis-live.txt` via the
  opt-in `tests/test_redis_live.py`.
* `GET /_debug/cache` (only when `MAP_DEBUG=true`) exposes `hits`, `misses`,
  `entries`, `backend`, `ttl_seconds` for observability and is what the tests
  assert against; it deliberately returns no key material.

---

## 3. Data model

Standard platform audit columns on every business table: `id` (UUID), `org_id`,
`site_id`, `created_at`, `created_by`, `updated_at`, `deleted_at` (soft delete).

| Table | Notes |
| --- | --- |
| `map_streets` | `code`, `name`, `district_name`, `lat`, `lng` — the only coordinates a point may expose |
| `enterprises` | card fields + `contact_phone`, `office_address` (stored, never projected) |
| `enterprise_geo` | `street_code`, `status` (`ok`/`failed`/`pending`), enterprise `lat`/`lng` (never exposed) |
| `resources` | `type`, `category`, `industry_tags` (JSONB), `status`, `review_status`, `published_at`, `expire_at` |

Indexes: `ix_map_streets_bbox (site_id, lng, lat)`,
`ix_resources_live (site_id, enterprise_id, status, review_status, expire_at)`,
GIN on `resources.industry_tags`, unique `(site_id, code)` on streets and
`enterprise_id` on geo. Live resources are aggregated **per enterprise before
joining** streets, so the join carries one row per enterprise rather than one
per resource — the plan stays cheap even before autovacuum refreshes statistics
(right after a bulk load). The points request executes **one** SQL statement
and the enterprise page at most two (existence check + page) — both asserted by
tests that count statements at the driver level.

---

## 4. Running locally

```bash
# 1. PostgreSQL 16 + Redis (or point DATABASE_URL/REDIS_URL at your own)
docker compose up -d db redis

# 2. Python environment
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

# 3. Environment
cp .env.example .env            # adjust; export the variables (see below)
export $(grep -v '^#' .env | xargs)

# 4. Schema + fictional demo data
alembic upgrade head
python -m app.seed

# 5. Serve
uvicorn app.main:app --port 8000
```

Configuration is read **only** from environment variables, and the two
secrets have **no default in the code**: `DATABASE_URL` and `MAP_CURSOR_SECRET`
(at least 16 characters) must be set, otherwise startup fails with an explicit
message. Optional: `REDIS_URL`, `MAP_CACHE_TTL_SECONDS`, `MAP_MAX_POINTS`
(1–300 — the ticket's cap can be lowered, never raised), `MAP_ORG_ID`,
`MAP_SITE_ID`, `MAP_DEBUG` (default `false`) and `MAP_DEBUG_TOKEN` (required
whenever `MAP_DEBUG=true`). `docker compose up -d db` uses the platform image
`pgvector/pgvector:pg16` (PostgreSQL 16 with pgvector available); this ticket
stores no vectors, so no extension is enabled.

---

## 5. Tests

```bash
pytest -q                      # 169 passed + 6 skipped (no Redis server configured)
TEST_REDIS_URL=redis://127.0.0.1:6379/0 pytest -q   # 175 passed (adds 6 Redis integration tests)
ruff check app tests alembic   # lint
ruff format --check app tests alembic
mypy app                       # types
python scripts/pg_roundtrip.py # alembic upgrade -> downgrade -> upgrade on PG16
DATABASE_URL=... MAP_CURSOR_SECRET=... python scripts/export_openapi.py  # refresh docs/openapi.json|yaml
DATABASE_URL=... bash scripts/live_smoke.sh  # real HTTP smoke test (uvicorn)
```

The suite runs against **PostgreSQL 16**, never SQLite, and it needs **no
network and no pre-installed database server**. `pytest -q` on a fresh checkout
is the whole procedure after `pip install -r requirements-dev.txt`:

* `TEST_DATABASE_URL=postgresql+psycopg://.../clawhunt_2181 pytest` uses an
  existing server, if you prefer to point at one.
* Without it, the `pgserver` wheel (listed in `requirements-dev.txt` for Linux)
  **ships the PostgreSQL 16 binaries inside the package** — nothing is
  downloaded at run time. It initialises a throw-away cluster in a temporary
  directory, talks to it over a local socket, creates the database
  `clawhunt_2181`, runs `alembic upgrade head` to build the schema, and removes
  the cluster when the session ends.
* A session-wide socket guard (`tests/conftest.py::no_external_network`) makes
  any non-loopback TCP connection raise, so an accidental outbound call fails
  the suite instead of passing silently; `test_the_suite_blocks_outbound_network`
  asserts the guard is live. Only loopback and unix sockets are allowed.

The schema is built by the migration itself, and a drift test compares the live
schema with the SQLAlchemy metadata (`compare_metadata`).

Acceptance-criteria mapping:

| AC | Tests |
| --- | --- |
| 1. span > 2° → 422, ≤ 300 points | `test_bbox_validation.py` (18 tests), `test_points_aggregation.py::test_points_are_capped_at_300_with_truncated_flag`, `::test_exactly_300_points_is_not_truncated`, `test_spec_contract.py::test_two_degree_square_is_accepted_on_both_axes_and_edges_are_inclusive` |
| 2. every `lat`/`lng` equals the street centre | `::test_street_centre_is_used_and_enterprise_coordinates_never_leak` |
| 3. no contact / office address in street cards | `test_enterprise_cards.py::test_card_has_exactly_seven_fields`, `::test_contact_and_office_address_never_appear_anywhere`, `test_adversarial.py::test_pii_values_never_appear_on_any_endpoint` |
| 4. non-`ok` enterprises are not counted | `::test_non_ok_geo_enterprise_is_not_counted`, `::test_soft_deleted_geo_record_is_not_counted` |

Additional coverage: cache hit/miss/TTL/collision (`test_cache.py`), keyset
stability under concurrent inserts (`test_enterprise_cards.py`), SQL injection
and fuzzing (`test_adversarial.py`), statement counts and index plans
(`test_infra.py`), the ticket's literal URLs and shapes (`test_spec_contract.py`),
Redis behaviour with a fake (`test_cache_backends.py`) and against a real server
(`test_redis_live.py`, opt-in via `TEST_REDIS_URL`).

```bash
# optional: real Redis integration (TTL, namespaced clear, endpoint path)
redis-server --port 56379 --save '' --appendonly no --daemonize yes
TEST_REDIS_URL=redis://127.0.0.1:56379/0 pytest tests/test_redis_live.py
```

`docs/openapi.json` is checked against the running application by
`test_infra.py::test_docs_openapi_snapshot_matches_the_application`, so the
delivered OpenAPI snippet cannot silently drift.

---

## 6. Delivery notes

* **Fictional data only.** `app/seed.py` and the test factories contain no real
  person, company, phone number or address. The client name does not appear in
  the code or docs.
* **No third-party SDK that ships data abroad.** Only FastAPI, SQLAlchemy,
  Alembic, psycopg and redis are used.
* **Money** is not handled by this ticket; no monetary columns exist.
* **Dependencies on other tickets:** none — this module is self-contained, so
  no interface stub is required.
* **Secrets come only from the environment.** No credential or signing key has
  a default value in the repository; a missing `DATABASE_URL` /
  `MAP_CURSOR_SECRET` stops the process at startup.
* **Production checklist:** set `DATABASE_URL`, set `MAP_CURSOR_SECRET` to a
  long random value, keep `MAP_DEBUG=false` (the default; the debug routes do
  not exist in that case), point `REDIS_URL` at the platform Redis, and run
  `alembic upgrade head` as part of the deploy.
