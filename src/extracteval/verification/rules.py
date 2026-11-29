"""Pure verification rules (Phase 1).

Each rule recomputes one number the runner reports, from the raw
inputs, and compares it to what was recorded. Rules are pure
functions: no I/O, no provider calls, no state. A rule returning
passed=False names the discrepancy in details, so a failure is
diagnosable from the message alone.

One honest limit, documented: per-call cost verification needs
token counts, and the provider interface returns only (predicted,
cost, latency) — no token counts. So cost is verified at the totals
level (sum of row costs == reported total), not per call against the
price table. Threading token counts through the provider interface
is a Phase 3 engine change.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ..confidence import (
    AUTO_THRESHOLD,
    REVIEW_THRESHOLD,
    route,
    score_confidence,
)
from ..extract import PRICES, _estimate_cost
from ..models import CheckResult
from ..schema import Task
from ..score import aggregate, score_one
from ..validate import run_dataset_rules, validate_row


def _dec(value: float | str) -> Decimal:
    return Decimal(str(value))


def check_score_math(
    task: Task,
    predicted: dict[str, Any],
    expected: dict[str, Any],
    recorded_scores: dict[str, bool],
) -> CheckResult:
    recomputed = score_one(task, predicted, expected)
    if recomputed == recorded_scores:
        return CheckResult(check_id="score_math", passed=True)
    diffs = {
        k: (recorded_scores.get(k), v) for k, v in recomputed.items() if recorded_scores.get(k) != v
    }
    return CheckResult(
        check_id="score_math",
        passed=False,
        details=f"score mismatch on fields {diffs}",
    )


def check_aggregate_math(
    task: Task, rows: list[dict[str, Any]], recorded_metrics: dict[str, Any]
) -> CheckResult:
    recomputed = aggregate(task, rows)
    diffs = {
        k: (recorded_metrics.get(k), v)
        for k, v in recomputed.items()
        if recorded_metrics.get(k) != v
    }
    if not diffs:
        return CheckResult(check_id="aggregate_math", passed=True)
    return CheckResult(
        check_id="aggregate_math",
        passed=False,
        details=f"aggregate mismatch on {diffs}",
    )


def check_routing_math(
    task: Task,
    predicted: dict[str, Any],
    violations: list[str],
    recorded_confidence: float,
    recorded_decision: str,
    auto_threshold: float = AUTO_THRESHOLD,
    review_threshold: float = REVIEW_THRESHOLD,
) -> CheckResult:
    recomputed_conf = score_confidence(task, predicted, violations)
    recomputed_dec = route(recomputed_conf, violations, auto_threshold, review_threshold)
    if recomputed_conf == recorded_confidence and recomputed_dec == recorded_decision:
        return CheckResult(check_id="routing_math", passed=True)
    return CheckResult(
        check_id="routing_math",
        passed=False,
        details=(
            f"recorded confidence {recorded_confidence} / "
            f"{recorded_decision}, recomputed {recomputed_conf} / "
            f"{recomputed_dec}"
        ),
    )


def check_cost_total_math(rows: list[dict[str, Any]], recorded_total_cost: float) -> CheckResult:
    total = sum((_dec(r.get("cost", 0.0)) for r in rows), Decimal(0))
    total = total.quantize(Decimal("0.000001"))
    if total == _dec(recorded_total_cost):
        return CheckResult(check_id="cost_total_math", passed=True)
    return CheckResult(
        check_id="cost_total_math",
        passed=False,
        details=(f"recorded total ${recorded_total_cost}, sum of row costs ${total}"),
    )


def check_cost_call(
    model: str, input_tokens: int | None, output_tokens: int | None, recorded_cost: Decimal
) -> CheckResult:
    """Recompute one provider call's cost from its token counts and
    the live price table. Unknown model or missing tokens means the
    cost cannot be verified — that is a failure, not a pass: a $0.00
    cost on an unknown model is exactly the lie this catches."""
    if model not in PRICES:
        return CheckResult(
            check_id="cost_call",
            passed=False,
            details=f"unknown model '{model}': cost {recorded_cost} "
            "cannot be verified against any price",
        )
    if input_tokens is None or output_tokens is None:
        return CheckResult(
            check_id="cost_call",
            passed=False,
            details=f"model '{model}': no token counts reported, cost "
            f"{recorded_cost} cannot be verified",
        )
    true_cost = Decimal(str(_estimate_cost(model, input_tokens, output_tokens)))
    true_cost = true_cost.quantize(Decimal("0.000001"))
    recorded = recorded_cost.quantize(Decimal("0.000001"))
    if true_cost == recorded:
        return CheckResult(check_id="cost_call", passed=True)
    return CheckResult(
        check_id="cost_call",
        passed=False,
        details=(
            f"model '{model}': recorded ${recorded}, recomputed "
            f"${true_cost} from {input_tokens} in / "
            f"{output_tokens} out tokens"
        ),
    )


def check_budget(
    cost: Decimal, spent_today: Decimal, per_request_limit: Decimal, daily_limit: Decimal
) -> CheckResult:
    """Per-request and daily budget guard, in Decimal."""
    if cost > per_request_limit:
        return CheckResult(
            check_id="budget",
            passed=False,
            details=f"cost ${cost} exceeds per-request limit ${per_request_limit}",
        )
    if spent_today + cost > daily_limit:
        return CheckResult(
            check_id="budget",
            passed=False,
            details=f"daily projection ${spent_today + cost} exceeds limit ${daily_limit}",
        )
    return CheckResult(check_id="budget", passed=True)


def check_validation_math(task: Task, rows: list[dict[str, Any]]) -> CheckResult:
    """Recompute row rules AND dataset rules (unique) and compare each
    row's violation set. Dataset rules mutate in place, so run them
    on copies, not the recorded rows."""
    copies: list[dict[str, Any]] = [
        {"predicted": dict(r["predicted"]), "violations": list(r.get("violations", []))}
        for r in rows
    ]
    # Rebuild the violations from scratch: row rules first.
    for c in copies:
        c["violations"] = validate_row(task, c["predicted"])
    run_dataset_rules(task, copies)
    for recorded, recomputed in zip(rows, copies, strict=True):
        if set(recorded.get("violations", [])) != set(recomputed["violations"]):
            return CheckResult(
                check_id="validation_math",
                passed=False,
                details=(
                    f"case {recorded.get('id')}: recorded "
                    f"{recorded.get('violations')}, recomputed "
                    f"{recomputed['violations']}"
                ),
            )
    return CheckResult(check_id="validation_math", passed=True)
