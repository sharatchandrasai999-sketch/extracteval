"""Phase 2: the messy-data generator.

The cross-check test re-derives every label in every case file with
the real code and requires 0 mismatches. The generator is not trusted
because it wrote the labels; it is trusted because an independent
recomputation agrees with them.
"""

import glob
import hashlib
import json
import os
from decimal import Decimal

from extracteval.confidence import route, routing_summary, score_confidence
from extracteval.extract import PRICES, _estimate_cost, mock_provider
from extracteval.grounding import is_grounded
from extracteval.policy import expected_verdict
from extracteval.schema import load_task
from extracteval.score import aggregate, score_one
from extracteval.validate import run_dataset_rules, validate_row
from extracteval.verification import verify_run
from scripts.generate_messy_data import (
    ARCHETYPES,
    generate,
    load_case,
    write_cases,
)

CASES_DIR = os.path.join("evals", "cases")


def _all_cases():
    return [load_case(p) for p in sorted(glob.glob(f"{CASES_DIR}/EE-*.json"))]


def _file_hashes(directory):
    out = {}
    for path in sorted(glob.glob(f"{directory}/*.json")):
        with open(path, "rb") as fh:
            out[os.path.basename(path)] = hashlib.sha256(fh.read()).hexdigest()
    return out


def test_generate_is_deterministic(tmp_path):
    cases_a = generate()
    write_cases(cases_a, str(tmp_path / "a"))
    cases_b = generate()
    write_cases(cases_b, str(tmp_path / "b"))
    assert _file_hashes(str(tmp_path / "a")) == _file_hashes(str(tmp_path / "b"))


def test_case_count_and_archetypes():
    cases = _all_cases()
    assert len(cases) == 55
    counts = {}
    for c in cases:
        counts[c["archetype"]] = counts.get(c["archetype"], 0) + 1
    assert counts == dict(ARCHETYPES)
    with open(f"{CASES_DIR}/_manifest.json") as fh:
        manifest = json.load(fh)
    assert manifest["count"] == 55 and manifest["seed"] == 42
    assert "timestamp" not in manifest


def test_cross_check_every_label():
    """Recompute every recorded field and every ground-truth label."""
    task = load_task("tasks/invoices.yaml")
    cases = _all_cases()
    rows = [
        {
            "id": c["case_id"],
            "predicted": c["recorded"]["predicted"],
            "violations": list(c["recorded"]["violations"]),
        }
        for c in cases
        if c["kind"] == "extraction"
    ]
    # Dataset rules need the whole set, exactly as the generator ran them.
    for r in rows:
        r["violations"] = validate_row(task, r["predicted"])
    run_dataset_rules(task, rows)
    violations_by_id = {r["id"]: r["violations"] for r in rows}

    mismatches = []
    for c in cases:
        cid = c["case_id"]
        gt = c["ground_truth"]
        if c["kind"] == "extraction":
            text, expected = c["text"], c["expected"]
            if c["recorded_source"] == "mock":
                predicted, cost, _ = mock_provider(text, task, expected)
                if predicted != c["recorded"]["predicted"]:
                    mismatches.append(f"{cid}: provider output differs")
                if cost != 0.0:
                    mismatches.append(f"{cid}: mock cost is not 0.0")
            predicted = c["recorded"]["predicted"]
            scores = score_one(task, predicted, expected)
            if scores != c["recorded"]["scores"]:
                mismatches.append(f"{cid}: scores differ")
            if scores["_all"] != gt["all_correct"]:
                mismatches.append(f"{cid}: all_correct differs")
            if violations_by_id[cid] != c["recorded"]["violations"]:
                mismatches.append(f"{cid}: violations differ")
            conf = score_confidence(task, predicted, c["recorded"]["violations"])
            if conf != c["recorded"]["confidence"]:
                mismatches.append(f"{cid}: confidence differs")
            if route(conf, c["recorded"]["violations"]) != c["recorded"]["decision"]:
                mismatches.append(f"{cid}: decision differs")
            grounded = {
                f.name: is_grounded(f.type, predicted.get(f.name), text) for f in task.fields
            }
            if grounded != gt["grounded"]:
                mismatches.append(f"{cid}: grounded differs")
            if validate_row(task, expected) != gt["gold_violations"]:
                mismatches.append(f"{cid}: gold_violations differ")
            verdict = expected_verdict(
                all_correct=gt["all_correct"],
                grounded=gt["grounded"],
                violations=c["recorded"]["violations"],
                ambiguous_fields=gt["ambiguous_fields"],
                cost_verifiable=gt["cost_verifiable"],
                cost_matches=gt["cost_matches"],
                over_budget=gt["over_budget"],
                confidence=conf,
            )
            if verdict != gt["expected_verdict"]:
                mismatches.append(f"{cid}: expected_verdict differs")
        else:
            model = c["model"]
            verifiable = model in PRICES
            true_total = Decimal(0)
            recorded_total = Decimal(0)
            matches = True
            for call in c["recorded"]["calls"]:
                recorded_total += Decimal(str(call["recorded_cost_usd"]))
                if verifiable:
                    true = Decimal(
                        str(_estimate_cost(model, call["input_tokens"], call["output_tokens"]))
                    )
                    true_total += true
                    if true.quantize(Decimal("0.000001")) != Decimal(
                        str(call["recorded_cost_usd"])
                    ).quantize(Decimal("0.000001")):
                        matches = False
            if verifiable != gt["cost_verifiable"]:
                mismatches.append(f"{cid}: cost_verifiable differs")
            if matches != gt["cost_matches"]:
                mismatches.append(f"{cid}: cost_matches differs")
            if round(float(recorded_total), 6) != c["recorded"]["recorded_total_cost_usd"]:
                mismatches.append(f"{cid}: recorded total differs")
            true_value = round(float(true_total), 6) if verifiable else None
            if true_value != gt["true_cost_usd"]:
                mismatches.append(f"{cid}: true_cost_usd differs")
            verdict = expected_verdict(
                all_correct=True,
                cost_verifiable=verifiable,
                cost_matches=matches,
                over_budget=gt["over_budget"],
            )
            if verdict != gt["expected_verdict"]:
                mismatches.append(f"{cid}: expected_verdict differs")
    assert mismatches == [], mismatches


def test_verify_run_passes_on_generated_cases():
    """Phase 1 verification agrees with the Phase 2 data: build a run
    from the generated extraction cases and verify it."""
    task = load_task("tasks/invoices.yaml")
    cases = [c for c in _all_cases() if c["kind"] == "extraction"]
    rows = []
    for c in cases:
        r = c["recorded"]
        rows.append(
            {
                "id": c["case_id"],
                "predicted": r["predicted"],
                "expected": c["expected"],
                "scores": r["scores"],
                "violations": r["violations"],
                "confidence": r["confidence"],
                "decision": r["decision"],
                "cost": r["cost_usd"],
                "latency": 0.0,
            }
        )
    run_dataset_rules(task, rows)
    for r in rows:
        r["confidence"] = score_confidence(task, r["predicted"], r["violations"])
        r["decision"] = route(r["confidence"], r["violations"])
    metrics = aggregate(task, rows)
    metrics.update(routing_summary(rows))
    metrics["total_cost_usd"] = round(sum(r["cost"] for r in rows), 6)
    ver = verify_run(task, rows, metrics)
    assert ver.passed, [c.details for c in ver.failed_checks]
