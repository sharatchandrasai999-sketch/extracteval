"""Phase 1: typed boundary schemas."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from extracteval.models import (
    EvalRunMetrics,
    EvalRunResult,
    ExtractionResult,
    FieldDef,
    TaskSchema,
)


def test_enum_field_needs_choices():
    with pytest.raises(ValidationError):
        FieldDef(name="governing_law", type="enum")


def test_task_schema_field_lookup():
    task = TaskSchema(
        name="contracts",
        data_path="data/contracts.jsonl",
        fields=[
            FieldDef(name="value", type="number"),
            FieldDef(name="governing_law", type="enum", choices=["US", "UK", "EU"]),
        ],
    )
    assert task.field_names == ["value", "governing_law"]
    assert task.field("value").type == "number"


def test_extraction_result_rejects_negative_cost():
    with pytest.raises(ValidationError):
        ExtractionResult(
            case_id="x",
            predicted={},
            expected={},
            scores={"_all": True},
            confidence=1.0,
            decision="auto_approve",
            cost_usd=Decimal("-0.01"),
        )


def test_extraction_result_defaults():
    r = ExtractionResult(
        case_id="x",
        predicted={},
        expected={},
        scores={"_all": True},
        confidence=1.0,
        decision="auto_approve",
    )
    assert r.cost_usd == Decimal(0)
    assert r.violations == []


def test_eval_run_result_round_trip():
    run = EvalRunResult(
        run_id="run-1",
        task="invoices",
        provider="mock",
        model="mock-baseline",
        metrics=EvalRunMetrics(n_cases=1, exact_match=1.0),
        rows=[],
        timestamp=datetime.now(UTC),
    )
    assert run.status == "ok"
    assert EvalRunResult.model_validate(run.model_dump()).run_id == "run-1"
