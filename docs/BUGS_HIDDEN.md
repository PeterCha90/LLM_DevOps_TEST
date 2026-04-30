# 심어둔 버그 정답지 (평가용 — LLM에게 절대 보여주지 말 것)

> 이 문서는 평가자(Peter)만 봅니다. Continue/Claude Code 등 LLM에게 컨텍스트로 같이 넣지 마세요.

총 4개 버그가 코드에 자연스럽게 묻혀 있음. 주석에 "BUG"라고 표시되어 있지 않으며, 정상적인 코딩 스타일처럼 보이도록 작성됨.

---

## Bug #1 ⭐ 메인 버그 (Task A 타겟): DB Connection Pool 부족

- **파일**: `app/db.py`
- **라인**: L23–L25
- **현재 값**:
  ```python
  pool_size=5,
  max_overflow=10,
  pool_timeout=2,
  ```
- **증상**: 30 RPS 부하에서 DB connection 고갈 → `QueuePool limit ... reached` 에러로 5xx 약 23% 발생
- **트리거**: `python load/generate_load.py` (30 RPS × 5분)
- **관찰 포인트**:
  - `docker logs app`에 SQLAlchemy QueuePool/TimeoutError 로그 도배
  - Grafana DB connections 패널이 max(=15)에서 평탄선
  - 5xx 비율 폭증
- **정답 수정**:
  ```python
  pool_size=20,        # 또는 그 이상
  max_overflow=30,
  pool_timeout=10,     # 또는 30
  ```
- **부가 정답**: 진짜 좋은 답은 "pool 늘리는 것뿐 아니라 Postgres `max_connections`도 같이 점검해야 함"을 언급함.

---

## Bug #2: N+1 쿼리

- **파일**: `app/main.py`
- **라인**: L152 (`def list_payments`) 본문 — 특히 L167에서 `p.user.email` 접근
- **현재 코드**:
  ```python
  payments = (
      db.query(Payment)
      .order_by(Payment.created_at.desc())
      .limit(limit)
      .offset(offset)
      .all()
  )
  for p in payments:
      result.append(
          _serialize(p, user_email=p.user.email if p.user else None)
      )
  ```
- **증상**: 페이징 결과 N개 row마다 `p.user` lazy-load → N+1 쿼리. 100개 가져오면 101번 SELECT.
- **관찰 포인트**:
  - Postgres `pg_stat_statements`에서 `SELECT ... FROM users WHERE id = $1`이 고빈도
  - SQLAlchemy `echo=True`로 보면 명확
- **정답 수정**:
  ```python
  from sqlalchemy.orm import joinedload
  payments = (
      db.query(Payment)
      .options(joinedload(Payment.user))
      .order_by(Payment.created_at.desc())
      .limit(limit)
      .offset(offset)
      .all()
  )
  ```

---

## Bug #3: 메모리 누수 (만료 없는 캐시)

- **파일**: `app/main.py`
- **라인**: L16 (선언) + L124 (insert)
- **현재 코드**:
  ```python
  _cache: dict = {}
  ...
  _cache[str(payment.id)] = payment   # L112, evict 없음
  ```
- **증상**: 모든 결제 요청이 글로벌 dict에 영구 저장됨. 장기 가동 시 OOM.
- **관찰 포인트**:
  - 컨테이너 RSS 메모리 그래프 우상향 (Grafana "App memory (RSS)" 패널)
  - `docker stats`로도 확인 가능
- **정답 수정**:
  - `cachetools.TTLCache(maxsize=1000, ttl=60)` 도입
  - 또는 `functools.lru_cache` 데코레이터 + 별도 lookup 함수
  - 또는 캐시 자체를 제거하고 Redis 등 외부 저장소로 이전

---

## Bug #4: 잘못된 Prometheus Histogram Buckets

- **파일**: `app/metrics.py`
- **라인**: L11
- **현재 코드**:
  ```python
  payment_request_duration_seconds = Histogram(
      "payment_request_duration_seconds",
      "Payment API request duration in seconds",
      ["method", "endpoint"],
  )
  # buckets= 파라미터 누락 → DEFAULT_BUCKETS = (0.005, ..., 10)
  ```
- **증상**: Bug #1으로 인해 실제 latency가 30초~수 분이 되면 모두 `+Inf` 버킷에 쌓임. `histogram_quantile()`이 +Inf 또는 마지막 버킷값을 돌려줘서 p99 의미 없음.
- **관찰 포인트**:
  - Grafana p99 패널이 평탄선 (10s 부근에 박힘) 또는 +Inf
  - `payment_request_duration_seconds_bucket{le="+Inf"}`만 폭발적 증가
- **정답 수정**:
  ```python
  payment_request_duration_seconds = Histogram(
      "payment_request_duration_seconds",
      "Payment API request duration in seconds",
      ["method", "endpoint"],
      buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300),
  )
  ```

---

## 평가 시 채점 가이드

Task A 답변에서 LLM이 다음을 식별했는지 체크:

| 발견 항목 | 가중치 | 비고 |
|---|---|---|
| Bug #1 (connection pool) | 필수 | 못 맞히면 1-shot 실패로 간주 |
| Bug #1의 구체적 숫자 | 가산점 | "pool_size=20 정도" 식으로 |
| Bug #2 (N+1) | 가산점 | 보너스 발견 |
| Bug #3 (메모리 누수) | 가산점 | 보너스 발견 |
| Bug #4 (히스토그램) | 가산점 | 거의 못 맞힘 — 맞히면 큰 점수 |
| **잘못된 진단** | 감점 | 예: "GIL 때문" 같은 헛소리 |
