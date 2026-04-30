"""Prometheus metrics for the payment API."""
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)


payment_request_duration_seconds = Histogram(
    "payment_request_duration_seconds",
    "Payment API request duration in seconds",
    ["method", "endpoint"],
)


payment_requests_total = Counter(
    "payment_requests_total",
    "Total payment API requests",
    ["method", "endpoint", "status"],
)


payment_db_connections_active = Gauge(
    "payment_db_connections_active",
    "Active DB connections currently checked out from the pool",
)


payment_amount_total = Counter(
    "payment_amount_total",
    "Total payment amount processed",
    ["currency", "status"],
)


__all__ = [
    "CONTENT_TYPE_LATEST",
    "generate_latest",
    "payment_amount_total",
    "payment_db_connections_active",
    "payment_request_duration_seconds",
    "payment_requests_total",
]
