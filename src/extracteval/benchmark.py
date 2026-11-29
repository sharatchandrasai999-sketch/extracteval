"""Benchmark (Phase 4): baseline vs optimised on the 55 Phase 2 cases.

Baseline = the v0.1.0 router: for extraction cases, the recorded
decision in the case file; for cost records, auto_approve — v0.1.0
has no cost verification at all, so it trusts every recorded cost.
Optimised = the Phase 3 typed pipeline.

Cost is reported two ways. First, exactly: the recorded spend on
cost cases, split by what each path auto-approves. Second, as an
LLM-mode projection for the extraction cases — an *estimate*
(prompt length / 4 chars per token in, 150 tokens out, haiku
prices) — because the mock spends $0 by construction. Both paths
pay the same extraction cost; the gates run after extraction, so
they save errors, not calls. The estimate is labelled as one.
"""

from __future__ import annotations

import statistics
import time
from decimal import Decimal
from typing import Any

from .confidence import route, score_confidence
from .extract import _build_prompt, _estimate_cost, mock_provider
from .pipeline import Pipeline
from .schema import Task
from .score import score_one
from .validate import run_dataset_rules, validate_row

HAIKU_IN = 0.0008
HAIKU_OUT = 0.004
ESTIMATED_OUTPUT_TOKENS = 150


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = pct / 100 * (len(ordered) - 1)
    low, high = int(rank), min(int(rank) + 1, len(ordered) - 1)
    frac = rank - low
    return ordered[low] * (1 - frac) + ordered[high] * frac


def _latency_stats(times: list[float]) -> dict[str, float]:
    return {
        "n": len(times),
        "mean_ms": round(statistics.mean(times) * 1000, 3) if times else 0.0,
        "p50_ms": round(_percentile(times, 50) * 1000, 3),
        "p95_ms": round(_percentile(times, 95) * 1000, 3),
        "total_ms": round(sum(times) * 1000, 3),
    }


def _baseline_extraction_latency(
    task: Task, cases: list[dict[str, Any]]
) -> tuple[list[float], float]:
    """Time the v0.1.0 path per case: provider, score, row rules,
    confidence, route. Dataset rules are timed separately."""
    times = []
    rows = []
    for case in cases:
        t0 = time.perf_counter()
        predicted, _cost, _lat = mock_provider(case["text"], task, case["expected"])
        score_one(task, predicted, case["expected"])
        violations = validate_row(task, predicted)
        conf = score_confidence(task, predicted, violations)
        route(conf, violations)
        times.append(time.perf_counter() - t0)
        rows.append({"id": case["case_id"], "predicted": predicted, "violations": violations})
    t0 = time.perf_counter()
    run_dataset_rules(task, rows)
    dataset_ms = (time.perf_counter() - t0) * 1000
    return times, dataset_ms


def run_benchmark(task: Task, cases: list[dict[str, Any]]) -> dict[str, Any]:
    extraction = [c for c in cases if c["kind"] == "extraction"]
    cost_cases = [c for c in cases if c["kind"] == "cost_record"]
    pipe = Pipeline()

    # Optimised verdicts come from the batch path (dataset rules apply).
    t0 = time.perf_counter()
    optimised_result = pipe.evaluate_cases(task, extraction)
    optimised_batch_ms = (time.perf_counter() - t0) * 1000
    optimised_decisions = {r.case_id: r.decision for r in optimised_result.rows}
    optimised_cost_verdicts = {c["case_id"]: pipe.evaluate_cost_case(c) for c in cost_cases}

    # Per-case latency for both paths.
    baseline_times, baseline_dataset_ms = _baseline_extraction_latency(task, extraction)
    optimised_times = []
    for case in extraction:
        t0 = time.perf_counter()
        pipe.evaluate_case(task, case)
        optimised_times.append(time.perf_counter() - t0)
    t0 = time.perf_counter()
    rows = [
        {
            "id": c["case_id"],
            "predicted": c["recorded"]["predicted"],
            "violations": list(c["recorded"]["violations"]),
        }
        for c in extraction
    ]
    run_dataset_rules(task, rows)
    optimised_dataset_ms = (time.perf_counter() - t0) * 1000

    # Verdicts and accuracy.
    per_case = []
    for case in cases:
        cid = case["case_id"]
        expected = case["ground_truth"]["expected_verdict"]
        if case["kind"] == "extraction":
            baseline_dec = case["recorded"]["decision"]
            optimised_dec = optimised_decisions[cid]
        else:
            baseline_dec = "auto_approve"
            optimised_dec = optimised_cost_verdicts[cid]["verdict"]
        per_case.append(
            {
                "case_id": cid,
                "kind": case["kind"],
                "archetype": case["archetype"],
                "expected": expected,
                "baseline": baseline_dec,
                "optimised": optimised_dec,
                "baseline_correct": baseline_dec == expected,
                "optimised_correct": optimised_dec == expected,
            }
        )

    def _summarise(key: str) -> dict[str, Any]:
        correct = sum(1 for r in per_case if r[key + "_correct"])
        auto = sum(1 for r in per_case if r[key] == "auto_approve")
        escaped = sum(
            1 for r in per_case if r[key] == "auto_approve" and r["expected"] != "auto_approve"
        )
        precision = (
            sum(1 for r in per_case if r[key] == "auto_approve" and r["expected"] == "auto_approve")
            / auto
            if auto
            else None
        )
        return {
            "accuracy": round(correct / len(per_case), 4),
            "correct": correct,
            "n_cases": len(per_case),
            "auto_approve": auto,
            "review": sum(1 for r in per_case if r[key] == "review"),
            "reject": sum(1 for r in per_case if r[key] == "reject"),
            "errors_escaped": escaped,
            "auto_approve_precision": precision,
        }

    # Cost: exact recorded spend on the cost cases.
    def _recorded_total(case: dict[str, Any]) -> Decimal:
        return sum(
            (Decimal(str(c["recorded_cost_usd"])) for c in case["recorded"]["calls"]), Decimal(0)
        )

    baseline_spend = sum((_recorded_total(c) for c in cost_cases), Decimal(0))
    optimised_spend = sum(
        (
            _recorded_total(c)
            for c in cost_cases
            if optimised_cost_verdicts[c["case_id"]]["verdict"] == "auto_approve"
        ),
        Decimal(0),
    )
    savings = (
        float((baseline_spend - optimised_spend) / baseline_spend) if baseline_spend > 0 else 0.0
    )

    # LLM-mode projection for the extraction cases (estimate).
    est_in = sum(len(_build_prompt(c["text"], task)) // 4 for c in extraction)
    est_out = len(extraction) * ESTIMATED_OUTPUT_TOKENS
    est_cost = _estimate_cost("claude-haiku-4-5-20251001", est_in, est_out)

    return {
        "n_cases": len(cases),
        "n_extraction": len(extraction),
        "n_cost_records": len(cost_cases),
        "baseline": _summarise("baseline"),
        "optimised": _summarise("optimised"),
        "latency": {
            "baseline": _latency_stats(baseline_times),
            "baseline_dataset_rules_ms": round(baseline_dataset_ms, 3),
            "optimised": _latency_stats(optimised_times),
            "optimised_dataset_rules_ms": round(optimised_dataset_ms, 3),
            "optimised_batch_ms": round(optimised_batch_ms, 3),
        },
        "cost": {
            "baseline_approved_spend_usd": float(baseline_spend),
            "optimised_approved_spend_usd": float(optimised_spend),
            "spend_routed_to_review_usd": float(baseline_spend - optimised_spend),
            "savings_pct": round(savings * 100, 1),
            "llm_mode_projection": {
                "note": (
                    "estimate: prompt chars / 4 tokens in, "
                    f"{ESTIMATED_OUTPUT_TOKENS} tokens out per case, "
                    "haiku prices; identical for both paths"
                ),
                "estimated_input_tokens": est_in,
                "estimated_output_tokens": est_out,
                "estimated_cost_usd": round(est_cost, 6),
            },
        },
        "per_case": per_case,
    }
