@app/main.py @app/Dockerfile @docker-compose.yml 파일 참고해줘.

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