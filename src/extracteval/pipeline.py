"""Typed eval pipeline (Phase 3).

The v0.1.0 runner trusts the provider: it scores what came back,
validates the declared rules, and routes on confidence. The typed
pipeline adds the checks the Phase 2 messy data showed were missing,
and it runs them *before* a result can be auto-approved:

  1. cost verification — a call's cost is recomputed from its token
     counts and the live price table (unknown model or missing tokens
     means the cost cannot be verified, never a free pass);
  2. budget guard — per-request $0.05 / daily $1.00, in Decimal;
  3. grounding — every extracted value must appear in the source text;
  4. ambiguity — more than one distinct candidate for a field, a
     format-ambiguous date, or a sign the extraction dropped;
  5. fragment — a string value that is a fragment of a longer word;
  6. verification — the Phase 1 rules recompute every number.

Any gate failing routes the case to review (a reject stays a reject).
The state machine drives the run and every transition lands in the
audit trail. The legacy runner is untouched: `run()` is the new
path, and its numbers must agree with the legacy runner on the
bundled tasks (see test_pipeline.py).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from .ambiguity import ambiguous_fields, has_sign_mismatch
from .confidence import route, routing_summary, score_confidence
from .config import ExtractEvalSettings
from .config import settings as default_settings
from .errors import VerificationFailedError
from .grounding import is_fragment, is_grounded
from .models import (
    CheckResult,
    EvalRunMetrics,
    EvalRunResult,
    ExtractionResult,
)
from .policy import DAILY_LIMIT_USD, PER_REQUEST_LIMIT_USD
from .providers import get_typed_provider
from .runner import load_cases
from .schema import Task
from .score import aggregate, score_one
from .state_machine import EvalRunStateMachine, RunState
from .telemetry import LatencyTracker, log
from .validate import run_dataset_rules, validate_row
from .verification import (
    check_budget,
    check_cost_call,
    verify_run,
)


class Pipeline:
    def __init__(
        self, settings: ExtractEvalSettings | None = None, spent_today_usd: Decimal = Decimal(0)
    ) -> None:
        self.settings = settings or default_settings
        self.spent_today = spent_today_usd
        self.latency = LatencyTracker()

    # -- live runs ------------------------------------------------------
    def run(self, task: Task, provider: str = "mock", model: str | None = None) -> EvalRunResult:
        run_id = f"run-{uuid.uuid4().hex[:8]}"
        sm = EvalRunStateMachine(run_id)
        sm.transition(RunState.LOADING, reason=f"task {task.name}")
        cases = load_cases(task)
        sm.transition(RunState.EXTRACTING, reason=f"{len(cases)} cases")
        fn = get_typed_provider(provider)
        label = (
            model
            if (provider == "anthropic" and model)
            else ("claude-haiku-4-5-20251001" if provider == "anthropic" else "mock-baseline")
        )
        rows: list[dict[str, Any]] = []
        for case in cases:
            if provider == "anthropic":
                call = fn(case["text"], task, label)
            else:
                call = fn(case["text"], task, case.get("expected"))
            rows.append(
                self._process_case(
                    task,
                    case["id"],
                    case["text"],
                    case.get("expected", {}),
                    call.predicted,
                    call.cost_usd,
                    call.latency_s,
                    call.input_tokens,
                    call.output_tokens,
                    call.model,
                    run_id,
                )
            )
        sm.transition(RunState.SCORING, reason="scores recomputed")
        sm.transition(RunState.VALIDATING, reason="row + dataset rules")
        run_dataset_rules(task, rows)
        sm.transition(RunState.ROUTING, reason="confidence + gates")
        return self._finish_run(task, provider, label, rows, sm, run_id)

    # -- recorded cases (Phase 2 messy set) ------------------------------
    def evaluate_cases(self, task: Task, cases: list[dict[str, Any]]) -> EvalRunResult:
        """Evaluate recorded extraction cases: the extraction is the
        case file's recorded predicted value, not a fresh provider
        call. The gates, routing, and verification are the live path."""
        run_id = f"run-{uuid.uuid4().hex[:8]}"
        sm = EvalRunStateMachine(run_id)
        sm.transition(RunState.LOADING, reason=f"{len(cases)} cases")
        sm.transition(RunState.EXTRACTING, reason="recorded extractions")
        rows: list[dict[str, Any]] = []
        for case in cases:
            rec = case["recorded"]
            rows.append(
                self._process_case(
                    task,
                    case["case_id"],
                    case["text"],
                    case["expected"],
                    rec["predicted"],
                    Decimal(str(rec.get("cost_usd", 0.0))),
                    0.0,
                    None,
                    None,
                    "mock-baseline",
                    run_id,
                )
            )
        sm.transition(RunState.SCORING, reason="scores recomputed")
        sm.transition(RunState.VALIDATING, reason="row + dataset rules")
        run_dataset_rules(task, rows)
        sm.transition(RunState.ROUTING, reason="confidence + gates")
        return self._finish_run(task, "mock", "mock-baseline", rows, sm, run_id)

    def evaluate_case(self, task: Task, case: dict[str, Any]) -> ExtractionResult:
        """Evaluate one recorded extraction case on its own. Dataset-
        level rules do not apply to a single case (the `unique` rule
        needs the batch), so use evaluate_cases() for verdicts; this
        method exists for single-case latency measurement and for the
        API in Phase 5."""
        rec = case["recorded"]
        row = self._process_case(
            task,
            case["case_id"],
            case["text"],
            case["expected"],
            rec["predicted"],
            Decimal(str(rec.get("cost_usd", 0.0))),
            0.0,
            None,
            None,
            "mock-baseline",
            "single",
        )
        row["confidence"] = score_confidence(task, row["predicted"], row["violations"])
        row["base_decision"] = route(
            row["confidence"],
            row["violations"],
            self.settings.auto_threshold,
            self.settings.review_threshold,
        )
        row["decision"] = row["base_decision"]
        if row["decision"] != "reject" and row["gate_reasons"]:
            row["decision"] = "review"
        return ExtractionResult(
            case_id=row["id"],
            predicted=row["predicted"],
            expected=row["expected"],
            scores=row["scores"],
            violations=row["violations"],
            confidence=row["confidence"],
            decision=row["decision"],
            cost_usd=Decimal(str(row["cost"])),
            gate_reasons=list(row["gate_reasons"]),
            latency_s=row["latency"],
        )

    def evaluate_cost_case(self, case: dict[str, Any]) -> dict[str, Any]:
        """Verdict for one recorded provider-call case (EE-023–032,
        EE-049–052). Returns the verdict, the checks, and whether it
        matches the case file's ground truth."""
        model = case["model"]
        checks: list[CheckResult] = []
        total = Decimal(0)
        max_call = Decimal(0)
        for call in case["recorded"]["calls"]:
            recorded = Decimal(str(call["recorded_cost_usd"]))
            checks.append(
                check_cost_call(model, call["input_tokens"], call["output_tokens"], recorded)
            )
            total += recorded
            max_call = max(max_call, recorded)
        checks.append(
            CheckResult(
                check_id="budget",
                passed=max_call <= PER_REQUEST_LIMIT_USD,
                details=(
                    f"largest single call ${max_call} vs per-request limit ${PER_REQUEST_LIMIT_USD}"
                ),
            )
        )
        checks.append(
            CheckResult(
                check_id="budget",
                passed=total <= DAILY_LIMIT_USD,
                details=f"run total ${total} vs daily limit ${DAILY_LIMIT_USD}",
            )
        )
        verdict = "auto_approve" if all(c.passed for c in checks) else "review"
        return {
            "case_id": case["case_id"],
            "verdict": verdict,
            "checks": checks,
            "matches_ground_truth": verdict == case["ground_truth"]["expected_verdict"],
        }

    # -- per-case processing ---------------------------------------------
    def _process_case(
        self,
        task: Task,
        case_id: str,
        text: str,
        expected: dict[str, Any],
        predicted: dict[str, Any],
        cost: Decimal,
        latency: float,
        input_tokens: int | None,
        output_tokens: int | None,
        model: str,
        run_id: str,
    ) -> dict[str, Any]:
        cost = Decimal(str(cost))
        reasons: list[str] = []
        # Cost verification. The mock spends nothing by construction,
        # so its cost must be $0.00; any other provider must report
        # tokens for a priced model.
        if model == "mock-baseline":
            if cost != 0:
                reasons.append("mock cost is not $0.00")
        else:
            cost_check = check_cost_call(model, input_tokens, output_tokens, cost)
            if not cost_check.passed:
                reasons.append(f"cost unverifiable: {cost_check.details}")
        budget = check_budget(cost, self.spent_today, PER_REQUEST_LIMIT_USD, DAILY_LIMIT_USD)
        if not budget.passed:
            reasons.append(f"budget: {budget.details}")
        self.spent_today += cost
        self.latency.record(latency)

        grounded = {f.name: is_grounded(f.type, predicted.get(f.name), text) for f in task.fields}
        if not all(grounded.values()):
            bad = [k for k, v in grounded.items() if not v]
            reasons.append(f"ungrounded fields: {bad}")
        # Fragments only apply to string/enum values: a number's float
        # form ("133.0") is a prefix of its text form ("133.00") and
        # must not count as truncated.
        fragments = [
            f.name
            for f in task.fields
            if f.type in ("string", "enum") and is_fragment(predicted.get(f.name), text)
        ]
        if fragments:
            reasons.append(f"fragmented values: {fragments}")
        amb = ambiguous_fields(task, text, predicted)
        if amb:
            reasons.append(f"ambiguous fields: {amb}")
        signs = [
            f.name for f in task.fields if has_sign_mismatch(f.name, predicted.get(f.name), text)
        ]
        if signs:
            reasons.append(f"sign mismatch: {signs}")

        scores = score_one(task, predicted, expected)
        violations = validate_row(task, predicted)
        return {
            "id": case_id,
            "predicted": predicted,
            "expected": expected,
            "scores": scores,
            "violations": violations,
            "cost": float(cost),
            "latency": round(latency, 4),
            "grounded": grounded,
            "gate_reasons": reasons,
            "confidence": 0.0,
            "decision": "",
            "base_decision": "",
        }

    def _finish_run(
        self,
        task: Task,
        provider: str,
        model: str,
        rows: list[dict[str, Any]],
        sm: EvalRunStateMachine,
        run_id: str,
    ) -> EvalRunResult:
        # Confidence + base routing, then the gates. The base decision
        # is kept separately: verification recomputes what the router
        # said, not what the gates did.
        for r in rows:
            r["confidence"] = score_confidence(task, r["predicted"], r["violations"])
            r["base_decision"] = route(
                r["confidence"],
                r["violations"],
                self.settings.auto_threshold,
                self.settings.review_threshold,
            )
            r["decision"] = r["base_decision"]
            if r["decision"] != "reject" and r["gate_reasons"]:
                r["decision"] = "review"
                sm.flag_review(r["id"])
        if sm.needs_human_review:
            sm.transition(
                RunState.NEEDS_HUMAN_REVIEW, reason=f"{len(sm.review_case_ids)} cases to review"
            )
        # Verification runs on the base rows (base decisions).
        base_rows = [{**r, "decision": r["base_decision"]} for r in rows]
        metrics = aggregate(task, base_rows)
        metrics.update(routing_summary(base_rows))
        total_cost = sum(Decimal(str(r["cost"])) for r in rows)
        metrics.update(
            {
                "task": task.name,
                "provider": provider,
                "model": model,
                "total_cost_usd": round(float(total_cost), 6),
                "avg_latency_s": round(sum(r["latency"] for r in rows) / max(len(rows), 1), 4),
                "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        verification = verify_run(
            task, base_rows, metrics, self.settings.auto_threshold, self.settings.review_threshold
        )
        if not verification.passed:
            failed = [c.check_id for c in verification.failed_checks]
            sm.transition(RunState.BLOCKED, reason=f"verification failed: {failed}")
            raise VerificationFailedError(f"run {run_id}: verification failed: {failed}")
        sm.transition(RunState.RECORDED, reason=f"{len(rows)} rows")
        sm.transition(RunState.CLOSED)
        # Typed metrics use the final (gated) decisions.
        final_summary = routing_summary(rows)
        typed_rows = [
            ExtractionResult(
                case_id=r["id"],
                predicted=r["predicted"],
                expected=r["expected"],
                scores=r["scores"],
                violations=r["violations"],
                confidence=r["confidence"],
                decision=r["decision"],
                cost_usd=Decimal(str(r["cost"])),
                latency_s=r["latency"],
                gate_reasons=list(r["gate_reasons"]),
            )
            for r in rows
        ]
        typed_metrics = EvalRunMetrics(
            n_cases=len(rows),
            per_field_accuracy={
                f.name: metrics.get(f"{f.name}_accuracy", 0.0) for f in task.fields
            },
            exact_match=metrics.get("exact_match", 0.0),
            auto_approve_rate=final_summary["auto_approve_rate"],
            review_rate=final_summary["review_rate"],
            reject_rate=final_summary["reject_rate"],
            auto_approve_precision=final_summary["auto_approve_precision"],
            errors_escaped=final_summary["errors_escaped"],
            n_auto_approved=final_summary["n_auto_approved"],
            total_cost_usd=Decimal(str(metrics["total_cost_usd"])),
            avg_latency_s=metrics["avg_latency_s"],
        )
        status: Literal["ok", "blocked", "needs_human_review"] = (
            "needs_human_review" if sm.needs_human_review else "ok"
        )
        log.info(
            "eval_run.complete",
            run_id=run_id,
            task=task.name,
            provider=provider,
            n_cases=len(rows),
            exact_match=typed_metrics.exact_match,
            errors_escaped=typed_metrics.errors_escaped,
            needs_review=len(sm.review_case_ids),
        )
        return EvalRunResult(
            run_id=run_id,
            task=task.name,
            provider=provider,
            model=model,
            metrics=typed_metrics,
            rows=typed_rows,
            timestamp=datetime.now(UTC),
            status=status,
            audit_trail=list(sm.audit_trail),
        )
