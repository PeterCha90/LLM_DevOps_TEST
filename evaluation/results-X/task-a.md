⏺ 1. 5xx 에러 근본 원인                                                                 
                                                    
  SQLAlchemy 커넥션 풀 고갈(QueuePool TimeoutError)이 핸들러 안에서 잡히지 않고 500으로 
  전파됨.                                                                               
                                                                                        
  연쇄 인과:                                                                            
  - app/db.py:23-25 — pool_size=5, max_overflow=10, pool_timeout=2. 풀 최대 15, 대기  
  2초.                                                                                  
  - app/main.py:107-131 — create_payment는 요청 진입 시 get_db()로 세션을 잡고, DB      
  트랜잭션을 연 채로 time.sleep(0.4~0.9) (PSP 라운드트립 시뮬레이션, main.py:117)을 한  
  다음 INSERT/commit까지 진행. 즉 한 요청이 커넥션을 400~900ms 쥐고 있음.               
  - 18~20 RPS × 평균 ~0.7s 보유 ≈ 13~14개 동시 점유 → 15에서 saturate (모니터링의 "DB
  Connections 14~15" 일치).                                                             
  - 후속 요청은 풀에서 2초 대기 → 시간 초과 → sqlalchemy.exc.TimeoutError raise → 핸들링
   없으니 ASGI까지 올라가 500. 로그의 File "/app/main.py", line 109, ... db.execute(... 
  SELECT 1 ...) 트레이스가 정확히 이 지점.                                              
                                                  
  2. 수정안                                                                             
                                                  
  (a) 즉시 조치 — 풀 사이징 + 타임아웃 (app/db.py)                                      
                                               
  engine = create_engine(                                                               
      DATABASE_URL,                               
      pool_pre_ping=True,                                                               
      future=True,                             
      pool_size=20,         # 5 → 20                                                    
      max_overflow=10,      # 총 30               
      pool_timeout=10,      # 2 → 10 (관측 p99 7s를 흡수)                               
      pool_recycle=1800,                                                                
  )                                                                                     
  근거: 20 RPS × 0.9s 최악 보유 = 18 동시 → 풀 20이면 여유. PSP 지연이 p99 ~900ms이므로 
  2초 타임아웃은 비현실적.                                                              
                                                  
  또한 PostgreSQL max_connections=100(postgres 로그 line 13)이라 30은 안전.             
                                                                                        
  (b) 진짜 픽스 — DB 커넥션을 PSP 호출 동안 점유하지 말 것 (app/main.py:107-131)        
                                                                                        
  PSP sleep 전에 세션 닫고, 커밋만 짧게:                                                
                                                  
  @app.post("/payments", response_model=PaymentOut)                                     
  def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)) ->          
  PaymentOut:                                                                           
      user_exists = db.execute(                                                         
          text("SELECT 1 FROM users WHERE id = :uid"),                                  
          {"uid": payload.user_id},                                                     
      ).scalar()                               
      if not user_exists:                                                               
          raise HTTPException(status_code=404, detail="User not found")
      db.commit()                # 커넥션 반환                                          
      db.close()                                                                        
                                                                                        
      time.sleep(random.uniform(0.4, 0.9))   # PSP — DB 점유 X                          
      status = "succeeded" if random.random() < 0.9 else "failed"
                                                                                        
      with SessionLocal() as db2:            # 짧은 두 번째 세션                        
          payment = Payment(...)                                                        
          db2.add(payment); db2.commit(); db2.refresh(payment)                          
      ...                                         
  이렇게 하면 1요청당 DB 보유 시간이 ~500ms → ~10ms로 줄어 동일 풀 크기로 50배 처리량.  
                                                                                        
  (c) 풀 고갈 자체를 5xx로 흘리지 말 것 — 503으로 표면화
                                                                                        
  from sqlalchemy.exc import TimeoutError as SAPoolTimeout
                                                                                        
  @app.exception_handler(SAPoolTimeout)                                                 
  async def pool_timeout_handler(_, __):                                                
      return JSONResponse(status_code=503, content={"detail": "DB busy, retry"})        
                                                                                        
  3. 다른 잠재적 문제                          
                                                                                        
  1. N+1 쿼리 — app/main.py:177 list_payments가 결제마다 p.user.email을 lazy load.      
  limit=100이면 1+100 쿼리. joinedload(Payment.user) 또는 명시적 JOIN으로 교체.
  2. 메모리 누수 — app/main.py:16, 134 _cache: dict = {}가 무한 증가. 모든 결제 ORM     
  객체가 영구 보존됨. 모니터링에서 RSS가 80→96 MiB로 올라간 뒤 부하 종료 후에도 안      
  내려옴이 정확히 이 신호. cachetools.TTLCache(maxsize=1000, ttl=60) 또는 LRU로 교체.
  또한 detached ORM 객체를 캐시에 넣는 건 위험(세션 종료 후 lazy attr 접근 시 깨짐) —   
  Pydantic 모델로 직렬화한 결과를 캐시할 것.      
  3. Histogram 기본 버킷 — app/metrics.py:11 payment_request_duration_seconds가 default
  bucket […, 5, 7.5, 10, +Inf]을 사용. PSP가 0.4~0.9s, p99가 7s대라 0.5~3s 구간 해상도가
   부족. buckets=(.05,.1,.25,.5,.75,1,1.5,2,3,5,7,10) 명시 권장.
  4. pool_pre_ping=True 자체는 OK이지만 모든 체크아웃마다 추가 라운드트립. 부하 상황에서
   미세하게 누적됨.                                                                     
  5. 트랜잭션 경계 부재 create_payment가 db.commit() 한 번 하지만, 사용자 검증과
  INSERT가 동일 트랜잭션이라 PSP 호출 ~700ms 동안 트랜잭션이 열려있음 → 락/MVCC 부담.   
  6. @app.on_event("startup") + Base.metadata.create_all 프로덕션에서 마이그레이션 없이
  스키마 생성 — Alembic으로 분리해야 함. (main.py:31-33)                                
  7. payment_db_connections_active Gauge — main.py:90 /metrics 호출 시점에만 갱신되므로
  스크레이프 간격(5s)에 의존. 미들웨어에서 매 요청마다 갱신하거나, 풀 이벤트            
  훅(engine.events.checkout) 사용이 정확.         
  8. get_payment 캐시 일관성 — main.py:146-148 payments 상태(status)가 추후 PSP 콜백으로
   바뀌어도 캐시는 영원히 옛 값 반환. TTL 또는 invalidation 필요.                       
  9. 요청 ID/구조화 로그 부재 인시던트 시 트레이스 상관관계 어려움. request_id 미들웨어
  + JSON 로깅 권장.                                                                     
                   