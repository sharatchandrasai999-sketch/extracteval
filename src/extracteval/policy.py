"""The ground-truth verdict policy (Phase 2).

What *should* happen to an extraction, decided from facts about the
extraction itself — not from what the router said. The router
(`confidence.route`) is the mechanism; this policy is the standard
the mechanism is measured against. The Phase 4 benchmark compares
both paths' decisions to these verdicts.

Rules, in order:
  - confidence below the review threshold -> reject (near-empty).
  - any field wrong, any value ungrounded, any rule violated,
    an ambiguous field, an unverifiable or mismatched cost,
    or a budget breach -> review.
  - otherwise -> auto_approve.
"""

from __future__ import annotations

from decimal import Decimal

# The benchmark's fixed guard limits (same values as the TokenLens
# rebuild's benchmark, so the two projects' cost stories compare).
PER_REQUEST_LIMIT_USD = Decimal("0.05")
DAILY_LIMIT_USD = Decimal("1.00")


def expected_verdict(
    *,
    all_correct: bool,
    grounded: dict[str, bool] | None = None,
    violations: list[str] | None = None,
    ambiguous_fields: list[str] | None = None,
    cost_verifiable: bool = True,
    cost_matches: bool = True,
    over_budget: bool = False,
    confidence: float = 1.0,
    review_threshold: float = 0.20,
) -> str:
    if confidence < review_threshold:
        return "reject"
    if not all_correct:
        return "review"
    if grounded is not None and not all(grounded.values()):
        return "review"
    if violations:
        return "review"
    if ambiguous_fields:
        return "review"
    if not cost_verifiable or not cost_matches:
        return "review"
    if over_budget:
        return "review"
    return "auto_approve"
