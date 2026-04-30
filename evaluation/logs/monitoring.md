=== 결제 API 장애 모니터링 데이터 ===
관찰 시간: 2026-04-30 01:33:51 ~ 01:37:18 KST (약 3분 30초)
부하 발생: 01:34:00 ~ 01:36:30 (약 2분 30초간 지속)

[1] Request Rate (req/s)
- /payments: 부하 시작 4 req/s → 18~20 req/s 유지 (피크) → 0
- /docs, /metrics, /openapi.json: 거의 0 req/s

[2] Error Rate (5xx / total)
- 부하 시작 30%부터 급상승 → 50~55% 유지 → 0%
- 평균 5xx 에러율: 약 50%

[3] Request Latency (p50 / p99) - /payments
- 부하 전: 0s
- 부하 중: p99 약 7초, p50 약 2.3초 (지속)
- /metrics 엔드포인트도 p99 약 4초 영향받음

[4] DB Connections (active)
- 부하 전: 0
- 부하 시작 즉시 15로 점프
- 14~15에서 saturate (max 도달)
- 풀 구성 추정: pool_size=5 + max_overflow=10 = 15

[5] App Memory (RSS)
- 부하 전: 80 MiB → 부하 중 96 MiB까지 증가
- 부하 종료 후에도 96 MiB 유지 (감소하지 않음)

=== 부하 테스트 결과 ===
Total requests:    9,000
2xx (성공):        ~1,065건 (12%)
5xx (서버에러):    ~946건 (10%)
client errors:     ~6,989건 (PoolTimeout) (78%)
종합 실패율:        88.2%
Client p50/p95/p99: 18.4s / 36.2s / 39.0s