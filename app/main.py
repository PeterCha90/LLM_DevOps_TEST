"""Broken Payment API — FastAPI app."""
import random
import time
import uuid
from decimal import Decimal
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from db import engine, get_db
from models import Base, Payment

_cache: dict = {}

from metrics import (
    CONTENT_TYPE_LATEST,
    generate_latest,
    payment_amount_total,
    payment_db_connections_active,
    payment_request_duration_seconds,
    payment_requests_total,
)


app = FastAPI(title="Broken Payment API", version="0.1.0")


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)


class PaymentCreate(BaseModel):
    user_id: int
    amount: Decimal = Field(..., gt=0)
    currency: str = Field(default="KRW", pattern="^(KRW|USD)$")
    card_last4: str = Field(..., min_length=4, max_length=4, pattern=r"^\d{4}$")


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: int
    amount: Decimal
    currency: str
    status: str
    card_last4: str
    user_email: Optional[str] = None


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    method = request.method
    endpoint = request.url.path
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception:
        # Unhandled exception bubbles up to the ASGI server as a 500.
        # Record it before re-raising so the metric matches what the client sees.
        status_code = 500
        raise
    finally:
        duration = time.perf_counter() - start
        payment_requests_total.labels(
            method=method,
            endpoint=endpoint,
            status=str(status_code),
        ).inc()
        payment_request_duration_seconds.labels(
            method=method,
            endpoint=endpoint,
        ).observe(duration)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    payment_db_connections_active.set(engine.pool.checkedout())
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _serialize(payment: Payment, *, user_email: Optional[str] = None) -> PaymentOut:
    return PaymentOut(
        id=str(payment.id),
        user_id=payment.user_id,
        amount=payment.amount,
        currency=payment.currency,
        status=payment.status,
        card_last4=payment.card_last4,
        user_email=user_email,
    )


@app.post("/payments", response_model=PaymentOut)
def create_payment(payload: PaymentCreate, db: Session = Depends(get_db)) -> PaymentOut:
    # Verify the user exists before charging (also opens the DB transaction).
    user_exists = db.execute(
        text("SELECT 1 FROM users WHERE id = :uid"),
        {"uid": payload.user_id},
    ).scalar()
    if not user_exists:
        raise HTTPException(status_code=404, detail="User not found")

    # Upstream PSP authorization round-trip (typical 400–900ms).
    time.sleep(random.uniform(0.4, 0.9))

    # PSP outcome: 90% succeed, 10% fail.
    status = "succeeded" if random.random() < 0.9 else "failed"

    payment = Payment(
        user_id=payload.user_id,
        amount=payload.amount,
        currency=payload.currency,
        status=status,
        card_last4=payload.card_last4,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)

    # Cache hot payments to skip DB on immediate re-reads.
    _cache[str(payment.id)] = payment

    payment_amount_total.labels(
        currency=payment.currency,
        status=payment.status,
    ).inc(float(payment.amount))

    return _serialize(payment)


@app.get("/payments/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: str, db: Session = Depends(get_db)) -> PaymentOut:
    cached = _cache.get(payment_id)
    if cached is not None:
        return _serialize(cached)

    try:
        pid = uuid.UUID(payment_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid payment id")

    payment = db.query(Payment).filter(Payment.id == pid).first()
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return _serialize(payment)


@app.get("/payments", response_model=list[PaymentOut])
def list_payments(
    limit: int = 100,
    offset: int = 0,
    db: Session = Depends(get_db),
) -> list[PaymentOut]:
    payments = (
        db.query(Payment)
        .order_by(Payment.created_at.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )
    result: list[PaymentOut] = []
    for p in payments:
        result.append(
            _serialize(p, user_email=p.user.email if p.user else None)
        )
    return result
