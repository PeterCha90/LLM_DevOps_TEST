모든 파일이 생성되었습니다. 전체 내용을 정리해 드리겠습니다.

✅ 생성된 파일

Apply
.
├── bot.py                  # 메인 봇 코드 (Slack Bolt + Prometheus)
├── requirements.txt        # Python 의존성
├── Dockerfile              # 컨테이너 이미지
├── docker-compose.yml      # 로컬 개발용
├── config.example          # 환경 변수 예시
├── README.md               # 문서
└── k8s/
    ├── deployment.yaml     # K8s Deployment
    └── secret.yaml         # K8s Secret
📁 핵심 코드 구조 (bot.py)

Apply
Slack /payment-status
        │
        ▼
  ┌─────────────┐
  │  slack_bolt  │  ← Socket Mode (Webhook 불필요)
  └──────┬──────┘
         │
    ┌────▼────┐
    │  Query   │  ← 3개 Prometheus 쿼리 병렬 실행
    │Prometheus│
    └────┬────┘
         │
    ┌────▼──────────────────────────┐
    │  Block Kit Response Builder   │
    │                               │
    │  🟢 에러율 < 1%   → 녹색      │
    │  🟡 에러율 1-5%  → 노랑      │
    │  🔴 에러율 ≥ 5%  → 빨강      │
    └───────────────────────────────┘
Prometheus 쿼리
메트릭	쿼리
P99 Latency	histogram_quantile(0.99, rate(http_request_duration_seconds_bucket{method="POST",handler="/payment"}[5m]))
Error Rate	sum(rate(...code=~"5.."[5m])) / sum(rate(...[5m]))
RPS	sum(rate(http_requests_total{method="POST",handler="/payment"}[5m]))
🚀 배포 방법
1. Slack App 설정 (필수)
api.slack.com/apps → Create New App → From scratch
OAuth & Permissions → Bot Token Scopes: commands, chat:write → Install to Workspace
Socket Mode → Enable (서버 없이도 동작)
Slash Commands → /payment-status 생성 (Request URL 비워둠)
Basic Information → Signing Secret 복사
2. 환경 변수 설정
Bash
Run
cp config.example .env
# .env 편집:
# SLACK_BOT_TOKEN=xoxb-...
# SLACK_SIGNING_SECRET=...
# PROMETHEUS_URL=http://prometheus:9090
3. 실행 (3가지 방법)
Docker Compose (가장 간단)
Bash
Run
docker compose up --build -d
로컬 직접 실행
Bash
Run
pip install -r requirements.txt
export SLACK_BOT_TOKEN=xoxb-...
export SLACK_SIGNING_SECRET=...
export PROMETHEUS_URL=http://prometheus:9090
python bot.py
Kubernetes
Bash
Run
# Secret에 실제 값으로 교체 후
kubectl apply -f k8s/secret.yaml
kubectl apply -f k8s/deployment.yaml
📸 Slack에서 보이는 결과

Apply
┌─────────────────────────────────────────────┐
│ 🟢 Payment API Status                       │
│                                             │
│ Metrics window: last 5m                     │
│ Collected at 2025-01-15 10:30:00 UTC       │
│                                             │
│  P99 Latency      Error Rate      RPS       │
│  142ms            0.12%         234.5       │
│                                             │
│  [📊 View in Prometheus]                    │
└─────────────────────────────────────────────┘
에러율이 5% 이상이면 전체가 빨간색으로 바뀌고 :rotating_light: CRITICAL 경고가 추가됩니다.

⚠️ 주의사항
Prometheus 메트릭 레이블이 다른 경우 bot.py의 get_p99_latency(), get_error_rate(), get_rps() 함수에서 레이블을 수정하세요
Socket Mode를 사용하므로 외부 IP/도메인이 필요 없습니다
Health check 엔드포인트가 :8080에서 동작합니다 (K8s liveness probe용)