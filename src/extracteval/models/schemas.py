"""Typed boundary schemas (Phase 1, Pydantic v2).

The legacy code passes plain dicts between extract, score, validate,
confidence, and the runner. These schemas are the typed version of
exactly those dicts — same field names, same meanings — so the
Phase 3 typed runner can be checked against them without changing
what the v0.1.0 code computes. Money is Decimal everywhere here;
the float costs the providers return are converted at the boundary.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

FieldType = Literal["string", "number", "date", "enum"]
Decision = Literal["auto_approve", "review", "reject"]


class FieldDef(BaseModel):
    """One field of a task schema (mirrors schema.Field)."""

    name: str
    type: FieldType = "string"
    description: str = ""
    choices: list[str] | None = None
    rules: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _enum_needs_choices(self) -> FieldDef:
        if self.type == "enum" and not self.choices:
            raise ValueError(f"Field '{self.name}': enum type needs choices.")
        return self


class TaskSchema(BaseModel):
    """A task definition (mirrors schema.Task)."""

    name: str
    description: str = ""
    data_path: str
    fields: list[FieldDef]

    @property
    def field_names(self) -> list[str]:
        return [f.name for f in self.fields]

    def field(self, name: str) -> FieldDef:
        return next(f for f in self.fields if f.name == name)


class ExtractionResult(BaseModel):
    """One case: what the provider extracted, how it scored, and the
    routing decision. Mirrors one row of runner.run_eval's output."""

    case_id: str
    predicted: dict[str, Any]
    expected: dict[str, Any]
    scores: dict[str, bool]
    violations: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    decision: Decision
    cost_usd: Decimal = Field(default=Decimal(0), ge=0)
    latency_s: float = Field(default=0.0, ge=0)
    gate_reasons: list[str] = Field(default_factory=list)


class EvalRunMetrics(BaseModel):
    """Aggregate numbers for one eval run (mirrors runner metrics)."""

    n_cases: int = Field(ge=0)
    per_field_accuracy: dict[str, float] = Field(default_factory=dict)
    exact_match: float = Field(ge=0.0, le=1.0)
    auto_approve_rate: float = Field(ge=0.0, le=1.0, default=0.0)
    review_rate: float = Field(ge=0.0, le=1.0, default=0.0)
    reject_rate: float = Field(ge=0.0, le=1.0, default=0.0)
    auto_approve_precision: float | None = Field(default=None, ge=0.0, le=1.0)
    errors_escaped: int = Field(ge=0, default=0)
    n_auto_approved: int = Field(ge=0, default=0)
    total_cost_usd: Decimal = Field(default=Decimal(0), ge=0)
    avg_latency_s: float = Field(default=0.0, ge=0)


class EvalRunResult(BaseModel):
    """A complete eval run: metrics plus every case row."""

    run_id: str
    task: str
    provider: str
    model: str
    metrics: EvalRunMetrics
    rows: list[ExtractionResult] = Field(default_factory=list)
    timestamp: datetime
    status: Literal["ok", "blocked", "needs_human_review"] = "ok"
    audit_trail: list[str] = Field(default_factory=list)


class LeaderboardEntry(BaseModel):
    """One row of the multi-model leaderboard (mirrors compare output)."""

    provider: str
    model: str
    exact_match: float = Field(ge=0.0, le=1.0)
    total_cost_usd: Decimal = Field(default=Decimal(0), ge=0)
    avg_latency_s: float = Field(default=0.0, ge=0)
    auto_approve_precision: float | None = None
    errors_escaped: int = Field(ge=0, default=0)


class ProviderCall(BaseModel):
    """One provider call, typed. Token counts are None when the
    provider does not report them (the mock never spends, so its
    cost is 0 by construction and needs no tokens to verify)."""

    predicted: dict[str, Any]
    cost_usd: Decimal = Field(default=Decimal(0), ge=0)
    latency_s: float = Field(default=0.0, ge=0)
    input_tokens: int | None = None
    output_tokens: int | None = None
    model: str


class CheckResult(BaseModel):
    """One deterministic verification check."""

    check_id: str
    passed: bool
    details: str = ""


class VerificationResult(BaseModel):
    """The outcome of verifying an eval run's numbers."""

    passed: bool
    checks: list[CheckResult] = Field(default_factory=list)

    @property
    def failed_checks(self) -> list[CheckResult]:
        return [c for c in self.checks if not c.passed]
