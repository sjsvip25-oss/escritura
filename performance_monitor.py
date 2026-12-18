"""Bounded, privacy-conscious in-process request performance monitor."""
from __future__ import annotations

import logging, json
from collections import deque
from threading import Lock
from time import monotonic
from statistics import mean

_STARTED = monotonic()
_LOCK = Lock()
_SAMPLES = deque(maxlen=1000)


def record_request(method: str, route: str, status: int, elapsed_ms: float) -> None:
    """Keep only route templates and timings; never query strings or payloads."""
    sample = {
        "method": str(method or "GET")[:12],
        "route": str(route or "unmatched")[:180],
        "status": int(status),
        "elapsed_ms": round(max(0.0, float(elapsed_ms)), 2),
    }
    with _LOCK:
        _SAMPLES.append(sample)
    if sample["status"] >= 500 or sample["elapsed_ms"] >= 1000:
        logging.getLogger("escritura.telemetry").warning(json.dumps({"event":"request_anomaly", **sample}, ensure_ascii=False))


def snapshot() -> dict:
    with _LOCK:
        rows = list(_SAMPLES)
    values = sorted(r["elapsed_ms"] for r in rows)
    def percentile(p: float) -> float | None:
        if not values:
            return None
        index = min(len(values) - 1, max(0, int((len(values) - 1) * p)))
        return round(values[index], 2)
    return {
        "uptime_seconds": int(max(0, monotonic() - _STARTED)),
        "sample_count": len(rows),
        "average_ms": round(mean(values), 2) if values else None,
        "p50_ms": percentile(.50),
        "p95_ms": percentile(.95),
        "max_ms": round(values[-1], 2) if values else None,
        "slow_requests": sum(1 for r in rows if r["elapsed_ms"] >= 1000),
        "server_errors": sum(1 for r in rows if r["status"] >= 500),
        "recent_slow_routes": [
            {"method": r["method"], "route": r["route"], "status": r["status"], "elapsed_ms": r["elapsed_ms"]}
            for r in rows if r["elapsed_ms"] >= 1000
        ][-10:],
    }
