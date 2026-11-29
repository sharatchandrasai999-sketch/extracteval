"""Phase 4: the benchmark numbers are what the docs claim."""

import glob
import json
import os

from extracteval.benchmark import run_benchmark
from extracteval.schema import load_task
from scripts.generate_messy_data import load_case


def _run():
    task = load_task("tasks/invoices.yaml")
    cases = [load_case(p) for p in sorted(glob.glob("evals/cases/EE-*.json"))]
    return run_benchmark(task, cases)


def test_benchmark_headline_numbers():
    result = _run()
    assert result["n_cases"] == 55
    assert result["baseline"]["accuracy"] == 0.5091
    assert result["baseline"]["errors_escaped"] == 27
    assert abs(result["baseline"]["auto_approve_precision"] - 16 / 43) < 1e-9
    assert result["optimised"]["accuracy"] == 1.0
    assert result["optimised"]["errors_escaped"] == 0
    assert result["optimised"]["auto_approve_precision"] == 1.0


def test_benchmark_cost_numbers():
    result = _run()
    cost = result["cost"]
    assert cost["baseline_approved_spend_usd"] == 2.48114
    assert cost["optimised_approved_spend_usd"] == 0.00376
    assert cost["savings_pct"] == 99.8
    # The projection is an estimate; assert the method, not the value.
    assert "estimate" in cost["llm_mode_projection"]["note"]


def test_benchmark_json_matches_a_fresh_run():
    result = _run()
    with open(os.path.join("docs", "BENCHMARK.json")) as fh:
        stored = json.load(fh)
    assert stored["baseline"] == result["baseline"]
    assert stored["optimised"] == result["optimised"]
    assert stored["cost"] == result["cost"]
    assert stored["per_case"] == result["per_case"]
