"""Phase 3: the typed pipeline.

The headline test runs the pipeline over all 55 Phase 2 cases and
requires every verdict to match the ground truth — the optimised
path must catch all 10 baseline escapes without losing any of the
16 correct auto-approvals.
"""

import glob
import json

import pytest

from extracteval.errors import VerificationFailedError
from extracteval.pipeline import Pipeline
from extracteval.runner import run_eval
from extracteval.schema import load_task
from extracteval.state_machine import RunState

CASES_DIR = "evals/cases"


def _cases():
    return [json.load(open(p)) for p in sorted(glob.glob(f"{CASES_DIR}/EE-*.json"))]


def test_run_matches_legacy_numbers():
    task = load_task("tasks/invoices.yaml")
    legacy = run_eval(task, "mock")
    typed = Pipeline().run(task, "mock")
    assert typed.metrics.exact_match == legacy["metrics"]["exact_match"]
    assert typed.metrics.total_cost_usd == 0
    assert typed.metrics.n_cases == legacy["metrics"]["n_cases"]
    assert typed.status == "needs_human_review"
    assert typed.rows[0].case_id == legacy["rows"][0]["id"]


def test_run_audit_trail_is_complete():
    task = load_task("tasks/invoices.yaml")
    typed = Pipeline().run(task, "mock")
    trail = [s.lower() for s in typed.audit_trail]
    assert "received" in trail[0]
    assert "closed" in trail[-1]
    assert any("needs_human_review" in s for s in trail)
    assert any("recorded" in s for s in trail)


def test_pipeline_matches_ground_truth_on_all_55_cases():
    task = load_task("tasks/invoices.yaml")
    cases = _cases()
    extraction = [c for c in cases if c["kind"] == "extraction"]
    cost_cases = [c for c in cases if c["kind"] == "cost_record"]
    pipe = Pipeline()
    result = pipe.evaluate_cases(task, extraction)
    mismatches = []
    for row in result.rows:
        case = next(c for c in extraction if c["case_id"] == row.case_id)
        if row.decision != case["ground_truth"]["expected_verdict"]:
            mismatches.append(
                f"{row.case_id}: pipeline {row.decision}, "
                f"expected {case['ground_truth']['expected_verdict']}"
            )
    for case in cost_cases:
        verdict = pipe.evaluate_cost_case(case)
        if not verdict["matches_ground_truth"]:
            mismatches.append(
                f"{case['case_id']}: pipeline {verdict['verdict']}, "
                f"expected {case['ground_truth']['expected_verdict']}"
            )
    assert mismatches == [], mismatches


def test_pipeline_catches_all_baseline_escapes():
    task = load_task("tasks/invoices.yaml")
    cases = [c for c in _cases() if c["kind"] == "extraction"]
    result = Pipeline().evaluate_cases(task, cases)
    decisions = {r.case_id: r.decision for r in result.rows}
    for cid in (
        "EE-020",
        "EE-022",
        "EE-033",
        "EE-037",
        "EE-038",
        "EE-039",
        "EE-040",
        "EE-041",
        "EE-042",
        "EE-046",
    ):
        assert decisions[cid] == "review", cid
    assert result.metrics.errors_escaped == 0


def test_verification_failure_blocks_the_run():
    task = load_task("tasks/invoices.yaml")
    pipe = Pipeline()
    from decimal import Decimal

    rows = []
    for case in _cases()[:1]:
        rows.append(
            pipe._process_case(
                task,
                case["case_id"],
                case["text"],
                case["expected"],
                case["recorded"]["predicted"],
                Decimal(0),
                0.0,
                None,
                None,
                "mock-baseline",
                "test",
            )
        )
    rows[0]["scores"]["invoice_number"] = False  # tamper: lie about a score
    from extracteval.state_machine import EvalRunStateMachine

    sm = EvalRunStateMachine("test")
    sm.transition(RunState.LOADING)
    sm.transition(RunState.EXTRACTING)
    sm.transition(RunState.SCORING)
    sm.transition(RunState.VALIDATING)
    sm.transition(RunState.ROUTING)
    with pytest.raises(VerificationFailedError):
        pipe._finish_run(task, "mock", "mock-baseline", rows, sm, "test")
    assert sm.state == RunState.BLOCKED
