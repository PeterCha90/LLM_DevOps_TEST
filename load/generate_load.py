"""
Load generator for the broken payment API.

Sends ~30 RPS of POST /payments for 5 minutes by default. After it completes,
dump container logs for the Task A evaluation prompt:

    docker logs app      > evaluation/logs/incident_app.log      2>&1
    docker logs postgres > evaluation/logs/incident_postgres.log 2>&1

Usage:
    python load/generate_load.py
    python load/generate_load.py --rps 30 --duration 300 --url http://localhost:8000
"""
from __future__ import annotations

import argparse
import asyncio
import random
import time
from collections import defaultdict
from typing import Any

import httpx


USER_IDS = [1, 2, 3, 4, 5]


def random_payload() -> dict[str, Any]:
    return {
        "user_id": random.choice(USER_IDS),
        "amount": round(random.uniform(1000, 100_000), 2),
        "currency": random.choices(["KRW", "USD"], weights=[9, 1])[0],
        "card_last4": f"{random.randint(0, 9999):04d}",
    }


async def fire_request(client: httpx.AsyncClient, stats: dict[str, Any]) -> None:
    payload = random_payload()
    t0 = time.perf_counter()
    try:
        r = await client.post("/payments", json=payload, timeout=30.0)
        dt = time.perf_counter() - t0
        stats["latencies"].append(dt)
        if r.status_code >= 500:
            stats["5xx"] += 1
        elif r.status_code >= 400:
            stats["4xx"] += 1
        else:
            stats["2xx"] += 1
    except Exception as e:  # noqa: BLE001 — we want to count every failure mode
        stats["errors"] += 1
        stats["error_types"][type(e).__name__] += 1


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(len(s) * p))
    return s[idx]


async def run(rps: int, duration: int, base_url: str) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "2xx": 0,
        "4xx": 0,
        "5xx": 0,
        "errors": 0,
        "latencies": [],
        "error_types": defaultdict(int),
    }
    interval = 1.0 / rps
    started = time.perf_counter()
    end_at = started + duration
    next_send = started

    async with httpx.AsyncClient(base_url=base_url) as client:
        tasks: list[asyncio.Task] = []
        last_print = started

        while time.perf_counter() < end_at:
            now = time.perf_counter()

            # Fire every request whose scheduled send time has passed.
            # Catching up here is what keeps the long-run average at target RPS
            # even if the event loop briefly lags.
            while next_send <= now:
                tasks.append(asyncio.create_task(fire_request(client, stats)))
                next_send += interval

            if now - last_print >= 10:
                total = stats["2xx"] + stats["4xx"] + stats["5xx"] + stats["errors"]
                elapsed = int(now - started)
                print(
                    f"[t={elapsed:>3}s] total={total} "
                    f"2xx={stats['2xx']} 4xx={stats['4xx']} 5xx={stats['5xx']} "
                    f"errors={stats['errors']}"
                )
                last_print = now

            sleep_for = next_send - time.perf_counter()
            if sleep_for > 0:
                await asyncio.sleep(sleep_for)

        await asyncio.gather(*tasks, return_exceptions=True)

    return stats


def report(stats: dict[str, Any]) -> None:
    total = stats["2xx"] + stats["4xx"] + stats["5xx"] + stats["errors"]
    print("\n=== Load test complete ===")
    print(f"Total requests:  {total}")
    print(f"  2xx:           {stats['2xx']}")
    print(f"  4xx:           {stats['4xx']}")
    print(f"  5xx:           {stats['5xx']}")
    print(f"  client errors: {stats['errors']} {dict(stats['error_types'])}")
    if stats["latencies"]:
        print(
            f"Latency p50/p95/p99: "
            f"{percentile(stats['latencies'], 0.50):.3f}s / "
            f"{percentile(stats['latencies'], 0.95):.3f}s / "
            f"{percentile(stats['latencies'], 0.99):.3f}s"
        )
    if total:
        err_rate = (stats["5xx"] + stats["errors"]) / total
        print(f"5xx+error rate:  {err_rate:.1%}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rps", type=int, default=30)
    parser.add_argument("--duration", type=int, default=5 * 60, help="seconds")
    parser.add_argument("--url", type=str, default="http://localhost:8000")
    args = parser.parse_args()

    print(f"Load test: {args.rps} RPS for {args.duration}s -> {args.url}")
    stats = asyncio.run(run(args.rps, args.duration, args.url))
    report(stats)


if __name__ == "__main__":
    main()
