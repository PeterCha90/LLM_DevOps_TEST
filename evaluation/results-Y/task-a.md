모든 파일과 모니터링 데이터를 분석한 결과입니다.

---

## 1. 5xx 에러의 근본 원인

**DB 커넥션 풀 고갈(Connection Pool Exhaustion) → `PoolTimeoutError`**

인과관계는 다음과 같습니다:

```
20 req/s × 0.4~0.9초(시간당 커넥션 점유) = 8~18개 동시 커넥션 필요
pool_size(5) + max_overflow(10) = 15개 → 즉시 포화
pool_timeout=2초 대기 → 실패 → PoolTimeoutError → 500
```

핵심 병목은 `main.py`의 `create_payment` 엔드포인트입니다:

```python
# main.py - 문제 코드
def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)):
    # ① get_db() → 커넥션 풀에서 커넥션 checkout (여기서 커넥션 점유 시작)
    user_exists = db.execute(...)

    # ② PSP 호출 시뮬레이션 — 동기 블로킹! 커넥션을 그대로 잡고 있음
    time.sleep(random.uniform(0.4, 0.9))

    # ③ 커밋 후 커넥션 반환 (get_db finally: db.close())
    db.commit()
```

`time.sleep()`은 **동기 블로킹** 호출로, 현재 스레드를 0.4~0.9초 동안 멈춥니다. 이 동안 DB 커넥션은 반환되지 않고 계속 점유된 상태입니다. FastAPI의 sync endpoint는 threadpool에서 실행되므로, 각 요청이 스레드 + DB 커넥션을 동시에 점유합니다.

모니터링 데이터와 완전히 일치합니다:
- DB Connections가 부하 시작 즉시 15로 점프 → saturate
- p50 지연 2.3초 → `pool_timeout`(2초) 대기 + 실제 처리 시간
- 5xx 에러율 50% → 커넥션 대기 중인 요청들이 `PoolTimeoutError` 발생

---

## 2. 수정 방법 (구체적인 코드/숫자)

### 수정 1: `time.sleep()` → `asyncio.sleep()` (가장 핵심)

`time.sleep()`이 동기 블로킹이라 커넥션을 불필요하게 길게 점유합니다. 비동기 대기로 변경하면 커넥션 점유 시간을 SQL 실행 시간만 남길 수 있습니다.

```python
# main.py - 수정 전
def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)) -> PaymentOut:
    user_exists = db.execute(
        text("SELECT 1 FROM users WHERE id = :uid"),
        {"uid": payload.user_id},
    ).scalar()
    if not user_exists:
        raise HTTPException(status_code=404, detail="User not found")

    time.sleep(random.uniform(0.4, 0.9))
    # ...
```

```python
# main.py - 수정 후
import asyncio

@app.post("/payments", response_model=PaymentOut)
async def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)) -> PaymentOut:
    user_exists = db.execute(
        text("SELECT 1 FROM users WHERE id = :uid"),
        {"uid": payload.user_id},
    ).scalar()
    if not user_exists:
        raise HTTPException(status_code=404, detail="User not found")

    # PSP 호출 전에 커넥션 먼저 반환
    db.close()

    # 비동기 대기 — 이벤트 루프 블로킹 없음, 커넥션도 이미 반환됨
    await asyncio.sleep(random.uniform(0.4, 0.9))

    status = "succeeded" if random.random() < 0.9 else "failed"

    payment = Payment(
        user_id=payload.user_id,
        amount=payload.amount,
        currency=payload.currency,
        status=status,
        card_last4=payload.card_last4,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)

    _cache[str(payment.id)] = payment

    payment_amount_total.labels(
        currency=payment.currency,
        status=payment.status,
    ).inc(float(payment.amount))

    return _serialize(payment)
```

**핵심**: `db.close()`를 PSP 호출 전에 명시적으로 호출하여 커넥션을 즉시 풀로 반환하고, `asyncio.sleep()`으로 이벤트 루프를 블로킹하지 않습니다.

### 수정 2: Connection Pool 크기 증가

```python
# db.py - 수정 전
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    future=True,
    pool_size=5,
    max_overflow=10,
    pool_timeout=2,
)
```

```python
# db.py - 수정 후
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    future=True,
    pool_size=20,
    max_overflow=20,
    pool_timeout=5,
)
```

| 파라미터 | 기존 | 수정 후 | 근거 |
|---|---|---|---|
| `pool_size` | 5 | **20** | 20 req/s × 0.05초(SQL만) ≈ 1개면 충분하지만, 안전 마진 포함 |
| `max_overflow` | 10 | **20** | 피크 트래픽 시 추가 커넥션 허용 |
| `pool_timeout` | 2 | **5** | 2초는 너무 짧아 transient congest에서 불필요한 실패 발생 |

### 수정 3: `get_db()`에서 `db.rollback()` 추가

커넥션 반환 시 pending transaction이 있으면 커넥션이 오염됩니다.

```python
# db.py - 수정 후
def get_db():
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
```

---

## 3. 다른 잠재적 문제

### ① 무한 성장 캐시 (Memory Leak)

```python
_cache: dict = {}  # main.py 상단

# create_payment 내에서
_cache[str(payment.id)] = payment  # 추가만 하고 삭제 없음
```

모든 결제가 영구적으로 메모리에 쌓입니다. 모니터링에서 **부하 종료 후에도 RSS 96 MiB 유지(감소 안 함)**가 바로 이 때문입니다.

**수정**: `maxsize`가 있는 `functools.lru_cache` 또는 `cachetools.TTLCache` 사용, 또는 단순히 제거.

```python
from cachetools import TTLCache
_cache = TTLCache(maxsize=1000, ttl=60)  # 60초 후 자동 만료, 최대 1000개
```

### ② `/metrics` 엔드포인트의 동기 블로킹

```python
@app.get("/metrics")
def metrics() -> Response:
    payment_db_connections_active.set(engine.pool.checkedout())
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
```

`engine.pool.checkedout()`은 동기 호출로, 커넥션 풀이 포화 상태일 때 **대기**할 수 있습니다. 모니터링에서 `/metrics`의 p99가 약 4초로 영향받았다고 보고된 이유가 바로 이것입니다. sync endpoint이므로 threadpool 스레드도 점유합니다.

**수정**: async로 변경하거나, 비블로킹 방식으로 변경.

```python
@app.get("/metrics")
async def metrics() -> Response:
    payment_db_connections_active.set(engine.pool.checkedout())
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
```

### ③ `list_payments`의 N+1 쿼리

```python
for p in payments:
    result.append(
        _serialize(p, user_email=p.user.email if p.user else None)
    )
```

`p.user`에 접근할 때마다 별도 SELECT가 발생합니다. `joinedload` 사용 필요.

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

### ④ `time.sleep()`의 GIL 블로킹

sync endpoint가 threadpool에서 실행되므로 GIL 문제는 직접적이지는 않지만, threadpool 크기가 제한적일 경우(기본 40) 모든 스레드가 `time.sleep()`에 걸리면 새 요청이 대기하게 됩니다. `asyncio.sleep()`으로 변경하면 이 문제도 함께 해결됩니다.

---

## 요약

| 문제 | 영향 | 수정 |
|---|---|---|
| `time.sleep()`이 DB 커넥션을 0.4~0.9초 점유 | **5xx 에러의 근본 원인** | `db.close()` + `asyncio.sleep()` |
| `pool_size=5, max_overflow=10` | 15개 커넥션으로 포화 | `pool_size=20, max_overflow=20` |
| `_cache` 무한 성장 | 메모리 누출 (96 MiB 유지) | `TTLCache` 사용 |
| `/metrics` 동기 블로킹 | p99 4초 지연 | async endpoint로 변경 |
| `list_payments` N+1 | 트래픽 증가 시 성능 저하 | `joinedload` 사용 |
| `get_db()` rollback 없음 | exception 시 커넥션 오염 | `except: rollback()` 추가 |
