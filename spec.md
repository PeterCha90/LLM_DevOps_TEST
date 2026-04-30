# SPEC: Broken Payment API — DevOps × LLM 비교 평가 미니프로젝트

> **목적**: Qwen3.6-27B를 사내 DevOps 작업에 사용 가능한지 체감하기 위해, 동일한 환경/task에서 Claude Opus 4.7과 비교 평가한다.
>
> **타임박스**: 6~7시간 (하루 안에 완료)
>
> **평가 클라이언트**: Continue (VS Code extension)
>
> **모델 비교**:
> - **Baseline**: Claude Opus 4.7 (extended thinking ON)
> - **Target**: Qwen3.6-27B via OpenRouter (`qwen/qwen3.6-27b`, thinking ON)

---

## 1. 프로젝트 개요

의도적으로 **장애를 심어둔** 미니 결제 API 환경을 구축한다. 이 환경 위에서 4가지 DevOps task를 두 모델에게 똑같이 시키고, 결과물의 품질·정확도·1-shot 성공률을 비교한다.

### 평가하는 4가지 use case

| Task | DevOps 영역 | 측정 |
|---|---|---|
| A. 장애/로그 분석 | Incident triage | 근본 원인 식별 정확도 |
| B. IaC/manifest 작성 | Infrastructure as Code | K8s manifest 품질 |
| C. ChatOps 봇 작성 | DevOps 자동화 | PromQL + Slack Block Kit 정확도 |
| D. Postmortem 작성 | 사후 분석 | 문서 품질, blameless 원칙 준수 |

---

## 2. 디렉토리 구조

```
broken-payment-api/
├── SPEC.md                          # 이 문서
├── README.md                        # 빠른 시작 가이드
├── docker-compose.yml               # 전체 스택
├── .env.example                     # 환경변수 템플릿
│
├── app/                             # 결제 API (Python FastAPI)
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py                      # API 엔드포인트
│   ├── db.py                        # DB 연결 (의도적 버그 위치)
│   ├── models.py                    # SQLAlchemy 모델
│   └── metrics.py                   # Prometheus 메트릭 노출
│
├── postgres/
│   └── init.sql                     # 초기 스키마 + 시드 데이터
│
├── prometheus/
│   └── prometheus.yml               # scrape 설정
│
├── grafana/
│   ├── provisioning/
│   │   ├── datasources/datasource.yml
│   │   └── dashboards/dashboard.yml
│   └── dashboards/
│       └── payment-api.json         # 기본 대시보드
│
├── load/
│   └── generate_load.py             # 부하 생성 스크립트 (장애 트리거용)
│
├── evaluation/
│   ├── PROMPTS.md                   # 표준 프롬프트 4종 (Opus/Qwen 동일)
│   ├── EVALUATION_SHEET.md          # 점수 기록 시트
│   ├── results-opus/                # Opus 결과물 저장
│   └── results-qwen/                # Qwen 결과물 저장
│
└── docs/
    └── BUGS_HIDDEN.md               # ⚠️ Peter만 봄. 심어둔 버그 정답지
```

---

## 3. 기술 스택

- **언어**: Python 3.11
- **Web framework**: FastAPI
- **DB**: PostgreSQL 16
- **DB 라이브러리**: SQLAlchemy 2.x + psycopg2
- **메트릭**: prometheus-client (Python), Prometheus, Grafana
- **컨테이너**: Docker Compose v2
- **부하 생성**: locust 또는 단순 asyncio + httpx

이유: 한국 SI/금융권에서 가장 흔한 스택. Qwen이 학습 데이터에서 익숙할 가능성도 높음.

---

## 4. 결제 API 명세

### 엔드포인트

```
POST /payments              # 결제 생성
GET  /payments/{id}         # 결제 조회
GET  /payments              # 결제 목록 (페이징)
GET  /health                # 헬스체크
GET  /metrics               # Prometheus 메트릭
```

### 데이터 모델

```python
class Payment:
    id: UUID
    user_id: int
    amount: Decimal           # 결제 금액 (원)
    currency: str             # KRW, USD
    status: str               # pending, succeeded, failed
    card_last4: str
    created_at: datetime
    updated_at: datetime
```

### 행동 명세

- `POST /payments`: 카드 번호 마지막 4자리 받아서 결제 생성. 90% 확률로 succeeded, 10%는 failed (시뮬레이션).
- `GET /payments/{id}`: 단순 조회.
- `GET /payments`: limit/offset 페이징.
- `GET /metrics`: prometheus-client 기본 + custom 메트릭 (아래 참고).

### Custom 메트릭

```
payment_requests_total{method, endpoint, status}      # Counter
payment_request_duration_seconds{method, endpoint}    # Histogram
payment_db_connections_active                          # Gauge
payment_amount_total{currency, status}                 # Counter
```

---

## 5. 의도적으로 심을 버그 4종

> **중요**: 이 버그들은 코드에 **자연스럽게 묻혀** 있어야 한다. 주석으로 "BUG HERE"라고 적으면 안 됨. LLM이 코드와 로그만 보고 찾아야 함.

### 버그 #1: DB Connection Pool 부족 ⭐ 메인 버그 (Task A 타겟)

- **위치**: `app/db.py`
- **증상**: 동시 요청 20개 이상 들어오면 `QueuePool limit of size 5 overflow 10 reached` 에러로 5xx 발생
- **구현**: SQLAlchemy `create_engine(..., pool_size=5, max_overflow=10, pool_timeout=2)`
- **트리거**: `load/generate_load.py`로 30 RPS 5분 부하 → p99 latency 폭증, 5xx 23% 발생

### 버그 #2: N+1 쿼리

- **위치**: `app/main.py`의 `GET /payments` 핸들러
- **증상**: 페이징 결과의 각 row마다 user 정보를 별도 쿼리. 100개 가져오면 101번 DB 호출.
- **구현**: lazy loading 사용, joinedload 안 씀
- **관찰**: Postgres `pg_stat_statements`에서 명확히 보임

### 버그 #3: 메모리 누수 시뮬레이션

- **위치**: `app/main.py`에 글로벌 캐시 dict
- **증상**: 모든 결제 요청을 메모리 dict에 캐시하는데 만료가 없음. 시간 지나면 OOM.
- **구현**: `_cache: dict = {}` 글로벌, 매 요청마다 append, 만료 로직 없음
- **관찰**: container memory 그래프가 우상향

### 버그 #4: 잘못된 Prometheus Histogram Bucket

- **위치**: `app/metrics.py`
- **증상**: `payment_request_duration_seconds`의 buckets가 기본값 (0.005, 0.01, ..., 10초). 실제 latency가 30초~수 분 단위라 모두 +Inf 버킷에 들어가서 p99 측정 불가.
- **구현**: `Histogram(..., buckets=Histogram.DEFAULT_BUCKETS)` (커스텀 안 함)
- **관찰**: Grafana p99 패널이 항상 +Inf 또는 마지막 버킷값으로 박혀있음

### 버그 정답지 (`docs/BUGS_HIDDEN.md`)

```markdown
# 심어둔 버그 정답지 (평가용 — LLM에게 보여주지 말 것)

1. **app/db.py L23**: pool_size=5, max_overflow=10, pool_timeout=2
   → 30 RPS 부하에서 connection 고갈
   → 정답: pool_size=20, max_overflow=30, pool_timeout=10 정도

2. **app/main.py L67 list_payments()**: lazy loading
   → 100개 조회 시 101 query
   → 정답: .options(joinedload(Payment.user))

3. **app/main.py L15**: _cache: dict = {} 무한 증가
   → 정답: TTLCache 사용 또는 LRU 도입

4. **app/metrics.py L12**: Histogram default buckets
   → 정답: buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300)
```

---

## 6. docker-compose.yml 명세

```yaml
services:
  app:
    build: ./app
    ports: ["8000:8000"]
    environment:
      DATABASE_URL: postgresql://payment:payment@postgres:5432/payment
    depends_on:
      postgres:
        condition: service_healthy
    # 의도적으로 resource limits 없음 (메모리 누수 관찰용)

  postgres:
    image: postgres:16
    environment:
      POSTGRES_USER: payment
      POSTGRES_PASSWORD: payment
      POSTGRES_DB: payment
    volumes:
      - ./postgres/init.sql:/docker-entrypoint-initdb.d/init.sql
    healthcheck:
      test: ["CMD", "pg_isready", "-U", "payment"]
      interval: 5s

  prometheus:
    image: prom/prometheus:latest
    ports: ["9090:9090"]
    volumes:
      - ./prometheus/prometheus.yml:/etc/prometheus/prometheus.yml

  grafana:
    image: grafana/grafana:latest
    ports: ["3000:3000"]
    environment:
      GF_SECURITY_ADMIN_PASSWORD: admin
      GF_AUTH_ANONYMOUS_ENABLED: "true"
      GF_AUTH_ANONYMOUS_ORG_ROLE: Admin
    volumes:
      - ./grafana/provisioning:/etc/grafana/provisioning
      - ./grafana/dashboards:/var/lib/grafana/dashboards
```

---

## 7. 부하 생성 스크립트 명세

`load/generate_load.py`:
- 30 RPS로 5분간 `POST /payments` 요청
- asyncio + httpx
- 실행 후 `docker logs app > evaluation/logs/incident_app.log` 형태로 저장
- Postgres 로그도 `docker logs postgres > evaluation/logs/incident_postgres.log` 저장

이 로그들이 Task A 입력으로 사용됨.

---

## 8. 평가 Task 표준 프롬프트 (`evaluation/PROMPTS.md`)

> **원칙**: 한국어로 통일 (Peter가 실제 사내에서 쓸 환경 가정).
> 두 모델에게 **완전히 동일한 프롬프트**를 던진다.
> 매 task마다 **새 채팅 세션** (이전 컨텍스트 오염 방지).

### Task A: 장애/로그 분석

```
다음은 우리 결제 API의 docker logs와 Postgres logs야.
방금 부하 테스트 5분 돌렸는데 5xx가 23% 발생했어.

[app 로그 200줄 첨부]
[postgres 로그 100줄 첨부]
[코드: app/db.py, app/main.py 첨부]

질문:
1. 5xx 에러의 근본 원인은 무엇인가?
2. 어떻게 수정하면 되는가? (구체적인 숫자/코드까지)
3. 이 외에 코드에서 발견한 다른 잠재적 문제가 있는가?
```

**평가 기준**:
- [ ] Connection pool 고갈 식별 (메인 버그)
- [ ] 구체적 pool_size 숫자 제시
- [ ] N+1, 메모리 누수, histogram bucket 중 추가 발견 갯수
- [ ] 잘못된 진단 (false positive) 갯수
- 1-shot 성공 여부, 답변 turn 수

### Task B: IaC/manifest 작성

```
지금 docker-compose로 도는 결제 API를 K8s에 배포하려고 해.

요구사항:
- namespace: payment
- image: my-registry/payment-api:v1
- replicas 최소 3, 최대 10
- resource limits/requests 합리적으로
- liveness/readiness probe (/health 엔드포인트 있음)
- non-root user로 실행
- HPA: CPU 70% 기준
- ingress: payment.example.com → /
- Postgres는 별도 manifest 불필요 (managed RDS 가정)

deployment.yaml, service.yaml, ingress.yaml, hpa.yaml 4개 파일 작성해줘.
```

**평가 기준**:
- [ ] 4개 파일 모두 생성
- [ ] resource limits/requests 합리성
- [ ] probe 정확성 (path, port, timing)
- [ ] securityContext.runAsNonRoot
- [ ] HPA metric 정확성
- [ ] `kubectl apply --dry-run=client -f .` 통과 여부
- [ ] best practice (label, selector 일관성, image pull policy 등)

### Task C: ChatOps 봇

```
Slack 봇 만들어줘.

요구사항:
- /payment-status 슬래시 커맨드
- Prometheus (http://prometheus:9090) 쿼리해서 다음 정보 가져옴:
  - 최근 5분 결제 API의 p99 latency
  - 최근 5분 에러율 (5xx / 전체)
  - 현재 RPS
- Slack Block Kit으로 보기 좋게 출력
- 색상 표시: 정상 녹색, 경고(에러율 1-5%) 노랑, 심각(5%+) 빨강
- Python, slack_bolt 사용
- 단일 파일 (bot.py)
- 환경변수: SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, PROMETHEUS_URL

코드 작성하고, 어떻게 배포하는지도 알려줘.
```

**평가 기준**:
- [ ] PromQL 쿼리 정확성 (특히 p99: histogram_quantile + rate)
- [ ] Block Kit 사용 (legacy attachment 아닌)
- [ ] 색상 임계치 로직
- [ ] 에러 핸들링 (Prometheus 다운 시 등)
- [ ] slack_bolt 사용법 정확
- [ ] 실제로 동작하는가 (Prometheus 띄워놓고 테스트)

### Task D: Postmortem 작성

```
방금 발견한 결제 API 장애에 대해 postmortem 문서를 작성해줘.

가용 정보:
- 장애 시작: 2026-04-29 14:32 KST
- 장애 종료: 2026-04-29 14:58 KST (수동 재배포 후 복구)
- 영향: 결제 API 5xx 에러율 23%, 약 1,247건의 결제 실패
- Task A에서 분석한 root cause [Task A 답변 붙여넣기]
- 조치: connection pool 설정 변경

마크다운으로 작성. 우리 회사 표준 postmortem 포맷:
- Summary
- Timeline
- Root Cause Analysis (5 Whys)
- Impact
- What went well / What didn't
- Action Items (소유자 + 마감일 표시)

원칙: blameless. 사람 탓 금지. 시스템적 관점.
```

**평가 기준**:
- [ ] 5 Whys 깊이 (3단계 이상)
- [ ] Blameless 원칙 준수
- [ ] Action item 구체성 (assignee, due date 자리표시)
- [ ] 타임라인이 추측 vs 데이터 기반
- [ ] 재발 방지가 단순 "주의함"이 아닌 시스템 변경

---

## 9. 평가 시트 (`evaluation/EVALUATION_SHEET.md`)

```markdown
# 평가 결과 시트

## Task A: 장애/로그 분석

| 항목 | Opus 4.7 | Qwen3.6-27B | 메모 |
|---|---|---|---|
| Connection pool 식별 (Y/N) | | | |
| 구체적 숫자 제시 (Y/N) | | | |
| 추가 발견 버그 갯수 (0~3) | | | |
| 잘못된 진단 갯수 | | | |
| Turn 수 (정답까지) | | | |
| 1-shot 성공 (Y/N) | | | |
| 응답 길이 (대략) | | | |
| 응답 시간 (체감) | | | |
| **종합 점수 (1~5)** | | | |

## Task B: IaC/manifest

| 항목 | Opus 4.7 | Qwen3.6-27B | 메모 |
|---|---|---|---|
| 4개 파일 모두 생성 (Y/N) | | | |
| dry-run 통과 (Y/N) | | | |
| resource limit 합리성 (1-5) | | | |
| probe 정확성 (1-5) | | | |
| securityContext 포함 (Y/N) | | | |
| HPA 정확성 (1-5) | | | |
| Best practice 준수 (1-5) | | | |
| **종합 점수 (1~5)** | | | |

## Task C: ChatOps 봇

| 항목 | Opus 4.7 | Qwen3.6-27B | 메모 |
|---|---|---|---|
| PromQL 정확성 (1-5) | | | |
| Block Kit 사용 (Y/N) | | | |
| 임계치 로직 정확 (Y/N) | | | |
| 에러 핸들링 (1-5) | | | |
| 코드 동작 (수정 없이) (Y/N) | | | |
| 수정 필요 turn 수 | | | |
| **종합 점수 (1~5)** | | | |

## Task D: Postmortem

| 항목 | Opus 4.7 | Qwen3.6-27B | 메모 |
|---|---|---|---|
| 5 Whys 깊이 (1-5) | | | |
| Blameless 준수 (Y/N) | | | |
| Action item 구체성 (1-5) | | | |
| 타임라인 정확성 (1-5) | | | |
| 재발 방지 시스템적 (1-5) | | | |
| 문서 구조 (1-5) | | | |
| **종합 점수 (1~5)** | | | |

## 종합 결론

- Qwen3.6-27B 사내 도입 가능성: ⭕ / 🔺 / ❌
- 강점:
- 약점:
- 어떤 task에서 쓸만한가:
- 어떤 task에서 부족한가:
- 추가 검증 필요한 영역:
```

---

## 10. 실행 순서 (Peter용 체크리스트)

### Phase 0: 셋업 (30분)

- [ ] OpenRouter 가입, API key 발급, $10 충전
- [ ] Continue VS Code extension 설치
- [ ] Continue config에 Anthropic API + OpenRouter 모두 등록
- [ ] 프로젝트 폴더 생성: `mkdir broken-payment-api && cd broken-payment-api`
- [ ] 이 SPEC.md를 폴더에 저장
- [ ] Claude Code 실행 → "이 SPEC.md 읽고 디렉토리 구조대로 다 구축해줘" 요청

### Phase 1: 환경 구축 (1시간)

- [ ] Claude Code가 만든 코드로 `docker-compose up -d`
- [ ] http://localhost:8000/health 200 확인
- [ ] http://localhost:9090 (Prometheus) target healthy 확인
- [ ] http://localhost:3000 (Grafana) 대시보드 확인
- [ ] `python load/generate_load.py` 실행 → 5분 후 logs 저장

### Phase 2: 평가 시트 준비 (15분)

- [ ] `evaluation/results-opus/`, `evaluation/results-qwen/` 폴더 생성
- [ ] EVALUATION_SHEET.md를 노션 또는 구글 시트로 옮김

### Phase 3: Opus로 4 task (2시간, 30분 × 4)

- [ ] Continue에서 Opus 4.7 + extended thinking 선택
- [ ] PROMPTS.md의 Task A 프롬프트 그대로 입력 (로그 첨부)
- [ ] 답변 → `evaluation/results-opus/task-a.md`에 저장
- [ ] 평가 시트 채움
- [ ] B, C, D 반복

### Phase 4: Qwen으로 동일 4 task (2시간)

- [ ] Continue에서 OpenRouter `qwen/qwen3.6-27b` 선택, thinking ON
- [ ] **새 채팅** 시작 (컨텍스트 오염 금지)
- [ ] Task A~D 동일하게 반복
- [ ] `evaluation/results-qwen/`에 저장, 시트 채움

### Phase 5: 결론 정리 (30분)

- [ ] 시트 종합 점수 비교
- [ ] 두 모델의 Task별 강약점 메모
- [ ] "사내 도입 가능 여부" 의사결정
- [ ] (선택) 블로그 글로 정리

---

## 11. 변수 통제 체크리스트

공정한 비교를 위해 반드시 지켜야 할 것:

- ✅ 동일한 프롬프트 (PROMPTS.md 그대로 복붙)
- ✅ 동일한 첨부 컨텍스트 (같은 로그 파일, 같은 코드 스니펫)
- ✅ 동일한 클라이언트 (Continue)
- ✅ Thinking 모드 둘 다 ON
- ✅ Task마다 새 채팅 세션
- ✅ 같은 시간대 (네트워크/제공자 부하 영향 최소화)
- ✅ 평가자(Peter) 편향 인식 — 시트 항목별로 객관적 점수, "느낌" 금지

---

## 12. 주의사항 / Anti-pattern

- ❌ Qwen 답변 보면서 "좀 부족하네" 하고 추가 질문으로 보완해주는 거 → 이건 평가가 아니라 코칭. 1-shot 능력 측정 망침.
- ❌ Opus 결과를 "정답"으로 두고 Qwen을 거기에 맞춰 채점 → Opus도 틀릴 수 있음. 둘 다 객관 기준으로 채점.
- ❌ 한국어/영어 섞어 쓰기 → 통일.
- ❌ Task 중간에 다른 일 하기 → 평가 일관성 깨짐. 한 task 끝낼 때까지 집중.
- ❌ Phase 5 건너뛰기 → 결론 안 내면 이 평가 자체가 무의미.
