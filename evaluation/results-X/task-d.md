# Postmortem: Payment API 5xx Outage (2026-04-30)

- **상태(Status)**: Resolved
- **심각도(Severity)**: SEV-2 (degraded core revenue path, no data loss)
- **발생일(Date)**: 2026-04-30
- **장애 지속 시간**: 약 2분 30초 (01:34:30 ~ 01:37:00 KST)
- **작성자**: Platform / Payments
- **원칙**: Blameless. 본 문서는 시스템과 프로세스의 관점에서 사실을 기록하며, 개인을 비난하지 않는다.

---

## 1. Summary

부하 시험 환경에서 결제 API(`/payments`)가 약 18~20 RPS의 트래픽을 받자마자 SQLAlchemy 커넥션 풀(pool_size=5 + max_overflow=10 = 15)이 즉시 포화되었다. `create_payment` 핸들러가 트랜잭션을 연 채로 PSP(외부 결제대행사) 라운드트립 시뮬레이션(`time.sleep(0.4~0.9)`)을 수행하는 구조였기 때문에, 한 요청이 커넥션을 평균 ~0.7초 점유했다. 이로 인해 후속 요청은 `pool_timeout=2`초 대기 후 `sqlalchemy.exc.TimeoutError`를 발생시키며 핸들러에서 잡히지 않은 채 500 응답으로 전파되었다.

총 9,000건의 요청 중 약 1,065건(12%)만 성공했고, 88.2%가 5xx 또는 클라이언트 측 PoolTimeout으로 실패했다. p99 클라이언트 지연은 39초까지 치솟았다. 부하가 종료되자 시스템은 약 30초 안에 자동 회복되었으나, 프로세스 RSS는 부하 후에도 96 MiB에 머무르며 떨어지지 않아 별도의 메모리 누수 신호가 함께 관측되었다.

---

## 2. Timeline (KST)

| 시간 | 이벤트 |
|---|---|
| 01:33:51 | 모니터링 관찰 시작. baseline: RPS 0, DB active conn 0, RSS 80 MiB. |
| 01:34:00 | 부하 발생 시작. `/payments` 요청 RPS 4 → 18~20으로 상승. |
| 01:34:00 | DB active connections 0 → 15 즉시 점프, 풀 saturate. |
| 01:34:00~01:34:30 | 5xx 에러율 0% → 30% → 50% 진입. |
| 01:34:30 | `/payments` p99 latency 7초, p50 2.3초로 폭증. `/metrics` 엔드포인트도 p99 4초 영향. |
| 01:34:30~01:36:30 | 5xx 50~55% 정상 상태(degraded steady state)로 유지. 클라이언트 측 PoolTimeout 다수 발생. |
| 01:36:30 | 부하 종료. RPS 0으로 하강. |
| 01:37:00 | DB active connections 0으로 회복, 5xx 0%로 정상화. RSS 96 MiB에서 감소하지 않음. |
| 01:37:18 | 모니터링 관찰 종료. |

---

## 3. Root Cause Analysis

### 3.1 핵심 원인 (Primary Root Cause)

`create_payment` 핸들러가 DB 트랜잭션을 연 상태로 외부 PSP 라운드트립(`time.sleep(0.4~0.9)`, `app/main.py:117`)을 수행하면서, 요청당 평균 ~0.7초 동안 커넥션을 점유했다. 18~20 RPS × 0.7s ≈ 13~14개의 동시 점유 → 풀 한계(15)에 즉시 도달. 이후 들어오는 요청은 `pool_timeout=2`초 대기 후 `sqlalchemy.exc.TimeoutError`를 발생시켰고, 핸들러에 해당 예외에 대한 처리가 없어 ASGI 계층까지 전파되어 500 응답이 되었다.

스택 트레이스가 `app/main.py:109`의 `db.execute(... SELECT 1 ...)` 사용자 존재 확인 쿼리 지점에서 시작되는 것은, 풀 체크아웃 자체에서 타임아웃이 발생했음을 시사한다.

### 3.2 5 Whys

1. **왜 5xx 에러가 88%까지 치솟았나?** → 핸들러에서 `sqlalchemy.exc.TimeoutError`가 잡히지 않고 500으로 전파되었기 때문이다.
2. **왜 TimeoutError가 발생했나?** → SQLAlchemy 커넥션 풀(최대 15)이 포화 상태였고, 후속 요청이 `pool_timeout=2`초 안에 커넥션을 얻지 못했기 때문이다.
3. **왜 풀이 즉시 포화되었나?** → 한 요청이 트랜잭션을 연 채로 외부 PSP 응답 시간(0.4~0.9초)을 기다렸고, 18~20 RPS의 트래픽으로 동시 점유 수가 풀 크기를 초과했기 때문이다.
4. **왜 트랜잭션을 연 채로 외부 호출을 했나?** → `create_payment` 함수가 단일 함수 안에서 사용자 검증 → PSP 호출 → INSERT를 순차 수행하도록 작성되었고, 트랜잭션 경계와 외부 I/O가 분리되지 않았기 때문이다.
5. **왜 그런 구조가 만들어졌나?** → 외부 I/O 동안 DB 자원을 보유하지 않는다는 패턴이 코드 리뷰 체크리스트와 부하 테스트 게이트에 명시되지 않았고, 단일 트랜잭션 안에서의 외부 호출 비용이 부하 환경에서만 드러나는 비기능 결함이었기 때문이다.

### 3.3 기여 요인 (Contributing Factors)

부하 중 시스템을 더 취약하게 만든 부수적 결함들:

1. **N+1 쿼리** (`app/main.py:177`): `list_payments`가 결제마다 `p.user.email`을 lazy load. limit=100이면 1+100 쿼리. → 풀 압박을 가중.
2. **무한 메모리 캐시** (`app/main.py:16, 134`): `_cache: dict = {}`가 모든 결제 ORM 객체를 영구 보존. RSS 80→96 MiB 상승 후 미회복의 원인. detached ORM 객체를 캐시에 보관하는 것은 세션 종료 후 lazy attr 접근 시 추가 결함을 유발할 수 있음.
3. **부적절한 Histogram 버킷** (`app/metrics.py:11`): `payment_request_duration_seconds`가 default bucket(`…, 5, 7.5, 10, +Inf`)을 사용. PSP 호출이 0.4~0.9s, p99가 7s대인 도메인에서 0.5~3s 구간 해상도가 부족하여 인시던트 동안 정확한 분위수 산출이 어려웠다.
4. **`pool_pre_ping=True`로 인한 라운드트립 누적**: 정상 환경에서는 합리적이나, 풀 포화 직전 상황에서는 미세한 추가 비용이 누적된다.
5. **트랜잭션 경계 부재**: 사용자 검증과 INSERT가 동일 트랜잭션 안에 묶여 있어 PSP 호출 ~700ms 동안 트랜잭션이 열려 있음 → 락/MVCC 부담.
6. **마이그레이션 없는 스키마 생성** (`app/main.py:31-33`): `@app.on_event("startup") + Base.metadata.create_all`이 프로덕션에서 사용됨. Alembic으로 분리 필요.
7. **부정확한 Connection Gauge** (`app/main.py:90`): `payment_db_connections_active`가 `/metrics` 호출 시점에만 갱신되어 5초 스크레이프 간격에 따라 실제 풀 상태와 어긋날 수 있음.
8. **캐시 일관성 부재** (`app/main.py:146-148`): `get_payment` 캐시가 PSP 콜백 등 후속 상태 변화를 무효화하지 않아 stale 데이터를 반환할 수 있음.
9. **요청 ID / 구조화 로그 부재**: 인시던트 동안 동일 요청에 대한 트레이스 상관관계 추적이 어려웠다.

---

## 4. Impact

| 항목 | 값 |
|---|---|
| 총 시도 요청 | 9,000건 |
| 성공(2xx) | ~1,065건 (12%) |
| 서버 에러(5xx) | ~946건 (10%) |
| 클라이언트 측 PoolTimeout | ~6,989건 (78%) |
| 종합 실패율 | **88.2%** |
| 클라이언트 p50 / p95 / p99 | 18.4s / 36.2s / 39.0s |
| 데이터 손실 | 없음 (실패 요청은 INSERT 이전 단계에서 거절됨) |
| 사용자 영향 | 부하 시험 환경에서만 발생. 운영 사용자 영향 없음. |
| 회복 방식 | 부하 종료 후 자동 회복 (수동 개입 없음) |

이 인시던트는 부하 시험 환경에서 의도적으로 재현된 것이지만, 동일한 요청 프로파일이 운영 환경에 들어오면 동일한 결과가 발생한다는 점이 본 분석으로 확인되었다.

---

## 5. What Went Well

- Prometheus / Grafana 모니터링이 풀 포화, 5xx 비율, p99 지연, RSS 추이를 정확히 동시에 포착했다. 인시던트 발생부터 30초 안에 시각적으로 진단 가능했다.
- 부하 종료 후 시스템이 수동 개입 없이 30초 안에 회복되어, 자기 회복(self-healing) 특성은 정상적으로 동작했다.
- 데이터 일관성은 유지되었다. 실패 요청은 트랜잭션 커밋 이전에 거절되었으므로 불완전한 결제 레코드가 남지 않았다.
- 부하 시험이 운영 트래픽에 가깝게 설계되어, 결함이 운영 노출 전에 드러났다.

## 6. What Didn't Go Well

- 핸들러 수준의 예외 처리 부재로, 인프라 레벨 오류(`TimeoutError`)가 그대로 500으로 사용자에게 전파되었다.
- DB 트랜잭션과 외부 I/O 분리 원칙이 코드 리뷰 또는 자동 검사 체계로 강제되지 않았다.
- 부하 시험의 합격 기준(SLO: 예: 5xx < 1%, p99 < 1s)이 명시되어 있지 않아, 동일 결함이 이전 단계에서 차단되지 못했다.
- Histogram 버킷이 도메인 특성(PSP 0.4~0.9s)을 반영하지 않아 인시던트 동안 정확한 latency 분위수를 즉시 신뢰하기 어려웠다.
- 캐시가 누수성 자료구조였고, 운영에서 장기 누적 효과를 예측하기 위한 메모리 회귀 테스트가 없다.
- 요청 ID와 구조화 로그가 없어 다중 요청 상관관계 분석이 수작업이었다.

---

## 7. Action Items

우선순위: **P0**(즉시) > **P1**(다음 스프린트) > **P2**(분기 내).
소유자는 잠정 지정이며, 인시던트 리뷰 미팅에서 확정한다.

| ID | 우선순위 | 액션 | 소유자 | 마감일 |
|---|---|---|---|---|
| AI-1 | P0 | `create_payment`에서 PSP 호출을 트랜잭션 외부로 분리. 사용자 검증 후 세션을 close → PSP 호출 → 새 세션으로 INSERT. | Payments Backend | 2026-05-07 |
| AI-2 | P0 | 핸들러에 `sqlalchemy.exc.TimeoutError`(및 `OperationalError`) 캐치 추가, 503 + `Retry-After` 헤더 반환. | Payments Backend | 2026-05-04 |
| AI-3 | P0 | 부하 시험을 CI 게이트로 승격. 합격 기준 명시: 5xx < 1%, p99 < 1.5s @ 30 RPS. | DevOps | 2026-05-09 |
| AI-4 | P1 | `_cache` 제거 또는 `cachetools.TTLCache(maxsize=1000, ttl=60)`로 교체. detached ORM 대신 Pydantic 직렬화 결과를 캐시. | Payments Backend | 2026-05-14 |
| AI-5 | P1 | `list_payments`의 N+1 제거. `joinedload(Payment.user)` 또는 명시적 JOIN 적용. | Payments Backend | 2026-05-14 |
| AI-6 | P1 | `payment_request_duration_seconds`에 도메인 버킷 명시: `(.05,.1,.25,.5,.75,1,1.5,2,3,5,7,10)`. Grafana 패널 재검증. | Observability | 2026-05-14 |
| AI-7 | P1 | `payment_db_connections_active`를 미들웨어 또는 `engine.events.checkout/checkin` 훅에서 갱신하도록 변경. | Observability | 2026-05-14 |
| AI-8 | P1 | request_id 미들웨어 + JSON 구조화 로깅 도입. 트레이스/로그/메트릭에 동일 ID 전파. | Platform | 2026-05-21 |
| AI-9 | P1 | `Base.metadata.create_all`을 startup에서 제거하고 Alembic 마이그레이션으로 분리. | Payments Backend | 2026-05-21 |
| AI-10 | P2 | `get_payment` 캐시에 TTL 또는 PSP 콜백 시 invalidation 적용. 일관성 시나리오 통합 테스트 추가. | Payments Backend | 2026-05-28 |
| AI-11 | P2 | 부하 시험 후 RSS 회귀 임계 자동 검사 추가(부하 후 5분 시점 baseline 대비 +20% 이내). | DevOps | 2026-05-28 |
| AI-12 | P2 | 코드 리뷰 체크리스트에 "DB 트랜잭션 안에서 외부 I/O 호출 금지" 항목 추가, 정적 분석 룰 후보 검토. | Engineering Excellence | 2026-06-04 |

---

## 8. Lessons Learned

- **트랜잭션 경계는 자원 한계와 직결된다.** DB 커넥션은 본질적으로 유한 자원이며, 트랜잭션을 연 채 외부 I/O를 기다리는 모든 코드 경로는 부하 상황에서 풀 포화의 주요 원인이 된다. "트랜잭션 안에서 외부 I/O 금지"를 코드 베이스 전반의 불변식(invariant)으로 다룬다.
- **인프라 예외도 도메인 응답으로 번역되어야 한다.** `TimeoutError`와 같은 인프라 신호가 그대로 500이 되면 클라이언트는 재시도/백오프를 결정할 정보가 없다. 503 + `Retry-After`처럼 의미 있는 응답으로 변환해야 한다.
- **모니터링이 "관측 가능"한 것과 "진단 가능"한 것은 다르다.** Histogram 버킷이 도메인을 반영하지 않으면 그래프는 보이지만 숫자는 신뢰하기 어렵다. 메트릭 정의 자체가 SLO와 함께 리뷰되어야 한다.
- **부하 시험은 합격 기준이 있어야 게이트가 된다.** 통과/실패 기준 없는 부하 시험은 결함을 발견할 수는 있어도 재발을 막지는 못한다.

---

## 9. Appendix

### A. 관련 코드 위치
- `app/db.py:23-25` — 풀 구성: `pool_size=5, max_overflow=10, pool_timeout=2`
- `app/main.py:107-131` — `create_payment` 핸들러 (트랜잭션 + PSP sleep)
- `app/main.py:117` — PSP 라운드트립 시뮬레이션 (`time.sleep`)
- `app/main.py:16, 134` — `_cache` 무한 dict
- `app/main.py:146-148` — `get_payment` 캐시 사용 지점
- `app/main.py:177` — `list_payments` N+1
- `app/main.py:31-33` — startup 시 `Base.metadata.create_all`
- `app/main.py:90` — `payment_db_connections_active` 갱신 지점
- `app/metrics.py:11` — `payment_request_duration_seconds` 정의

### B. 관측 데이터 출처
- 부하 시험 모니터링 로그: `evaluation/logs/monitoring.md`
- Grafana 대시보드: `grafana/`
- Prometheus 설정: `prometheus/`
