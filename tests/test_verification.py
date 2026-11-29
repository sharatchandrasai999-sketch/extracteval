"""Phase 1: deterministic verification of eval-run numbers.

The cross-check test runs the real v0.1.0 runner on the bundled
invoices task and requires verification to pass every check. The
tamper tests prove each rule actually catches a lie.
"""

from copy import deepcopy

from extracteval.runner import run_eval
from extracteval.schema import load_task
from extracteval.verification import verify_run


def _real_run():
    task = load_task("tasks/invoices.yaml")
    result = run_eval(task, provider="mock")
    return task, result["rows"], result["metrics"]


def test_verify_real_run_passes():
    task, rows, metrics = _real_run()
    ver = verify_run(task, rows, metrics)
    assert ver.passed, [c.details for c in ver.failed_checks]
    assert len(ver.checks) == 2 * len(rows) + 3  # score+routing per row


def test_tampered_score_fails():
    task, rows, metrics = _real_run()
    rows = deepcopy(rows)
    rows[0]["scores"]["_all"] = not rows[0]["scores"]["_all"]
    ver = verify_run(task, rows, metrics)
    assert not ver.passed
    assert any(c.check_id == "score_math" and not c.passed for c in ver.checks)


def test_tampered_aggregate_fails():
    task, rows, metrics = _real_run()
    metrics = dict(metrics)
    metrics["exact_match"] = 0.0 if metrics["exact_match"] else 1.0
    ver = verify_run(task, rows, metrics)
    assert not ver.passed
    assert any(c.check_id == "aggregate_math" and not c.passed for c in ver.checks)


def test_tampered_routing_fails():
    task, rows, metrics = _real_run()
    rows = deepcopy(rows)
    rows[0]["decision"] = "reject" if rows[0]["decision"] == "auto_approve" else "auto_approve"
    ver = verify_run(task, rows, metrics)
    assert not ver.passed
    assert any(c.check_id == "routing_math" and not c.passed for c in ver.checks)


def test_tampered_cost_total_fails():
    task, rows, metrics = _real_run()
    metrics = dict(metrics)
    metrics["total_cost_usd"] = 999.99
    ver = verify_run(task, rows, metrics)
    assert not ver.passed
    assert any(c.check_id == "cost_total_math" and not c.passed for c in ver.checks)


def test_tampered_violations_fails():
    task, rows, metrics = _real_run()
    rows = deepcopy(rows)
    # Drop a real violation (or invent one) so validation math disagrees.
    if rows[0]["violations"]:
        rows[0]["violations"] = []
    else:
        rows[0]["violations"] = ["total: failed 'non_negative' (got -1)"]
    ver = verify_run(task, rows, metrics)
    assert not ver.passed
    assert any(c.check_id == "validation_math" and not c.passed for c in ver.checks)
