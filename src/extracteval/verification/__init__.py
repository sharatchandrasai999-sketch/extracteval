"""Deterministic verification of eval-run numbers (Phase 1).

The eval harness reports numbers (scores, aggregates, routing,
costs). Verification recomputes those numbers from the raw inputs
with the same pure functions and compares. It catches a runner
bug, a hand-edited results file, or a provider that misreports —
before the leaderboard is trusted.
"""

from .engine import verify_run
from .rules import (
    check_aggregate_math,
    check_budget,
    check_cost_call,
    check_cost_total_math,
    check_routing_math,
    check_score_math,
    check_validation_math,
)

__all__ = [
    "check_aggregate_math",
    "check_budget",
    "check_cost_call",
    "check_cost_total_math",
    "check_routing_math",
    "check_score_math",
    "check_validation_math",
    "verify_run",
]
