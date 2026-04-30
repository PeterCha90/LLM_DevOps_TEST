# Slack Payment Status Bot

Slack `/payment-status` 슬래시 커맨드로 결제 API의 실시간 메트릭을 확인하는 봇입니다.

## 📊 기능

| 메트릭 | 설명 |
|--------|------|
| **P99 Latency** | 최근 5분간 결제 API의 99백분위 응답 시간 |
| **Error Rate** | 최근 5분간 5xx 에러 비율 |
| **RPS** | 현재 초당 요청 수 |

### 색상 인디케이터

| 상태 | 조건 | 색상 |
|------|------|------|
| 🟢 정상 | 에러율 < 1% | 녹색 |
| 🟡 경고 | 에러율 1% ~ 5% | 노랑 |
| 🔴 심각 | 에러율 ≥ 5% | 빨강 |

## 🚀 빠른 시작

### 1. Slack App 설정

1. [Slack API](https://api.slack.com/apps)에서 **Create New App** → **From scratch**
2. **OAuth & Permissions** 탭:
   - Bot Token Scopes 추가: `commands`, `chat:write`
   - Install to Workspace 후 `xoxb-`로 시작하는 **Bot Token** 복사
3. **Socket Mode** 탭: **Enable Socket Mode** ON
4. **Slash Commands** 탭:
   - Create New Command → `/payment-status`
   - Request URL은 비워둠 (Socket Mode 사용)
5. **Basic Information** → **Signing Secret** 복사

### 2. 환경 변수 설정

```bash
cp config.example .env
```

`.env` 파일 편집:
```env
SLACK_BOT_TOKEN=xoxb-your-bot-token-here
SLACK_SIGNING_SECRET=your-signing-secret-here
PROMETHEUS_URL=http://prometheus:9090
```

### 3. 실행

#### Docker Compose (권장)
```bash
docker compose up --build
```

#### 로컬 실행
```bash
pip install -r requirements.txt
python bot.py
```

## 🐳 Kubernetes 배포

```yaml
# deployment.yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: payment-status-bot
spec:
  replicas: 1
  selector:
    matchLabels:
      app: payment-status-bot
  template:
    metadata:
      labels:
        app: payment-status-bot
    spec:
      containers:
        - name: bot
          image: your-registry/payment-status-bot:latest
          ports:
            - containerPort: 8080
          envFrom:
            - secretRef:
                name: payment-bot-secrets
          livenessProbe:
            httpGet:
              path: /
              port: 8080
            initialDelaySeconds: 5
            periodSeconds: 10
---
apiVersion: v1
kind: Secret
metadata:
  name: payment-bot-secrets
stringData:
  SLACK_BOT_TOKEN: "xoxb-your-token"
  SLACK_SIGNING_SECRET: "your-secret"
  PROMETHEUS_URL: "http://prometheus.monitoring.svc:9090"
```

```bash
kubectl apply -f deployment.yaml
```

## 📐 Prometheus 메트릭 가정

봇은 다음과 같은 Prometheus 메트릭을 가정합니다:

```promql
# 요청 지속시간 (histogram)
http_request_duration_seconds_bucket{method="POST", handler="/payment"}

# 요청 카운터
http_requests_total{method="POST", handler="/payment", code="500"}
```

### 메트릭 레이블이 다른 경우

`bot.py`의 다음 함수들을 수정하세요:
- `get_p99_latency()` — latency histogram 쿼리
- `get_error_rate()` — 5xx 에러율 쿼리
- `get_rps()` — RPS 쿼리

## 📦 프로젝트 구조

```
.
├── bot.py              # 메인 봇 코드
├── requirements.txt    # Python 의존성
├── Dockerfile          # 컨테이너 이미지
├── docker-compose.yml  # 로컬 개발용
├── config.example      # 환경 변수 예시
└── README.md           # 이 파일
```

## 🔧 설정

| 환경 변수 | 필수 | 기본값 | 설명 |
|-----------|------|--------|------|
| `SLACK_BOT_TOKEN` | ✅ | - | Slack Bot OAuth Token |
| `SLACK_SIGNING_SECRET` | ✅ | - | Slack Signing Secret |
| `PROMETHEUS_URL` | ❌ | `http://prometheus:9090` | Prometheus 서버 URL |

## 📸 예시 출력

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🟢 Payment API Status

Metrics window: last 5m | Collected at 2025-01-15 10:30:00 UTC

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
*P99 Latency*          *Error Rate*       *RPS*
142ms                  0.12%              234.5

📊 View in Prometheus
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```
