"""
Slack Payment Status Bot
========================
/payment-status slash command that queries Prometheus for payment API metrics
and returns a formatted Slack Block Kit response.

Environment Variables:
    SLACK_BOT_TOKEN       - Slack Bot User OAuth Token
    SLACK_SIGNING_SECRET  - Slack Signing Secret
    PROMETHEUS_URL        - Prometheus server URL (default: http://prometheus:9090)
"""

import os
import sys
import logging
from datetime import datetime, timedelta, timezone

import requests
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
SLACK_BOT_TOKEN: str = os.environ["SLACK_BOT_TOKEN"]
SLACK_SIGNING_SECRET: str = os.environ["SLACK_SIGNING_SECRET"]
PROMETHEUS_URL: str = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")

WINDOW = "5m"

# Thresholds
ERROR_RATE_WARNING = 0.01   # 1%
ERROR_RATE_CRITICAL = 0.05  # 5%

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("payment-status-bot")

# ---------------------------------------------------------------------------
# Prometheus helpers
# ---------------------------------------------------------------------------

def _query_prometheus(expr: str) -> dict:
    """Execute an instant vector query against Prometheus."""
    url = f"{PROMETHEUS_URL}/api/v1/query"
    resp = requests.get(url, params={"query": expr}, timeout=10)
    resp.raise_for_status()
    return resp.json()


def _parse_result(data: dict) -> list:
    """Extract values from Prometheus query result."""
    if data.get("status") != "success":
        raise RuntimeError(f"Prometheus query failed: {data}")
    result = data.get("data", {}).get("result", [])
    return result


def get_p99_latency() -> float | None:
    """
    Return p99 latency (seconds) of payment API over the last 5 minutes.

    Expected metric: http_request_duration_seconds
    Labels: method="POST", handler="/payment" (adjust to your setup)
    """
    expr = (
        'histogram_quantile(0.99, rate('
        'http_request_duration_seconds_bucket{'
        'method="POST",handler="/payment"'
        '}[5m]))'
    )
    result = _parse_result(_query_prometheus(expr))
    if not result:
        return None
    value = float(result[0]["value"][1])
    return value


def get_error_rate() -> float | None:
    """
    Return 5xx error rate over the last 5 minutes.

    Expected metric: http_requests_total
    Labels: method="POST", handler="/payment"
    """
    expr_5xx = (
        'sum(rate('
        'http_requests_total{'
        'method="POST",handler="/payment",code=~"5.."'
        '}[5m]))'
    )
    expr_total = (
        'sum(rate('
        'http_requests_total{'
        'method="POST",handler="/payment"'
        '}[5m]))'
    )

    r5 = _parse_result(_query_prometheus(expr_5xx))
    rt = _parse_result(_query_prometheus(expr_total))

    if not r5 or not rt:
        return None

    errors = float(r5[0]["value"][1])
    total = float(rt[0]["value"][1])

    if total == 0:
        return None

    return errors / total


def get_rps() -> float | None:
    """Return current requests per second for payment API."""
    expr = (
        'sum(rate('
        'http_requests_total{'
        'method="POST",handler="/payment"'
        '}[5m]))'
    )
    result = _parse_result(_query_prometheus(expr))
    if not result:
        return None
    return float(result[0]["value"][1])


# ---------------------------------------------------------------------------
# Slack Block Kit builders
# ---------------------------------------------------------------------------

def _status_color(error_rate: float | None) -> str:
    """Return hex color based on error rate severity."""
    if error_rate is None:
        return "#777777"  # unknown → grey
    if error_rate >= ERROR_RATE_CRITICAL:
        return "#FF0000"  # critical → red
    if error_rate >= ERROR_RATE_WARNING:
        return "#FFD700"  # warning → yellow
    return "#2ECC71"      # healthy → green


def _status_emoji(error_rate: float | None) -> str:
    if error_rate is None:
        return "❓"
    if error_rate >= ERROR_RATE_CRITICAL:
        return "🔴"
    if error_rate >= ERROR_RATE_WARNING:
        return "🟡"
    return "🟢"


def _format_latency(seconds: float | None) -> str:
    if seconds is None:
        return "N/A"
    if seconds < 1:
        return f"{seconds * 1000:.0f}ms"
    return f"{seconds:.2f}s"


def build_response(p99: float | None, error_rate: float | None, rps: float | None) -> dict:
    """Build the Slack Block Kit message."""
    color = _status_color(error_rate)
    emoji = _status_emoji(error_rate)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    # Header
    header_text = f"{emoji} Payment API Status"

    # Fields
    fields = [
        {
            "type": "mrkdwn",
            "text": f"*P99 Latency*\n{_format_latency(p99)}",
        },
        {
            "type": "mrkdwn",
            "text": f"*Error Rate*\n{error_rate * 100:.2f}%" if error_rate is not None else "*Error Rate*\nN/A",
        },
        {
            "type": "mrkdwn",
            "text": f"*RPS*\n{rps:.1f}" if rps is not None else "*RPS*\nN/A",
        },
    ]

    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": header_text, "emoji": True},
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"Metrics window: **last {WINDOW}** | Collected at {now}",
            },
        },
        {
            "type": "section",
            "fields": fields,
        },
    ]

    # Add warning/critical footer
    if error_rate is not None and error_rate >= ERROR_RATE_WARNING:
        severity = "CRITICAL" if error_rate >= ERROR_RATE_CRITICAL else "WARNING"
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f":rotating_light: *{severity}*: Error rate exceeds {ERROR_RATE_WARNING * 100:.0f}% threshold",
                    }
                ],
            }
        )

    # Prometheus link
    blocks.append(
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {
                        "type": "plain_text",
                        "text": "📊 View in Prometheus",
                        "emoji": True,
                    },
                    "url": f"{PROMETHEUS_URL}/graph?g0.expr=sum(rate(http_requests_total{{method%3D%22POST%22%2Chandler%3D%22/payment%22}}[5m]))&g0.tab=0",
                    "action_id": "view_prometheus",
                }
            ],
        }
    )

    return {
        "type": "message",
        "blocks": blocks,
        "color": color,
    }


# ---------------------------------------------------------------------------
# Slack Bolt app
# ---------------------------------------------------------------------------

app = App(
    token=SLACK_BOT_TOKEN,
    signing_secret=SLACK_SIGNING_SECRET,
)


@app.command("/payment-status")
def handle_payment_status(ack, say, command, client):
    """Handle /payment-status slash command."""
    ack()

    try:
        p99 = get_p99_latency()
        error_rate = get_error_rate()
        rps = get_rps()

        response = build_response(p99, error_rate, rps)
        say(blocks=response["blocks"], text="Payment API Status")

    except requests.exceptions.ConnectionError:
        say(
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f":no_entry: Cannot connect to Prometheus at `{PROMETHEUS_URL}`. Is it running?",
                    },
                }
            ],
            text="Prometheus connection error",
        )
        logger.error("Failed to connect to Prometheus", exc_info=True)

    except Exception:
        say(
            blocks=[
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": ":warning: Failed to fetch payment metrics. Check bot logs for details.",
                    },
                }
            ],
            text="Error fetching metrics",
        )
        logger.error("Unhandled error in /payment-status", exc_info=True)


# ---------------------------------------------------------------------------
# Health check endpoint (optional, for container orchestration)
# ---------------------------------------------------------------------------

from http.server import HTTPServer, BaseHTTPRequestHandler


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status": "ok"}')

    def log_message(self, format, *args):
        logger.info("health: %s", args[0])


def start_health_server(port: int = 8080):
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    logger.info("Health check server started on :%d", port)
    server.serve_forever()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    logger.info("Starting Payment Status Bot ...")
    logger.info("Prometheus URL: %s", PROMETHEUS_URL)

    # Quick connectivity check
    try:
        _query_prometheus("up")
        logger.info("✅ Prometheus is reachable")
    except Exception as e:
        logger.warning("⚠️  Cannot reach Prometheus at startup: %s", e)

    # Start health check in a background thread
    import threading
    threading.Thread(target=start_health_server, daemon=True).start()

    # Run Bolt in Socket Mode (recommended for containers)
    handler = SocketModeHandler(app, SLACK_BOT_TOKEN)
    handler.start()


if __name__ == "__main__":
    main()
