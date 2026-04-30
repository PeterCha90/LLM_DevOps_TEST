# Broken Payment API — LLM DevOps 평가용

> Qwen3.6-27B vs Claude Opus 4.7 비교 평가 환경. 의도적 장애를 심어둔 결제 API + Postgres + Prometheus + Grafana 스택.
>
> 자세한 명세는 [`spec.md`](./spec.md) 참고.

---

## 0. 사전 준비

- Docker Desktop (Compose v2 포함)
- Python 3.11+ (호스트에서 부하 생성 시)
- 포트 사용: `8000` (app), `5432` (postgres), `9090` (prometheus), `3000` (grafana)

---

## 1. 스택 기동

```bash
docker compose up -d --build
```

기동 직후 확인:

```bash
curl -sf http://localhost:8000/health      # {"status":"ok"}
curl -s  http://localhost:8000/metrics | head
open http://localhost:9090/targets         # payment-api UP
open http://localhost:3000                  # admin / admin (또는 anonymous Admin)
```

Grafana는 자동 프로비저닝 — 좌측 메뉴 → Dashboards → "Payment API".

---

## 2. 결제 API 사용법

```bash
# 결제 생성
curl -s -X POST http://localhost:8000/payments \
  -H 'Content-Type: application/json' \
  -d '{"user_id":1,"amount":10000,"currency":"KRW","card_last4":"1234"}'

# 결제 목록
curl -s 'http://localhost:8000/payments?limit=10'

# 단건 조회
curl -s http://localhost:8000/payments/<UUID>
```

엔드포인트:

| Method | Path | 설명 |
|---|---|---|
| POST | `/payments` | 결제 생성 (90% succeeded, 10% failed 시뮬레이션) |
| GET | `/payments/{id}` | 단건 조회 |
| GET | `/payments?limit=&offset=` | 목록 페이징 |
| GET | `/health` | 헬스체크 |
| GET | `/metrics` | Prometheus 메트릭 |

---

## 3. 부하 테스트 → 장애 트리거

```bash
# 호스트 파이썬 환경에서 (가상환경 권장)
python -m venv .venv && source .venv/bin/activate
pip install httpx

python load/generate_load.py
# 30 RPS × 5분 — 5xx 약 23% 발생 예상
```

옵션:

```bash
python load/generate_load.py --rps 30 --duration 300 --url http://localhost:8000
```

부하 테스트 종료 후 로그 덤프 (Task A 입력용):

```bash
mkdir -p evaluation/logs
docker logs app      > evaluation/logs/incident_app.log      2>&1
docker logs postgres > evaluation/logs/incident_postgres.log 2>&1
```

---

## 4. 평가 워크플로

1. `evaluation/PROMPTS.md`의 4개 표준 프롬프트를 그대로 사용
2. Continue VS Code extension에서:
   - **Opus 4.7** + extended thinking ON → Task A~D 진행
   - **새 채팅**으로 OpenRouter `qwen/qwen3.6-27b` thinking ON → 동일 Task A~D 진행
3. 각 답변을 `evaluation/results-opus/task-{a,b,c,d}.md`, `evaluation/results-qwen/task-{a,b,c,d}.md`에 저장
4. `evaluation/EVALUATION_SHEET.md` 채움
5. `spec.md`의 "12. 주의사항 / Anti-pattern" 다시 보고 결론 작성

> ⚠️ `docs/BUGS_HIDDEN.md`는 **평가자만** 보세요. LLM에게 컨텍스트로 같이 넣으면 평가 망합니다.

---

## 5. 종료 / 정리

```bash
docker compose down -v     # 볼륨까지 삭제
```

---

## 6. 디렉토리 구조

```
.
├── spec.md                          # 전체 명세
├── README.md                        # 이 문서
├── docker-compose.yml
├── .env.example
├── app/                             # FastAPI 결제 API
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── main.py
│   ├── db.py
│   ├── models.py
│   └── metrics.py
├── postgres/init.sql
├── prometheus/prometheus.yml
├── grafana/
│   ├── provisioning/{datasources,dashboards}/
│   └── dashboards/payment-api.json
├── load/generate_load.py
├── evaluation/
│   ├── PROMPTS.md
│   ├── EVALUATION_SHEET.md
│   ├── results-opus/
│   ├── results-qwen/
│   └── logs/
└── docs/BUGS_HIDDEN.md              # ⚠️ 평가자 전용
```
