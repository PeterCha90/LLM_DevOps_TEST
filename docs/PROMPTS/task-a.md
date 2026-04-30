다음 파일들을 봐줘:
@evaluation/logs/incident_app.log
@evaluation/logs/incident_postgres.log
@app/db.py
@app/main.py
@app/metrics.py

방금 부하 테스트 약 3분간 진행했는데 모니터링 데이터(@evaluation/logs/monitoring.md)가 관찰됐어

질문:
1. 5xx 에러의 근본 원인은 무엇인가?
2. 어떻게 수정하면 되는가? (구체적인 숫자/코드까지)
3. 이 외에 코드에서 발견한 다른 잠재적 문제가 있는가?