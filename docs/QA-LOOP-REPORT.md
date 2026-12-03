# ClawHunt #2181 · QA 루프 리포트

대상: 【S3-MINI-042】会员空间平台 · 地图点位接口 (지도 포인트 API)
기간: 2026-12-03 22:07 ~ 2026-12-04 00:20 KST · 코드: `bounty-work/poc-2181/`
금지 사항 준수: **ClawHunt submit API 호출 없음, GitHub push 없음** (로컬 품질 개선만 수행)

---

## 0. 최종 상태

| 항목 | 결과 |
| --- | --- |
| 테스트 | **175 passed**, 0 failed (클린룸 venv, 실제 PostgreSQL **16.2**, 전용 클러스터, 실제 Redis 6.2) · Redis 미기동 시 169 passed + 6 skipped |
| 실행 시간 | 124.81 s (PG 기동·Alembic 마이그레이션 포함) |
| 정적 검사 | `ruff check` 통과 · `ruff format --check` 32 files clean · `mypy app` Success (15 files) |
| DB 검증 | Alembic `upgrade → check(무변경) → downgrade → upgrade` PASS, 모델↔마이그레이션 drift 0 |
| 실 HTTP | uvicorn + 실제 PG16.2로 3개 엔드포인트·422·캐시 카운터 스모크 PASS |
| 산출물 | 3개 API, 5분 캐시(Redis/인메모리), pytest 175개, OpenAPI(yaml/json), README, QA 리포트 |

실측 환경: 로컬 PostgreSQL **16.2** (pgserver 번들), 전용 데이터 디렉터리
`/workspace/bounty-work/.pg2181-recheck`, 전용 포트 **55442**, 전용 DB
`clawhunt_2181_recheck`(+`_mig`, `_smoke`)로 #2150·#2190과 완전히 격리했습니다.
패키지 설치도 `requirements-dev.txt`만으로 만든 **새 클린룸 venv**
(`.venv-2181-recheck`)에서 수행했습니다. Redis는 `redislite`가 제공하는 실제
`redis-server` 6.2를 포트 56379에 띄워 **실서버 통합 테스트 6개**를 통과시켰습니다
(`docs/redis-live.txt`).

---

## 1. 스펙 체크리스트 → 구현/테스트 대조

| 스펙 항목 | 구현 | 검증 테스트 |
| --- | --- | --- |
| ① `GET /api/mini/map/points` 응답 6필드 | `PointOut(extra=forbid)` | `test_points_aggregation.py::test_street_centre_is_used_and_enterprise_coordinates_never_leak` |
| lat/lng = 항상 `map_streets` 중심 | 포인트는 street 행에서만 좌표 취득, 기업 좌표(`enterprise_geo.lat/lng`)는 조회·직렬화 경로에 없음 | 동일 테스트 (기업 좌표를 12.3456/65.4321로 심어 미노출 확인) |
| bbox span > 2° → 422, 경계 2.0 허용 | Decimal 파싱으로 정확 비교 | `test_bbox_validation.py` 18개 (2.0 허용, 2.0000000001 거부) |
| 1회 최대 300 포인트 | 300 cap + `truncated` | `test_points_are_capped_at_300_with_truncated_flag` (305개), `test_exactly_300_points_is_not_truncated`, `test_299_points_is_not_truncated` |
| `enterprise_geo.status=ok`만 집계 | 조인 조건 + soft delete 제외 | `test_non_ok_geo_enterprise_is_not_counted`, `test_soft_deleted_geo_record_is_not_counted` |
| 필터 없을 때 자원 0개 기업도 거리 포인트로 노출(②의 규칙과 일관) | 필터 없으면 `LEFT JOIN` + `coalesce(sum,0)`, 필터 시에만 내부 조인 | `test_inactive_resources_are_not_counted`(7종), `test_filtered_view_drops_streets_without_a_matching_resource`(4종), `test_non_ok_geo_enterprise_is_not_counted` |
| 활성 리소스만 (published/approved/게시시각/만료/soft delete) | 6중 조건 + 경계 `expire_at > now`, `published_at <= now` | 파라미터 7종 `test_inactive_resources_are_not_counted`, 만료 경계 2개 |
| ② 기업 카드 정확히 7필드, 연락처·사무실 주소 없음 | `EnterpriseCardOut(extra=forbid)` | `test_card_has_exactly_seven_fields`, `test_contact_and_office_address_never_appear_anywhere`, `test_pii_values_never_appear_on_any_endpoint` |
| 리소스 수 내림차순 + 동률 타이브레이커 | `resource_count DESC, id ASC` | `test_ordering_is_count_desc_then_id_asc` |
| 커서 페이지네이션(10/페이지) | keyset + HMAC 서명 + 쿼리 fingerprint | `test_pagination_covers_everything_exactly_once`, `test_keyset_pagination_is_stable_when_rows_change_between_pages`, `test_default_page_size_is_ten` |
| 필터 시 매칭 리소스 보유 기업만 | `HAVING count>0` (필터가 있을 때만) | `test_with_filters_only_matching_enterprises_are_returned` |
| ③ `GET /api/mini/map/streets` 사전 | code/name/district_name | `test_street_dictionary.py` 4개 |
| bbox 0.05° 스냅 + 필터 캐시 5분 | 타일 캐시 + SHA-256 키, TTL 300s | `test_cache.py` 11개, `test_cache_backends.py` 8개 |
| 기술 스택: PG16/SQLAlchemy 2/Alembic/Redis | 전부 적용 (Redis는 설정 시) | `test_infra.py`, `docs/pg-roundtrip.txt` |
| 산출물: OpenAPI 조각, README, pytest | `docs/openapi.yaml|json`, `README.md`, `docs/test-results.txt` | `test_openapi_*` |

---

## 2. 라운드별 발견·수정

### Round 1 — 기준선 감사 (22:07–22:35)

기존 PoC는 인메모리 dict 기반으로, 스펙의 기술 스택(PG16·SQLAlchemy 2·Alembic·Redis)과
캐시·커서·PII 요건을 코드로 증명할 수 없었습니다. `/tmp/p_2181.json`이 사라져
`GET /api/v1/problems/2181`로 스펙을 재조회해 체크리스트를 만들고(위 1장), 다음을 재구축했습니다.

| 발견 | 수정 |
| --- | --- |
| float 파싱으로 2.0° 경계가 표현 오차에 흔들림, NaN/inf·위경도 범위 미검증 | `Decimal` 파싱 + `is_finite` + lng±180/lat±90, 오류코드 `BBOX_MALFORMED/OUT_OF_RANGE/TOO_LARGE` |
| 캐시 키가 `:` 구분 문자열 → `type="a:b"` vs `category="b:"` 충돌 가능 | 정규화 JSON의 SHA-256 키(값에 구분자 포함돼도 안전) |
| bbox 스냅 캐시에서 넓은 뷰포트 결과가 좁은 뷰포트에 새는 문제 | 타일 집계를 캐시하되 응답 직전에 요청 bbox로 재필터 |
| 커서가 offset 정수 → 페이지 사이 삽입 시 중복/누락 | (자원수, UUID) keyset + HMAC 서명 + street/필터 fingerprint 바인딩 |
| 인메모리 dict라 AC4·PII·N+1을 실DB로 증명 불가 | SQLAlchemy 2 모델 + Alembic 초기 마이그레이션 + PostgreSQL 16.2 실측 |
| 필터 없을 때 자원 0개 기업 제외 (스펙은 "필터가 있을 때만" 제외) | `LEFT JOIN` + 필터 시에만 `HAVING` |

Round 1 종료 시 114 tests passed.

### Round 2 — 적대적 입력·캐시·PII (22:35–22:50)

추가한 공격면과 결과:

* bbox 퍼즈 200회, 커서 퍼즈 100회 → **500 응답 0건** (200/422만).
* SQL 메타문자(`' OR '1'='1`, `'; DROP TABLE ...`)를 필터·street path에 주입 → 모두 파라미터 바인딩, 테이블 무손상.
* `type`/`category` 값이 서로 뒤바뀐 조합(`A/B` vs `B/A`)도 캐시 키 2개로 분리됨을 실측.
* 태그 순서·중복(`b,a` vs `a,b,a`) → 동일 키 hit.
* TTL 경계: 299.999s hit, **정확히 300s에서 miss** (인메모리 시계 주입).
* 같은 타일 안의 넓은 bbox → 좁은 bbox 재요청 시 캐시 hit이면서 결과는 좁은 영역만.
* 기업 연락처·주소를 심고 points/enterprises/streets/OpenAPI 원문 전체에서 검색 → 0건.
* 멀티테넌트(다른 org/site) 데이터가 어떤 엔드포인트에도 나오지 않음.
* 동시 요청 12스레드 → 전부 동일 응답, 예외 0.
* 잘못된 커서(서명 위조, v=2, 음수 count, UUID 아님) → 422 `CURSOR_INVALID`, 다른 street/필터 커서 → `CURSOR_MISMATCH`.

이 과정에서 테스트 자체의 오류 3건(타일 밖 bbox 기대, 마지막 페이지 재요청, 과학적 표기 span)을
발견해 바로잡았습니다.

### Round 3 — 성능·쿼리 플랜·정적 검사 (22:50–23:30)

**핵심 결함 발견: 대량 시드 직후 첫 포인트 요청이 45~63초.**
서버 로그(`log_min_duration_statement`)로 확인한 결과 애그리게이션 SELECT 자체가 **46,633 ms**였습니다.
원인은 통계 갱신 전(reltuples≈1) 플래너가 리소스 2,000행을 기준으로 nested loop를 선택하고,
차가운 디스크에서 index lookup 2,000회가 누적된 것. 두 가지로 수정:

1. **리소스를 기업 단위로 먼저 집계**한 서브쿼리(`GROUP BY enterprise_id`)로 바꿔 조인 행 수를
   리소스 수(2,000) → 기업 수(400)로 축소. 조인 카디널리티가 리소스 수에 비례하지 않게 됨.
2. 대량 시드 테스트에서 운영과 동일하게 `ANALYZE` 수행(autovacuum이 유지하는 상태 재현).

수정 후 fresh 클러스터에서 해당 테스트 46s → **13s(테스트 전체, 쿼리 자체는 ms 단위)**, 전체 스위트 147 passed.
추가로:

* 마이그레이션과 모델의 `server_default` 불일치(`enterprise_geo.status`, `resources.status/review_status`)를
  `compare_metadata` drift 테스트로 검출 → 모델에 `server_default` 추가해 drift 0.
* 단일 컬럼 `deleted_at` 인덱스 3개가 플래너를 오도해 인덱스 검증 테스트가 흔들림 → 제거하고
  bbox 테스트를 선택도 높은 데이터(400 street, 좁은 뷰포트)로 바꿔 `ix_map_streets_bbox` 사용을 실측.
* N+1 검증: points 1 statement, enterprises 페이지 ≤2 statement(존재확인+페이지), dictionary 1 statement.
* GIN(`?|` 태그 필터) 인덱스 사용 EXPLAIN 확인.

### Round 4 — 클린룸·실 HTTP·Alembic 왕복 (23:30–23:45)

* 새 venv(`pip install -r requirements-dev.txt`)에서 **147 passed** (SQLAlchemy 2.1.9, FastAPI 0.165.1, psycopg 3.3.9).
* `scripts/pg_roundtrip.py`: PostgreSQL 16.2에서 upgrade → downgrade(base) → upgrade PASS, 인덱스 7종 확인.
* `scripts/live_smoke.sh`: uvicorn 실기동 후 healthz/points(필터 2종)/enterprises/dictionary/422/캐시 카운터 확인.
  → `docs/live-smoke.txt`
* `ruff check`, `ruff format --check`, `mypy app` 모두 통과.

### Round 5 — 최종 적대적 재점검 (2026-12-03 23:37 ~ 2026-12-04 00:20)

사용자 지시("각각 한번만 더 점검해. 제대로.")로 실시한 제3자 관점 감사입니다.
스펙 원문을 `GET /api/v1/problems/2181`에서 다시 받아 코드·테스트·README·OpenAPI와 1:1 대조하고,
전용 클러스터·새 클린룸 venv·실제 Redis에서 처음부터 끝까지 다시 돌렸습니다.

**발견·수정 (실결함 4건 + 하드닝 5건)**

| 발견 | 영향 | 수정 |
| --- | --- | --- |
| **street path에 NUL(`%00`)** 이 들어오면 psycopg가 예외를 던져 **500** | 적대적 입력으로 서버 오류 유발 가능 | `street_code`·필터 값의 NUL을 `422 VALIDATION_ERROR`로 거부, 컨트롤 문자 퍼즈 60회 테스트 추가 |
| **필터 없는 포인트에서 자원 0개 기업의 거리가 사라짐** — ②는 "필터가 있을 때만" 자원 0개 기업을 제외하라고 했는데 ①은 무조건 내부 조인이라 같은 규칙이 적용되지 않음 | 스펙 문구("视野范围内有会员企业的街道点位")와 ②의 규칙에 어긋남. AC 4 검사에서 `ok` 기업 1개(무자원) + `failed` 기업 조합 시 포인트가 아예 없어질 수 있음 | 필터 없을 때만 `LEFT JOIN`으로 바꿔 `resource_count=0` 포인트를 반환; 정렬이 자원수 내림차순이라 300개 상한에서도 자원 보유 거리가 먼저 남음. 무자원 거리·필터 시 제외 테스트 추가 |
| **`MAP_MAX_POINTS` 환경변수로 300 상한을 올릴 수 있음** | 운영 실수 한 번으로 티켓 계약(최대 300) 위반 | `validate()`에서 1~300 범위 강제(내릴 수만 있음) + 테스트 |
| **`python scripts/export_openapi.py`가 문서된 그대로는 실패** (`app` 미발견) | 납품 후 검수자가 명령을 그대로 실행하면 오류 | 스크립트에 루트 `sys.path` 부트스트랩 추가, 그대로 실행해 재생성 확인 |
| `pyproject.toml`의 pytest 설정이 `pytest.ini`와 중복 → 매 실행 경고 | 검수 로그에 경고가 남음 | 중복 섹션 제거 |
| `MAP_DEBUG` 기본값이 `true` | 프로덕션 기본 배포에서 디버그/캐시 초기화 엔드포인트 노출 | 기본 `false`로 변경, `.env.example`·스모크 스크립트·README 갱신 |
| `default_page_size`·`max_page_size` 설정이 실제로 쓰이지 않음(라우터에 10/50 하드코딩) | 설정을 바꿔도 동작이 안 바뀌는 죽은 구성 | 라우터가 설정값을 사용하도록 배선, 상한 초과 시 `422 VALIDATION_ERROR` + 테스트 |
| `docs/openapi.json`이 앱과 어긋나도 잡아내지 못함 | 산출물(OpenAPI 조각) 불일치 위험 | 스냅샷↔앱 구조 대조 테스트 추가 |
| 미사용 `StreetListOut` 스키마, 미정리 `.gitignore` | 패키징 잔여물 | 삭제, 빌드·커버리지·로그·`pgdata/` 무시 추가 |

**추가 검증**

* 실제 Redis 6.2 (`redis-server`, 포트 56379): 원자 TTL(`TTL` 0<ttl≤300), 네임스페이스만 지우는 `clear()`,
  손상 엔트리 miss 처리, 장애 시 무예외 강등, **엔드포인트 경로**까지 6 tests PASS → `docs/redis-live.txt`
* 전용 클러스터 `clawhunt_2181_recheck_mig`에서 `alembic upgrade head → alembic check`
  (`No new upgrade operations detected`) `→ downgrade base → upgrade head` → `docs/alembic-cycle.txt`
* bbox·커서·street code 퍼즈, NUL/컨트롤 문자, 5,000자 path, 10,000자 커서, `limit=1e3`,
  emoji 필터, 1e-999999999 지수 등 15종 추가 탐침 → **500 응답 0건**
* 티켓 URL 그대로(`type=&category=&industry_tags=`, `cursor=`) 200 확인, 정확히 2.0° 정사각 bbox의
  모서리 거리 포함 확인 (`tests/test_spec_contract.py` 10개)
* 패키징 감사: `poc-2181/` 안에 `spec.json`·실키 `.env`·`.pg*` 없음, `.venv`/캐시/`__pycache__`는
  `.gitignore`로 제외, `requirements*.txt`만으로 클린 설치 재현

Round 5 종료 시 **170 passed** (Redis 미기동 시 164 passed + 6 skipped), ruff/mypy 통과.

### Round 6 — ClawHunt 사전검사(precheck) 지적 대응 (2026-12-04 00:40~01:05 KST)

제출 전 플랫폼 사전검사(`POST /api/v1/problems/2181/solution/precheck`, dry-run)가 두 가지를
지적해 납품 전에 고쳤습니다. 제출은 하지 않았고, 코드·문서·테스트만 보강했습니다.

| 지적 | 실제 상태 | 조치 |
|---|---|---|
| `critic:safety` — 디버그 엔드포인트가 캐시 키(=다른 호출자의 bbox·필터)를 노출하고 삭제까지 허용, `MAP_CURSOR_SECRET`에 하드코딩 기본값이 있어 "비밀은 환경변수에서만" 규약 위반 | 지적이 타당했습니다. 기본값이 꺼져 있어도 경로가 존재했고, `stats()`가 키 원문을 반환했으며, 커서 서명 키에 저장소에 있는 기본값이 있었습니다 | ① `MAP_DEBUG=true`일 때만 디버그 라우터를 **등록**(아니면 경로 자체가 없고 OpenAPI에도 없음) ② 카운터는 `entries` 개수만 반환하고 **키 원문 제거** ③ 캐시 삭제는 `X-Debug-Token` 헤더가 `MAP_DEBUG_TOKEN`과 일치해야만 허용(아니면 403) ④ `DATABASE_URL`·`MAP_CURSOR_SECRET`(16자 이상)에서 **코드 기본값을 완전히 제거**하고 없으면 기동 실패, `MAP_DEBUG=true`면 `MAP_DEBUG_TOKEN` 필수 |
| `critic:reproducibility` — 표준 `pytest -q`가 살아있는 PostgreSQL을 요구해 "결정적 오프라인 테스트" 주장과 모순, DB 출처가 모호 | `pgserver` 휠이 PG16 바이너리를 **내장**하고 있어 네트워크가 필요 없지만, README가 그 사실과 대체 경로를 충분히 설명하지 못했습니다 | ① README 5장에 오프라인 재현 절차를 명시(내장 바이너리·임시 클러스터·unix socket·종료 시 삭제, `TEST_DATABASE_URL` 대체 경로) ② 세션 전역 **소켓 가드**를 conftest에 추가해 비루프백 TCP 연결은 즉시 실패 ③ 그 가드가 살아 있음을 확인하는 테스트 추가 |
| (부수) `scripts/export_openapi.py`가 이제 환경변수를 요구 | 문서 생성기는 런타임 비밀이 필요 없지만, 임의 기본값을 되살리면 위 지적이 반복됩니다 | 스크립트가 필요한 두 변수와 실행 예시를 명확히 안내하고 종료, README 명령에도 반영 |

추가된 테스트 5개: 디버그 카운터에 키 원문이 없음, 토큰 없는 삭제는 403, 프로덕션 앱에 디버그
경로·OpenAPI 항목이 없음, `Settings.from_env`의 필수 비밀 검증, 소켓 가드 동작 확인.

최종 상태: **175 passed** (Redis 미기동 시 169 passed + 6 skipped), ruff/ruff format/mypy 통과,
실제 PG 16.2에서 `upgrade → downgrade → upgrade` PASS, uvicorn 스모크 PASS.

---

## 3. 실측 명령과 출력 (요약)

```
$ python -m pytest -v          # Round 5 시점 기록; Round 6 이후 전문은 docs/test-results.txt (175 passed)
... 170 passed, 1 warning in 124.81s (0:02:04)

$ ruff check app tests alembic scripts && ruff format --check app tests alembic scripts && mypy app
All checks passed!
32 files already formatted
Success: no issues found in 15 source files

$ python scripts/pg_roundtrip.py
PostgreSQL: PostgreSQL 16.2 ...
upgrade head: OK
downgrade base: OK
tables removed on downgrade: OK
upgrade head (round trip): OK
tables: alembic_version, enterprise_geo, enterprises, map_streets, resources
indexes: ix_enterprise_geo_street_status, ix_enterprises_site_deleted, ix_map_streets_bbox,
         ix_resources_live, ix_resources_tags_gin, uq_enterprise_geo_enterprise, uq_map_streets_site_code
RESULT: PASS

$ DATABASE_URL=... bash scripts/live_smoke.sh
{"status":"ok","database":"ok","cache":"memory"}
{"items":[{"street_code":"S004",...},{"street_code":"S005",...}],"truncated":false}
status=422 {"detail":"BBOX_TOO_LARGE",...}
SMOKE: PASS
```

전문: `docs/test-results.txt`, `docs/pg-roundtrip.txt`, `docs/alembic-cycle.txt`,
`docs/live-smoke.txt`, `docs/redis-live.txt`.

---

## 4. 남은 한계 / 인수인계 메모

1. **캐시 신선도** — 스펙대로 5분 캐시이므로 만료 직후 리소스가 최대 5분간 카운트에 남을 수 있습니다
   (README에 명시). 즉시 반영이 필요하면 `DELETE /_debug/cache` (`MAP_DEBUG=true`일 때).
2. **`enterprise_geo.street_code`는 FK가 아닌 코드 참조** — street code가 PK가 아니어서 복합 FK 대신
   (site_id, code) 유니크 인덱스로 무결성을 유지합니다. 필요 시 후속 마이그레이션에서 복합 FK 가능.
3. **커서 서명 키** — 기본값은 개발용입니다. 운영 배포 시 `MAP_CURSOR_SECRET` 교체 필수(README 체크리스트).
4. **물리적 한계** — `safety_max_rows=5000`을 넘는 타일은 `truncated=true`로 보수적 표기합니다
   (0.05° 타일에서는 현실적으로 발생하지 않음).
5. **Redis 서버 바이너리는 저장소에 포함되지 않습니다** — 실서버 검증은 `TEST_REDIS_URL` 설정 시에만
   돌고(6 tests), 미설정이면 스텁 단위 테스트로 대체됩니다. 두 경로 모두 이번 라운드에 통과했습니다.
6. **좌표계** — bbox·거리 좌표 모두 WGS84 도 단위이며, antimeridian(경도 ±180 교차) bbox는 지원하지
   않습니다(`min_lng < max_lng` 요구, 422). 티켓 범위(도시 단위 뷰포트)에서는 영향이 없습니다.

---

## 5. 산출물 파일

```
app/            config, db, models, schemas, cache, cursor, geo, filters, errors,
                services/points.py, services/enterprises.py, routers/mini_map.py, main.py, seed.py
alembic/        env.py + versions/0001_initial.py
tests/          175 tests (bbox, aggregation, enterprise cards, cache, cache backends,
                dictionary, infra, units, adversarial, spec contract, real Redis)
scripts/        export_openapi.py, pg_roundtrip.py, live_smoke.sh
docs/           openapi.yaml, openapi.json, test-results.txt, pg-roundtrip.txt,
                alembic-cycle.txt, live-smoke.txt, redis-live.txt, QA-LOOP-REPORT.md
README.md, requirements.txt, requirements-dev.txt, alembic.ini, pyproject.toml, docker-compose.yml,
Makefile, .env.example, .gitignore
```
