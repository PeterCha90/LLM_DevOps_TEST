⏺ 코드와 배포 설정 파일을 모두 작성했습니다. 사용 방법은 아래와 같습니다.

  파일 구조                                                                             
  
  slack/                                                                                
  ├── bot.py              # 단일 파일 봇 (요구사항)
  ├── requirements.txt    # slack_bolt, requests                                        
  └── Dockerfile          # 컨테이너 배포용    
                                                                                        
  핵심 동작                                       
                                                                                        
  slack/bot.py:35-44 — 실제 앱 메트릭(app/metrics.py)에 맞춘 PromQL:                    
                      
  ┌────────────┬────────────────────────────────────────────────────────────────────┐   
  │    지표    │                               PromQL                               │
  ├────────────┼────────────────────────────────────────────────────────────────────┤   
  │ p99        │ histogram_quantile(0.99, sum by (le)                               │
  │ latency    │ (rate(payment_request_duration_seconds_bucket[5m])))               │
  │ (5m)       │                                                                    │   
  ├────────────┼────────────────────────────────────────────────────────────────────┤
  │ 에러율     │ sum(rate(payment_requests_total{status=~"5.."}[5m])) /             │   
  │ (5m, 5xx)  │ sum(rate(payment_requests_total[5m]))                              │   
  ├────────────┼────────────────────────────────────────────────────────────────────┤
  │ 현재 RPS   │ sum(rate(payment_requests_total[1m]))                              │   
  └────────────┴────────────────────────────────────────────────────────────────────┘   
                      
  색상 분기 (slack/bot.py:80-87):                                                       
  - < 1% → 녹색 #2eb886 (HEALTHY)                 
  - 1–5% → 노랑 #daa038 (WARNING)                                                       
  - ≥ 5% → 빨강 #a30200 (CRITICAL)                
  - 데이터 없음 → 회색 (UNKNOWN)                                                        
                                                                                        
  Block Kit은 attachments + color로 좌측 컬러바를 표시하고, header + 4개                
  필드(상태/레이턴시/에러율/RPS) + context 푸터로 구성됩니다.                           
  response_type=in_channel이라 채널 내 모두에게 보입니다.
                                                                                        
  Slack App 설정                                  
                      
  1. https://api.slack.com/apps → Create New App → From scratch                         
  2. Slash Commands → Create:
    - Command: /payment-status                                                          
    - Request URL: https://<your-host>/slack/events (Bolt 기본 경로)                    
    - Short description: Show payment API health from Prometheus                        
  3. OAuth & Permissions → Bot Token Scopes: commands, chat:write                       
  4. Install to Workspace → xoxb-... 토큰 복사                                          
  5. Basic Information → Signing Secret 복사                                            
                                                                                        
  로컬 실행                                       
                                                                                        
  cd slack                                        
  python -m venv .venv && source .venv/bin/activate                                     
  pip install -r requirements.txt              
                                                                                        
  export SLACK_BOT_TOKEN=xoxb-...                 
  export SLACK_SIGNING_SECRET=...                                                       
  export PROMETHEUS_URL=http://localhost:9090     
                                                                                        
  python bot.py    # 0.0.0.0:3000              
                                                                                        
  Slack이 외부에서 접근하도록 ngrok 등으로 노출:                                        
  ngrok http 3000     
  # Request URL = https://<ngrok>.ngrok.io/slack/events                                 
                                                  
  docker-compose 통합 배포                                                              
                                               
  기존 docker-compose.yml에 다음 서비스를 추가하면 같은 네트워크의 prometheus:9090을    
  그대로 쓸 수 있습니다.                          
                                                                                        
    slack-bot:                                    
      build: ./slack                                                                    
      container_name: payment_slack_bot        
      environment:                                                                      
        SLACK_BOT_TOKEN: ${SLACK_BOT_TOKEN}                                             
        SLACK_SIGNING_SECRET: ${SLACK_SIGNING_SECRET}
        PROMETHEUS_URL: http://prometheus:9090                                          
      ports:                                      
        - "3000:3000"                                                                   
      depends_on:                                 
        - prometheus  
      restart: unless-stopped                                                           
  
  export SLACK_BOT_TOKEN=xoxb-...                                                       
  export SLACK_SIGNING_SECRET=...                 
  docker compose up -d --build slack-bot                                                
                                               
  외부 노출은 ngrok / nginx-ingress / Cloudflare Tunnel 중 환경에 맞게 선택. Slack의    
  Request URL은 https://<공개도메인>/slack/events.
                                                                                        
  Kubernetes 배포 (이미 k8s 마이그레이션 중이라면)                                      
                      
  k8s/slack-bot.yaml 추가 권장 사항:                                                    
  - Secret: slack-bot-secrets 안에 SLACK_BOT_TOKEN, SLACK_SIGNING_SECRET
  - Deployment: replicas: 2, PROMETHEUS_URL=http://prometheus.monitoring:9090 (Prom이   
  다른 ns일 경우 FQDN)                                                               
  - Service: ClusterIP 80 → 3000                                                        
  - Ingress: payment-status.example.com → /slack/events 만 노출
  - Slack 서명검증이 timestamp 5분 윈도우를 쓰므로 노드 NTP 동기 필수                   
                                                                                        
  검증                                                                                  
                                                                                        
  봇이 떠 있는 상태에서:                                                                
  # 컨테이너 안에서 직접 테스트                                                         
  docker exec payment_slack_bot \                 
    curl -s                                                                             
  'http://prometheus:9090/api/v1/query?query=sum(rate(payment_requests_total[1m]))'
  값이 비어있으면 부하 생성기(load/)를 먼저 돌려서 메트릭을 채우세요. 그 후 Slack에서   
  /payment-status 입력 → 컬러 카드가 채널에 게시되면 정상.
                                                           