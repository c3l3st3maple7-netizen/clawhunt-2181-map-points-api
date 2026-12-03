#!/usr/bin/env bash
# Live HTTP smoke test against a real PostgreSQL 16 (no TestClient).
# Requires DATABASE_URL; starts uvicorn, seeds fictional demo data, exercises
# every endpoint and prints raw responses.
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-8099}"
BASE="http://127.0.0.1:${PORT}"
# The debug counters are off by default (production-safe); the smoke test needs
# them to show that the second request was served from cache.
export MAP_DEBUG="${MAP_DEBUG:-true}"
export MAP_DEBUG_TOKEN="${MAP_DEBUG_TOKEN:-smoke-test-debug-token}"

python -m alembic upgrade head >/dev/null
python -m app.seed >/dev/null

python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --log-level warning &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 40); do
  if curl -sf "$BASE/healthz" >/dev/null; then break; fi
  sleep 0.25
done

echo "== healthz"
curl -s "$BASE/healthz"; echo
echo "== street dictionary"
curl -s "$BASE/api/mini/map/streets" | python -c 'import json,sys; d=json.load(sys.stdin); print(len(d), "streets;", d[0])'
echo "== points in Seoul bbox"
curl -s "$BASE/api/mini/map/points?bbox=126.90,37.50,127.00,37.60" \
  | python -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps(d, ensure_ascii=False))'
echo "== points filtered by industry_tags=SaaS (different cache key)"
curl -s "$BASE/api/mini/map/points?bbox=126.90,37.50,127.00,37.60&industry_tags=SaaS" \
  | python -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps(d, ensure_ascii=False))'
echo "== enterprises of S004 (page 1)"
curl -s "$BASE/api/mini/map/streets/S004/enterprises" \
  | python -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps(d, ensure_ascii=False)); print("fields:", sorted(d["items"][0]))'
echo "== bbox span over 2 degrees"
curl -s -o /tmp/span.json -w "status=%{http_code} " "$BASE/api/mini/map/points?bbox=126.0,37.0,129.0,39.0"; cat /tmp/span.json; echo
echo "== cache stats"
curl -s "$BASE/_debug/cache"; echo
echo "SMOKE: PASS"
