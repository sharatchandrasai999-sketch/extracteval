"""Verification engine (Phase 1): run every rule over one eval run."""

from __future__ import annotations

from typing import Any

from ..confidence import AUTO_THRESHOLD, REVIEW_THRESHOLD
from ..models import VerificationResult
from ..schema import Task
from .rules import (
    check_aggregate_math,
    check_cost_total_math,
    check_routing_math,
    check_score_math,
    check_validation_math,
)


def verify_run(
    task: Task,
    rows: list[dict[str, Any]],
    metrics: dict[str, Any],
    auto_threshold: float = AUTO_THRESHOLD,
    review_threshold: float = REVIEW_THRESHOLD,
) -> VerificationResult:
    checks = []
    for r in rows:
        checks.append(check_score_math(task, r["predicted"], r["expected"], r["scores"]))
        checks.append(
            check_routing_math(
                task,
                r["predicted"],
                r.get("violations", []),
                r["confidence"],
                r["decision"],
                auto_threshold,
                review_threshold,
            )
        )
    checks.append(check_aggregate_math(task, rows, metrics))
    checks.append(check_cost_total_math(rows, metrics.get("total_cost_usd", 0.0)))
    checks.append(check_validation_math(task, rows))
    passed = all(c.passed for c in checks)
    return VerificationResult(passed=passed, checks=checks)
