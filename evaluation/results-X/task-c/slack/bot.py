"""Slack bot exposing /payment-status, which queries Prometheus and renders
the payment API's p99 latency, 5xx error rate, and current RPS as a Block Kit
message colored by severity.
"""
from __future__ import annotations

import logging
import os
from typing import Optional

import requests
from slack_bolt import App, Ack, Respond


SLACK_BOT_TOKEN = os.environ["SLACK_BOT_TOKEN"]
SLACK_SIGNING_SECRET = os.environ["SLACK_SIGNING_SECRET"]
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090").rstrip("/")
PORT = int(os.environ.get("PORT", "3000"))
QUERY_TIMEOUT_SEC = float(os.environ.get("PROM_QUERY_TIMEOUT", "5"))

# Severity thresholds for error rate (fraction, not percent).
WARN_ERROR_RATE = 0.01   # 1%
CRIT_ERROR_RATE = 0.05   # 5%

# Block Kit attachment colors.
COLOR_OK = "#2eb886"      # green
COLOR_WARN = "#daa038"    # yellow
COLOR_CRIT = "#a30200"    # red

# PromQL queries against the metrics defined in app/metrics.py.
Q_P99_LATENCY = (
    'histogram_quantile(0.99, '
    'sum by (le) (rate(payment_request_duration_seconds_bucket[5m])))'
)
Q_ERROR_RATE = (
    'sum(rate(payment_requests_total{status=~"5.."}[5m])) '
    '/ '
    'sum(rate(payment_requests_total[5m]))'
)
Q_RPS = 'sum(rate(payment_requests_total[1m]))'


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("payment-status-bot")

app = App(token=SLACK_BOT_TOKEN, signing_secret=SLACK_SIGNING_SECRET)


def query_prometheus(promql: str) -> Optional[float]:
    """Execute an instant PromQL query and return the scalar value, or None."""
    try:
        resp = requests.get(
            f"{PROMETHEUS_URL}/api/v1/query",
            params={"query": promql},
            timeout=QUERY_TIMEOUT_SEC,
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("status") != "success":
            log.warning("prom non-success: %s", body)
            return None
        result = body["data"]["result"]
        if not result:
            return None
        value = float(result[0]["value"][1])
        if value != value:  # NaN guard
            return None
        return value
    except requests.RequestException as e:
        log.error("prometheus query failed: %s — %s", promql, e)
        return None
    except (KeyError, ValueError, IndexError) as e:
        log.error("malformed prometheus response: %s — %s", promql, e)
        return None


def classify(error_rate: Optional[float]) -> tuple[str, str, str]:
    """Return (color, level_label, emoji) for the given error rate."""
    if error_rate is None:
        return ("#9e9e9e", "UNKNOWN", ":grey_question:")
    if error_rate >= CRIT_ERROR_RATE:
        return (COLOR_CRIT, "CRITICAL", ":rotating_light:")
    if error_rate >= WARN_ERROR_RATE:
        return (COLOR_WARN, "WARNING", ":warning:")
    return (COLOR_OK, "HEALTHY", ":white_check_mark:")


def fmt_latency(seconds: Optional[float]) -> str:
    if seconds is None:
        return "n/a"
    return f"{seconds * 1000:.0f} ms"


def fmt_error_rate(rate: Optional[float]) -> str:
    if rate is None:
        return "n/a"
    return f"{rate * 100:.2f}%"


def fmt_rps(rps: Optional[float]) -> str:
    if rps is None:
        return "n/a"
    return f"{rps:.2f} req/s"


def build_response(
    p99_s: Optional[float],
    err_rate: Optional[float],
    rps: Optional[float],
) -> dict:
    color, level, emoji = classify(err_rate)
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Payment API Status — {level}"},
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Status*\n{emoji} {level}"},
                {"type": "mrkdwn", "text": f"*p99 latency (5m)*\n{fmt_latency(p99_s)}"},
                {"type": "mrkdwn", "text": f"*Error rate (5m, 5xx)*\n{fmt_error_rate(err_rate)}"},
                {"type": "mrkdwn", "text": f"*RPS (1m)*\n{fmt_rps(rps)}"},
            ],
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Source: `{PROMETHEUS_URL}` · thresholds: warn ≥1% · crit ≥5%",
                }
            ],
        },
    ]
    return {
        "response_type": "in_channel",
        "attachments": [{"color": color, "blocks": blocks}],
    }


@app.command("/payment-status")
def handle_payment_status(ack: Ack, respond: Respond, command: dict) -> None:
    ack()
    log.info("/payment-status invoked by %s", command.get("user_id"))
    p99 = query_prometheus(Q_P99_LATENCY)
    err = query_prometheus(Q_ERROR_RATE)
    rps = query_prometheus(Q_RPS)
    respond(build_response(p99, err, rps))


if __name__ == "__main__":
    log.info("starting payment-status bot on :%d (prom=%s)", PORT, PROMETHEUS_URL)
    app.start(port=PORT)
