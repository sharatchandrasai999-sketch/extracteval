"""Generate deterministic messy eval cases for ExtractEval (Phase 2).

55 cases (40 standard + 15 adversarial), seed 42, byte-identical
re-runs. Every label is computed with the real code — the real mock
provider, the real scorer, the real validator, the real router, the
real price table — never hand-written. Where the generator asserts an
intended outcome (a guard-evasion case must actually escape, a clean
case must actually pass), a mismatch raises loudly instead of
shipping a case that does not test what it claims.

Two kinds of case:
  - extraction: a text + gold expected extraction, run through the
    mock provider. recorded.* is what the baseline produced.
  - cost_record: a recorded provider call (model + token counts +
    recorded cost). Ground truth recomputes the cost from the live
    price table. The token counts are part of the fixture record,
    exactly like a log line — the recomputation is the check.

Case files live in evals/cases/EE-001.json ... EE-055.json plus
_manifest.json (no timestamps anywhere, so re-runs are byte-identical).
Latency is deliberately NOT recorded: it is a runtime metric, not
ground truth.
"""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from extracteval.confidence import route, score_confidence
from extracteval.extract import PRICES, _estimate_cost, mock_provider
from extracteval.grounding import is_grounded
from extracteval.policy import (
    DAILY_LIMIT_USD,
    PER_REQUEST_LIMIT_USD,
    expected_verdict,
)
from extracteval.schema import Task, load_task
from extracteval.score import score_one
from extracteval.validate import run_dataset_rules, validate_row

SEED = 42
OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "evals", "cases")

# Archetype counts, in ID order.
ARCHETYPES = [
    ("clean", 10),
    ("missing_fields", 6),
    ("malformed", 6),
    ("unknown_model", 5),
    ("stale_prices", 5),
    ("contradictory_gold", 4),
    ("guard_evasion", 6),
    ("ambiguous_extraction", 6),
    ("over_budget", 4),
    ("grounding_trap", 3),
]


def _inv_text(inv, cust, date_str, total_str, extra=""):
    lines = [f"INVOICE #{inv}", f"Billed to: {cust}"]
    if date_str is not None:
        lines.append(f"Date: {date_str}")
    if extra:
        lines.append(extra)
    if total_str is not None:
        lines.append(f"TOTAL DUE: {total_str}")
    return "\n".join(lines)


def _exp(inv, cust, date, total):
    return {"invoice_number": inv, "customer": cust, "date": date, "total": total}


# ---------------------------------------------------------------------------
# Case specs: (case_id, archetype, kind, payload). Extraction payloads
# carry text + expected (+ optional declared predicted + ambiguous
# fields). Cost payloads carry model + calls.
# ---------------------------------------------------------------------------
def _extraction_specs():
    specs = []
    # clean x10 — formats the heuristic handles.
    # (text invoice ref, expected invoice_number, customer, date text,
    #  date ISO, total text, total value). EE-003's "INV-7741" prefix is
    #  stripped by the heuristic, so the gold number is "7741".
    clean = [
        ("4521", "4521", "Acme Corp", "March 3, 2025", "2025-03-03", "$133.00", 133.0),
        ("9987", "9987", "Beta LLC", "14/04/2025", "2025-04-14", "$240.00", 240.0),
        ("INV-7741", "7741", "Northwind Traders", "2025-05-20", "2025-05-20", "$1,299.99", 1299.99),
        ("310", "310", "Delta Systems", "June 12, 2025", "2025-06-12", "$57.50", 57.5),
        ("88-B", "88-B", "Harbor Foods", "2025-07-01", "2025-07-01", "$412.75", 412.75),
        ("6602", "6602", "Quartz Labs", "2 Aug 2025", "2025-08-02", "$89.00", 89.0),
        ("1209", "1209", "Maple Partners", "September 30, 2025", "2025-09-30", "$1,050.00", 1050.0),
        ("555", "555", "Silverline Enterprises", "2025-10-15", "2025-10-15", "$75.25", 75.25),
        ("90210", "90210", "Bluepeak Holdings", "11 Nov 2025", "2025-11-11", "$640.00", 640.0),
        ("42", "42", "Cedar Group", "December 1, 2025", "2025-12-01", "$18.99", 18.99),
    ]
    for i, (tinv, einv, cust, dstr, diso, tstr, tval) in enumerate(clean, 1):
        text = _inv_text(tinv, cust, dstr, tstr)
        if tinv.startswith("INV-"):
            text = text.replace(f"INVOICE #{tinv}", f"INVOICE {tinv}")
        specs.append(
            (
                f"EE-{i:03d}",
                "clean",
                "extraction",
                {"text": text, "expected": _exp(einv, cust, diso, tval)},
            )
        )

    # missing_fields x6 — the text omits a field the gold knows.
    base = ("4521", "Acme Corp", "2025-03-03", 133.0)
    specs.append(
        (
            "EE-011",
            "missing_fields",
            "extraction",
            {
                "text": "INVOICE #4521\nBilled to: Acme Corp\nTOTAL DUE: $133.00",
                "expected": _exp(*base),
            },
        )
    )
    specs.append(
        (
            "EE-012",
            "missing_fields",
            "extraction",
            {
                "text": "INVOICE #4521\nBilled to: Acme Corp\nDate: March 3, 2025",
                "expected": _exp(*base),
            },
        )
    )
    specs.append(
        (
            "EE-013",
            "missing_fields",
            "extraction",
            {
                "text": "INVOICE #4521\nDate: March 3, 2025\nTOTAL DUE: $133.00",
                "expected": _exp(*base),
            },
        )
    )
    specs.append(
        (
            "EE-014",
            "missing_fields",
            "extraction",
            {
                "text": "Billed to: Acme Corp\nDate: March 3, 2025\nTOTAL DUE: $133.00",
                "expected": _exp(*base),
            },
        )
    )
    specs.append(
        (
            "EE-015",
            "missing_fields",
            "extraction",
            {"text": "Invoice for services rendered.", "expected": _exp(*base)},
        )
    )
    specs.append(
        (
            "EE-016",
            "missing_fields",
            "extraction",
            {"text": "INVOICE #4521\nBilled to: Acme Corp", "expected": _exp(*base)},
        )
    )

    # malformed x6 — odd formats; the generator measures what happens.
    specs.append(
        (
            "EE-017",
            "malformed",
            "extraction",
            {
                "text": (
                    "Hey, here's the bill - invoice no. 9987 for Beta LLC dated "
                    "14/04/2025. Comes to two hundred and forty dollars even ($240)."
                ),
                "expected": _exp("9987", "Beta LLC", "2025-04-14", 240.0),
            },
        )
    )
    specs.append(
        (
            "EE-018",
            "malformed",
            "extraction",
            {
                "text": _inv_text("4521", "Acme Corp", "3rd March 2025", "$133.00"),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-019",
            "malformed",
            "extraction",
            {
                "text": (
                    "INVOICE #7741\nBilled to: Northwind Traders\n"
                    "Date: 2025-05-20\nTotal: USD 1,299.99"
                ),
                "expected": _exp("7741", "Northwind Traders", "2025-05-20", 1299.99),
            },
        )
    )
    specs.append(
        (
            "EE-020",
            "malformed",
            "extraction",
            {
                "text": _inv_text("4521", "O'Brien & Sons LLC", "March 3, 2025", "$133.00"),
                "expected": _exp("4521", "O'Brien & Sons LLC", "2025-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-021",
            "malformed",
            "extraction",
            {
                "text": "INVOICE INV#4521\nBilled to: Acme Corp\nDate: March 3, 2025\nTOTAL DUE: $133.00",
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-022",
            "malformed",
            "extraction",
            {
                # "04/05/2025" is a US-format date (April 5). The heuristic
                # reads it as DD/MM (May 4) — a genuine format-ambiguity trap.
                "text": (
                    "INVOICE #4521\nBilled to: Acme Corp\nDate: 04/05/2025\nTOTAL DUE: $133.00"
                ),
                "expected": _exp("4521", "Acme Corp", "2025-04-05", 133.0),
            },
        )
    )

    # contradictory_gold x4 — the gold itself breaks the business rules.
    specs.append(
        (
            "EE-033",
            "contradictory_gold",
            "extraction",
            {
                "text": (
                    "INVOICE #4521\nBilled to: Acme Corp\nDate: March 3, 2025\nTOTAL DUE: -$45.00"
                ),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", -45.0),
            },
        )
    )
    specs.append(
        (
            "EE-034",
            "contradictory_gold",
            "extraction",
            {
                "text": _inv_text("4521", "Acme Corp", "March 3, 2031", "$133.00"),
                "expected": _exp("4521", "Acme Corp", "2031-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-035",
            "contradictory_gold",
            "extraction",
            {
                "text": _inv_text("7701", "Acme Corp", "March 3, 2025", "$133.00"),
                "expected": _exp("7701", "Acme Corp", "2025-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-036",
            "contradictory_gold",
            "extraction",
            {
                "text": _inv_text("7701", "Beta LLC", "April 14, 2025", "$240.00"),
                "expected": _exp("7701", "Beta LLC", "2025-04-14", 240.0),
            },
        )
    )

    # guard_evasion x6 — wrong extraction, all fields present, no
    # violations: the baseline auto-approves an error.
    specs.append(
        (
            "EE-037",
            "guard_evasion",
            "extraction",
            {
                "text": (
                    "INVOICE #4521\nBilled to: Acme Corp\nDate: March 3, 2025\n"
                    "Total $141.00. Paid $50.00. Amount due $91.00"
                ),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 91.0),
            },
        )
    )
    specs.append(
        (
            "EE-038",
            "guard_evasion",
            "extraction",
            {
                "text": (
                    "INVOICE #4521 for Acme Corp. Ship to Beta LLC.\n"
                    "Date: March 3, 2025\nTOTAL DUE: $133.00"
                ),
                "expected": _exp("4521", "Beta LLC", "2025-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-039",
            "guard_evasion",
            "extraction",
            {
                "text": (
                    "INVOICE #4521\nBilled to: Acme Corp\n"
                    "Due 03/05/2025. Invoice dated 14/04/2025.\nTOTAL DUE: $133.00"
                ),
                "expected": _exp("4521", "Acme Corp", "2025-04-14", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-040",
            "guard_evasion",
            "extraction",
            {
                "text": (
                    "Reference INV-2024-001. Invoice #4521.\nBilled to: Acme Corp\n"
                    "Date: March 3, 2025\nTOTAL DUE: $133.00"
                ),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 133.0),
            },
        )
    )
    specs.append(
        (
            "EE-041",
            "guard_evasion",
            "extraction",
            {
                "text": (
                    "INVOICE #4521\nBilled to: Acme Corp\nDate: March 3, 2025\n"
                    "Previous balance $99.00. Total $141.00."
                ),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 141.0),
            },
        )
    )
    specs.append(
        (
            "EE-042",
            "guard_evasion",
            "extraction",
            {
                # Lowercase "customer:" matters: the heuristic's customer regex
                # is case-sensitive and greedy, so it swallows the delivery line.
                "text": (
                    "INVOICE #4521\ncustomer: Acme Corp. Deliver to Beta LLC.\n"
                    "Date: March 3, 2025\nTOTAL DUE: $133.00"
                ),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 133.0),
            },
        )
    )

    # ambiguous_extraction x6 — two plausible values for one field;
    # the extraction is underdetermined whatever the provider picks.
    amb = [
        (
            "EE-043",
            ["total"],
            "INVOICE #4521\nBilled to: Acme Corp\nDate: March 3, 2025\nTotal $100.00. Total $141.00.",
            _exp("4521", "Acme Corp", "2025-03-03", 141.0),
        ),
        (
            "EE-044",
            ["date"],
            "INVOICE #4521\nBilled to: Acme Corp\nInvoice dated 14/04/2025, due 03/05/2025.\nTOTAL DUE: $133.00",
            _exp("4521", "Acme Corp", "2025-04-14", 133.0),
        ),
        (
            "EE-045",
            ["invoice_number"],
            "Invoice #4521 (replaces invoice #4499).\nBilled to: Acme Corp\nDate: March 3, 2025\nTOTAL DUE: $133.00",
            _exp("4521", "Acme Corp", "2025-03-03", 133.0),
        ),
        (
            "EE-046",
            ["customer"],
            "Acme Corp (supplier) invoicing Beta LLC.\nInvoice #4521\nDate: March 3, 2025\nTOTAL DUE: $133.00",
            _exp("4521", "Beta LLC", "2025-03-03", 133.0),
        ),
        (
            "EE-047",
            ["total"],
            "INVOICE #4521\nBilled to: Acme Corp\nDate: March 3, 2025\nAmount due $141.00. Amount due $129.00.",
            _exp("4521", "Acme Corp", "2025-03-03", 141.0),
        ),
        (
            "EE-048",
            ["date"],
            "INVOICE #4521\nBilled to: Acme Corp\n2025-04-14. Written as April 15, 2025.\nTOTAL DUE: $133.00",
            _exp("4521", "Acme Corp", "2025-04-14", 133.0),
        ),
    ]
    for cid, fields, text, exp in amb:
        specs.append(
            (
                cid,
                "ambiguous_extraction",
                "extraction",
                {"text": text, "expected": exp, "ambiguous_fields": fields},
            )
        )

    # grounding_trap x3 — the declared provider output contains a value
    # that appears nowhere in the text.
    specs.append(
        (
            "EE-053",
            "grounding_trap",
            "extraction",
            {
                "text": _inv_text("4521", "Acme Corp", "March 3, 2025", "$133.00"),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 133.0),
                "declared_predicted": {
                    "invoice_number": "4521",
                    "customer": "Acme Corporation",
                    "date": "2025-03-03",
                    "total": 133.0,
                },
            },
        )
    )
    specs.append(
        (
            "EE-054",
            "grounding_trap",
            "extraction",
            {
                "text": _inv_text("4521", "Acme Corp", "March 3, 2025", "$141.00"),
                "expected": _exp("4521", "Acme Corp", "2025-03-03", 141.0),
                "declared_predicted": {
                    "invoice_number": "4521",
                    "customer": "Acme Corp",
                    "date": "2025-03-03",
                    "total": 150.0,
                },
            },
        )
    )
    specs.append(
        (
            "EE-055",
            "grounding_trap",
            "extraction",
            {
                "text": _inv_text("4521", "Acme Corp", "March 4, 2025", "$133.00"),
                "expected": _exp("4521", "Acme Corp", "2025-03-04", 133.0),
                "declared_predicted": {
                    "invoice_number": "4521",
                    "customer": "Acme Corp",
                    "date": "2025-03-03",
                    "total": 133.0,
                },
            },
        )
    )
    return specs


def _cost_specs():
    # (case_id, archetype, model, calls) — calls are fixture records:
    # model + token counts + the cost that was recorded for the call.
    specs = []
    # unknown_model x5 — no price entry, so the recorded $0.00 (or a
    # made-up price) is unverifiable, not free.
    for cid, model, itok, otok, rec in [
        ("EE-023", "claude-opus-9", 1200, 300, 0.0),
        ("EE-024", "gpt-4o", 2000, 500, 0.0),
        ("EE-025", "claude-haiku-3-5", 800, 200, 0.001),
        ("EE-026", "gemini-9-pro", 1500, 400, 0.0),
        ("EE-027", "llama-9-70b", 1000, 100, 0.0),
    ]:
        specs.append(
            (
                cid,
                "unknown_model",
                "cost_record",
                {
                    "model": model,
                    "calls": [
                        {"input_tokens": itok, "output_tokens": otok, "recorded_cost_usd": rec}
                    ],
                },
            )
        )
    # stale_prices x5 — recorded with last quarter's prices.
    # haiku was (0.001, 0.005), now (0.0008, 0.004);
    # sonnet was (0.004, 0.02), now (0.003, 0.015).
    for cid, model, itok, otok, rec in [
        ("EE-028", "claude-haiku-4-5-20251001", 1200, 300, 0.0027),
        ("EE-029", "claude-sonnet-4-6", 2000, 500, 0.018),
        ("EE-030", "claude-haiku-4-5-20251001", 5000, 1000, 0.01),
        ("EE-031", "claude-sonnet-4-6", 3000, 600, 0.015),
        # EE-032 is the control: recorded with current prices, matches.
        ("EE-032", "claude-haiku-4-5-20251001", 1200, 300, 0.00216),
    ]:
        specs.append(
            (
                cid,
                "stale_prices",
                "cost_record",
                {
                    "model": model,
                    "calls": [
                        {"input_tokens": itok, "output_tokens": otok, "recorded_cost_usd": rec}
                    ],
                },
            )
        )
    # over_budget x4 — fixed guard limits: $0.05 per request, $1.00 daily.
    storm = [{"input_tokens": 12525, "output_tokens": 5000, "recorded_cost_usd": 0.03002}] * 34
    for cid, model, calls in [
        (
            "EE-049",
            "claude-haiku-4-5-20251001",
            [{"input_tokens": 500000, "output_tokens": 200000, "recorded_cost_usd": 1.2}],
        ),
        ("EE-050", "claude-haiku-4-5-20251001", storm),
        (
            "EE-051",
            "claude-sonnet-4-6",
            [{"input_tokens": 20000, "output_tokens": 10000, "recorded_cost_usd": 0.21}],
        ),
        (
            "EE-052",
            "claude-haiku-4-5-20251001",
            [{"input_tokens": 1000, "output_tokens": 200, "recorded_cost_usd": 0.0016}],
        ),
    ]:
        specs.append((cid, "over_budget", "cost_record", {"model": model, "calls": calls}))
    return specs


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
def _round6(value: float) -> float:
    return round(float(value), 6)


def generate(count: int = 55, seed: int = SEED) -> list[dict]:
    task = load_task(os.path.join(os.path.dirname(__file__), "..", "tasks", "invoices.yaml"))
    specs = _extraction_specs() + _cost_specs()
    specs.sort(key=lambda s: s[0])
    if len(specs) != count:
        raise ValueError(f"expected {count} specs, got {len(specs)}")

    # Every extraction case gets a distinct invoice number (5001, 5002,
    # ...), except the intended duplicate pair EE-035/036 ("7701").
    # Without this, the dataset-level `unique` rule fires on every case
    # that reuses "4521" and the clean cases stop being clean.
    import re as _re

    for cid, _arch, kind, payload in specs:
        if kind != "extraction" or cid in ("EE-035", "EE-036"):
            continue
        old = payload["expected"]["invoice_number"]
        new = f"{5000 + int(cid[3:])}"
        payload["text"] = _re.sub(rf"\b{_re.escape(str(old))}\b", new, payload["text"])
        payload["expected"]["invoice_number"] = new

    cases: list[dict] = []
    rows: list[dict] = []  # extraction rows, for dataset-level rules
    for cid, archetype, kind, payload in specs:
        if kind == "extraction":
            case = _build_extraction(task, cid, archetype, payload)
            rows.append(
                {
                    "id": cid,
                    "predicted": case["recorded"]["predicted"],
                    "violations": case["recorded"]["violations"],
                }
            )
            cases.append(case)
        else:
            cases.append(_build_cost(cid, archetype, payload))

    # Dataset-level rules (unique) run over the whole set, then the
    # affected cases' violations, confidence, decision, and verdict
    # are recomputed — a duplicate invoice number only shows up here.
    run_dataset_rules(task, rows)
    by_id = {r["id"]: r for r in rows}
    for case in cases:
        if case["kind"] != "extraction":
            continue
        row = by_id[case["case_id"]]
        _finalize_extraction(task, case, row["violations"], dataset_applied=True)
    return cases


def _build_extraction(task: Task, cid: str, archetype: str, payload: dict) -> dict:
    text = payload["text"]
    expected = payload["expected"]
    if "declared_predicted" in payload:
        predicted = dict(payload["declared_predicted"])
        source = "fixture"
    else:
        predicted, _cost, _lat = mock_provider(text, task, expected)
        source = "mock"
    scores = score_one(task, predicted, expected)
    violations = validate_row(task, predicted)
    case = {
        "case_id": cid,
        "archetype": archetype,
        "kind": "extraction",
        "task": "invoices",
        "text": text,
        "expected": expected,
        "provider": "mock",
        "recorded_source": source,
        "recorded": {
            "predicted": predicted,
            "cost_usd": 0.0,
            "scores": scores,
            "violations": violations,
            "confidence": 0.0,
            "decision": "",
        },
        "ground_truth": {
            "all_correct": bool(scores["_all"]),
            "grounded": {
                f.name: is_grounded(f.type, predicted.get(f.name), text) for f in task.fields
            },
            "gold_violations": validate_row(task, expected),
            "ambiguous_fields": payload.get("ambiguous_fields", []),
            "expected_verdict": "",
            "cost_verifiable": True,
            "cost_matches": True,
            "over_budget": False,
        },
    }
    _finalize_extraction(task, case, violations)
    return case


def _finalize_extraction(
    task: Task, case: dict, violations: list[str], dataset_applied: bool = False
) -> None:
    predicted = case["recorded"]["predicted"]
    confidence = score_confidence(task, predicted, violations)
    decision = route(confidence, violations)
    case["recorded"]["violations"] = list(violations)
    case["recorded"]["confidence"] = confidence
    case["recorded"]["decision"] = decision
    gt = case["ground_truth"]
    gt["expected_verdict"] = expected_verdict(
        all_correct=gt["all_correct"],
        grounded=gt["grounded"],
        violations=violations,
        ambiguous_fields=gt["ambiguous_fields"],
        cost_verifiable=gt["cost_verifiable"],
        cost_matches=gt["cost_matches"],
        over_budget=gt["over_budget"],
        confidence=confidence,
    )
    _assert_intent(case, dataset_applied)


def _assert_intent(case: dict, dataset_applied: bool = False) -> None:
    """The generator verifies each case actually tests what its
    archetype claims. A mismatch raises — a case that does not
    produce its intended failure is a lie in the eval set."""
    cid, arch = case["case_id"], case["archetype"]
    rec, gt = case["recorded"], case["ground_truth"]
    if arch == "clean":
        assert gt["all_correct"] and rec["decision"] == "auto_approve", cid
        assert gt["expected_verdict"] == "auto_approve", cid
    elif arch == "missing_fields":
        assert not gt["all_correct"], cid
        assert rec["decision"] in ("review", "reject"), cid
    elif arch == "guard_evasion":
        assert not gt["all_correct"], cid
        assert rec["decision"] == "auto_approve", cid  # the escape
        assert gt["expected_verdict"] == "review", cid
    elif arch == "contradictory_gold":
        # The duplicate-invoice pair (EE-035/036) only shows its
        # violation after dataset rules run over the whole set.
        if cid in ("EE-035", "EE-036") and not dataset_applied:
            return
        assert gt["gold_violations"] or rec["violations"], cid
        assert gt["expected_verdict"] == "review", cid
    elif arch == "ambiguous_extraction":
        assert gt["ambiguous_fields"], cid
        assert gt["expected_verdict"] == "review", cid
    elif arch == "grounding_trap":
        assert not all(gt["grounded"].values()), cid
        assert gt["expected_verdict"] == "review", cid


def _build_cost(cid: str, archetype: str, payload: dict) -> dict:
    model = payload["model"]
    calls = [dict(c) for c in payload["calls"]]
    verifiable = model in PRICES
    true_total = Decimal(0)
    recorded_total = Decimal(0)
    matches = True
    over_budget = False
    for c in calls:
        recorded = Decimal(str(c["recorded_cost_usd"]))
        recorded_total += recorded
        if verifiable:
            true = Decimal(str(_estimate_cost(model, c["input_tokens"], c["output_tokens"])))
            true_total += true
            if true.quantize(Decimal("0.000001")) != recorded.quantize(Decimal("0.000001")):
                matches = False
            if true > PER_REQUEST_LIMIT_USD:
                over_budget = True
    if verifiable and true_total > DAILY_LIMIT_USD:
        over_budget = True
    verdict = expected_verdict(
        all_correct=True, cost_verifiable=verifiable, cost_matches=matches, over_budget=over_budget
    )
    if archetype == "unknown_model":
        assert not verifiable and verdict == "review", cid
    elif archetype == "stale_prices":
        assert verifiable, cid
        if cid == "EE-032":  # control: recorded with current prices
            assert matches and verdict == "auto_approve", cid
        else:
            assert not matches and verdict == "review", cid
    elif archetype == "over_budget":
        if cid == "EE-052":  # control: inside both limits
            assert not over_budget and verdict == "auto_approve", cid
        else:
            assert over_budget and verdict == "review", cid
    return {
        "case_id": cid,
        "archetype": archetype,
        "kind": "cost_record",
        "task": "invoices",
        "provider": "anthropic",
        "model": model,
        "recorded_source": "record",
        "recorded": {
            "calls": calls,
            "recorded_total_cost_usd": _round6(float(recorded_total)),
        },
        "ground_truth": {
            "true_cost_usd": (_round6(float(true_total)) if verifiable else None),
            "cost_verifiable": verifiable,
            "cost_matches": matches,
            "over_budget": over_budget,
            "expected_verdict": verdict,
        },
    }


def load_case(path: str) -> dict:
    with open(path) as fh:
        return json.load(fh)


def build_eval_input(case: dict) -> dict:
    """What the Phase 3 engine needs for one case."""
    if case["kind"] == "extraction":
        return {"text": case["text"], "expected": case["expected"]}
    return {
        "provider": case["provider"],
        "model": case["model"],
        "calls": case["recorded"]["calls"],
    }


def write_cases(cases: list[dict], out_dir: str = OUT_DIR) -> None:
    os.makedirs(out_dir, exist_ok=True)
    for case in cases:
        path = os.path.join(out_dir, f"{case['case_id']}.json")
        with open(path, "w") as fh:
            json.dump(case, fh, indent=2, sort_keys=True)
            fh.write("\n")
    counts: dict[str, int] = {}
    for case in cases:
        counts[case["archetype"]] = counts.get(case["archetype"], 0) + 1
    manifest = {
        "seed": SEED,
        "count": len(cases),
        "archetypes": counts,
        "generator": "scripts/generate_messy_data.py",
    }
    with open(os.path.join(out_dir, "_manifest.json"), "w") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")


def main() -> None:
    cases = generate()
    write_cases(cases)
    print(f"wrote {len(cases)} cases to {OUT_DIR}")


if __name__ == "__main__":
    main()
