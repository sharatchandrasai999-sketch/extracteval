# ExtractEval Architecture

## What it is

A schema-driven framework for structured extraction *and* its
evaluation. A task (YAML: fields, types, rules, gold data) is pure
config. A provider (how to extract — LLM, regex baseline, future
fine-tuned model) is a swappable function. The scorer reads field
types from the schema and compares accordingly. The supervisor layer
(confidence + validation rules) decides per result whether it can be
auto-approved or needs a human.

## The v0.1.0 core (unchanged by the rebuild)

```
tasks/*.yaml  ──►  schema (typed fields)
                       │
data/*.jsonl (gold) ──►  runner  ──►  type-aware scorer  ──►  metrics
                       ▲
  providers: mock | anthropic
```

| Module | Job |
|---|---|
| `schema.py` | YAML → `Task` / `Field` dataclasses; `VALID_TYPES` = string, number, date, enum |
| `extract.py` | Providers return `(predicted_dict, cost_usd, latency_s)`. Mock = heuristic per task or deterministic noisy oracle. Anthropic = real LLM call, prompt built from the schema |
| `score.py` | Type-aware per-field comparison; `score_one` + `aggregate` (per-field accuracy, exact match) |
| `validate.py` | Row rules (`required`, `non_negative`, `positive`, `not_future`, `in_choices`) + dataset rule (`unique`) |
| `confidence.py` | Confidence 1.0 − 0.25/missing field − 0.40/violation; route: auto_approve ≥ 0.90 with no violations, reject < 0.20, else review |
| `runner.py` | `run_eval` (extract → validate → score → dataset rules → confidence/route → aggregate) and `compare` (leaderboard sorted by exact match desc, cost asc) |
| `report.py` | Terminal tables + leaderboards + routing summary |
| `cli.py` | `run` / `compare` / `try` |
| `app.py` | Streamlit dashboard |

## The Phase 1 production layer (new, additive)

Nothing above changed behavior. The new layer is a typed boundary
around the same computations:

```
models/schemas.py     Pydantic v2: FieldDef, TaskSchema, ExtractionResult,
                      EvalRunMetrics, EvalRunResult, LeaderboardEntry,
                      CheckResult, VerificationResult. Money is Decimal.
state_machine.py      EvalRunStateMachine: RECEIVED → LOADING → EXTRACTING
                      → SCORING → VALIDATING → ROUTING → RECORDED → CLOSED,
                      with BLOCKED and NEEDS_HUMAN_REVIEW first-class.
                      Every transition lands in the audit trail.
verification/         Pure rules that recompute what the runner reported:
                      score math, aggregate math, routing math, cost-total
                      math, validation math. verify_run() runs all five.
telemetry.py          structlog JSON logs + LatencyTracker (p50/p95).
config.py             pydantic-settings, EXTRACTEVAL_ prefix.
errors.py             Typed errors (UnknownProviderError, InvalidTransitionError, ...).
api/main.py           FastAPI factory; /health only for now.
Dockerfile / docker-compose.yml   API image, port 8000.
```

## Data flow, one eval run

1. **LOADING** — `load_task` parses the YAML; `load_cases` reads the JSONL.
2. **EXTRACTING** — the provider returns `(predicted, cost, latency)` per case.
3. **SCORING** — `score_one` compares predicted vs expected by field type.
4. **VALIDATING** — row rules, then dataset rules (`unique`) across the batch.
5. **ROUTING** — confidence + route per case (`auto_approve` / `review` / `reject`).
6. **RECORDED** — metrics + rows saved to `results/`.
7. **CLOSED** — or `NEEDS_HUMAN_REVIEW` first, when any case routes to review.

## The Phase 3 typed pipeline (new)

`pipeline.py` is the new path; the legacy runner is untouched and
`Pipeline().run()` must agree with it on the bundled tasks
(exact_match, cost, case count — see `test_pipeline.py`).

Per case, before any auto-approval, the pipeline runs six gates:

```
providers.py       Typed providers returning ProviderCall (predicted,
                   Decimal cost, latency, token counts or None).
                   Mock: cost $0 by construction, tokens None.
                   Anthropic: real usage tokens from the API response.
ambiguity.py       find_candidates per field: total-labeled amounts
                   (amounts after total/amount/due/balance/payable/owe/
                   outstanding/grand — line items, shipping, tax, and
                   subtotals are not total candidates), all dates, all
                   invoice references, all company names. A field is
                   ambiguous with >1 distinct candidate, a numeric date
                   whose day and month are both ≤12 and differ (unless
                   the text declares its format), or an extracted amount
                   that is not among the total-labeled amounts.
                   has_sign_mismatch: the text's amount is negative,
                   the extraction is positive.
grounding.py       is_grounded (Phase 2) + is_fragment: a string value
                   that is a fragment of a longer word ("O" for
                   "O'Brien & Sons LLC"). Numbers/dates cannot fragment.
verification/      check_cost_call (recompute a call's cost from its
                   tokens and the live price table; unknown model or
                   missing tokens = unverifiable = fail) and
                   check_budget (per-request $0.05 / daily $1.00,
                   Decimal). check_routing_math and verify_run now take
                   the configured thresholds.
pipeline.py        Pipeline.run() (live eval) and evaluate_cases() /
                   evaluate_cost_case() (the Phase 2 recorded set).
                   Any gate failing routes the case to review; a reject
                   stays a reject. Verification runs on the base rows
                   (base decisions, so the routing check recomputes what
                   the router said, not what the gates did); a
                   verification failure blocks the run.
cli.py             extracteval verify <task> — runs the pipeline, prints
                   the review queue, exits 1 only on verification
                   failure or a blocked run.
```

On the 55 Phase 2 cases the pipeline's verdicts match the ground
truth 55/55: all 10 baseline escapes route to review, all 16 correct
auto-approvals stay approved, 0 errors escaped. On the bundled
invoices task it agrees with the legacy runner (exact_match 0.8667,
inv_11 reject, inv_15 review) — the gates add no false reviews
there.

Two cases were rewritten in Phase 3 to be genuinely ambiguous
(their first drafts were settled by their labels): EE-043 now has
two "Total" amounts that disagree, EE-047 two "Amount due" amounts
that disagree. EE-045 and EE-048 were fixed the same way at the
start of Phase 3 (two invoice references; two conflicting dates).

## What Phase 3 deliberately does not do

- **Persistence.** The SQLite store, review queue, and API routes land
  in Phase 5. Phase 3 only returns typed results; nothing is stored.

## Phase 4 — benchmark (measured, not claimed)

`benchmark.py` (`run_benchmark`) compares the v0.1.0 router against
the Phase 3 pipeline on the 55 Phase 2 cases; `evals/run_benchmark.py`
writes `docs/BENCHMARK.json` and `docs/BENCHMARK.md`. Results:

| | Baseline | Optimised |
|---|---|---|
| Verdict accuracy | 50.9% (28/55) | 100.0% (55/55) |
| Errors escaped | 27 | 0 |
| Auto-approve precision | 37.2% | 100.0% |
| Approved spend (cost cases) | $2.48114 | $0.00376 (99.8% less) |
| Latency p95 (per case, mock) | 0.086 ms | 0.203 ms |

"Errors escaped" here means auto-approved cases whose expected
verdict is not auto_approve: 10 wrong extractions, 5 correct-but-
ambiguous extractions, and 12 cost records approved on trust. The
LLM-mode projection ($0.027 for the 41 extractions) is an estimate
(prompt chars / 4 in, 150 out, haiku prices) and is identical for
both paths — the gates run after extraction, so they save errors,
not calls. `docs/FAILURE_ANALYSIS.md` breaks down the baseline's
failure modes and the five things the optimised path still cannot
catch.

## Phase 5 — store, review queue, API, dashboard (done)

```
store.py           SQLite at data/extracteval.db (EXTRACTEVAL_DATABASE_PATH
                   overrides). Tables: eval_runs, eval_rows, review_items.
                   Every operation opens its own connection (uvicorn
                   threads; a shared connection fails live).
api/main.py        POST /runs (runs the pipeline, saves, 201),
                   GET /runs, GET /runs/{id}, GET /review (?status=),
                   POST /review/{id}/decide (approve → row becomes
                   auto_approve; reject → reject; second decision → 409),
                   GET /dashboard (server-rendered HTML with
                   Approve/Reject buttons), GET /health.
cli.py             extracteval serve [--host] [--port] (default
                   127.0.0.1:8000; `make serve` is the same).
```

Live smoke test (2026-11-29, port 8125): POST /runs → 201 with
15 cases at exact_match 0.8667; the review queue held inv_15;
approve → 200, second decide → 409, the row became auto_approve,
the queue emptied, /dashboard → 200, unknown run/task → 404.
The smoke test also caught a real bug: the first store shared one
SQLite connection across uvicorn threads and failed live, while
TestClient passed — fixed by per-operation connections (ADR-010).

All five phases are complete. The legacy v0.1.0 CLI (`run`,
`compare`, `try`) and Streamlit app are unchanged.

## Decisions

See `docs/DECISIONS.md` (ADRs 001–005).
