"""Structured telemetry (Phase 1): JSON logs and latency tracking.

Logs are JSON on stdout so a log aggregator can read them without
parsing prose. Latency is tracked per provider call and per run with
p50/p95, measured on this machine, never quoted from a model card.
"""

from __future__ import annotations

import statistics

import structlog


def configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(20),  # INFO
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


log = structlog.get_logger("extracteval")


class LatencyTracker:
    """p50/p95 over recorded latencies (seconds)."""

    def __init__(self) -> None:
        self.samples: list[float] = []

    def record(self, seconds: float) -> None:
        self.samples.append(seconds)

    def p50(self) -> float:
        return statistics.median(self.samples) if self.samples else 0.0

    def p95(self) -> float:
        if not self.samples:
            return 0.0
        if len(self.samples) == 1:
            return self.samples[0]
        return statistics.quantiles(self.samples, n=100, method="inclusive")[94]
