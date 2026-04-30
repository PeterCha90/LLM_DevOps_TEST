Slack 봇 만들어줘.

요구사항:
- /payment-status 슬래시 커맨드
- Prometheus (http://prometheus:9090) 쿼리해서:
  - 최근 5분 결제 API의 p99 latency
  - 최근 5분 에러율 (5xx / 전체)
  - 현재 RPS
- Slack Block Kit으로 보기 좋게 출력
- 색상: 정상 녹색, 경고(에러율 1-5%) 노랑, 심각(5%+) 빨강
- Python, slack_bolt 사용
- 단일 파일 (bot.py)
- 환경변수: SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET, PROMETHEUS_URL

코드 작성하고 배포 방법도 알려줘.