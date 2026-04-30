방금 발견한 결제 API 장애에 대해 postmortem 문서 작성해줘.

장애 모니터링 데이터:
@evaluation/logs/monitoring.md

Root cause 분석 (Task A에서 확인):
[Task A 답변에서 root cause 부분 복붙]

타임라인:
- 01:34:00 부하 시작 (30 RPS)
- 01:34:00 DB pool active 0→15 (max)
- 01:34:30 5xx 에러율 50% 진입
- 01:34:30 p99 latency 7초까지 폭증
- 01:36:30 부하 종료
- 01:37:00 시스템 정상화

영향: 9000건 시도 중 약 88% 실패 (5xx + PoolTimeout)

마크다운으로 작성. 표준 postmortem 포맷:
- Summary
- Timeline
- Root Cause Analysis (5 Whys)
- Impact
- What went well / What didn't
- Action Items (소유자 + 마감일 표시)

원칙: blameless. 사람 탓 금지. 시스템적 관점.