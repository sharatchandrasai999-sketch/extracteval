# Changelog

## Unreleased (2026-11-29) — production rebuild, Phase 1

- Typed Pydantic v2 boundary schemas (`models/`): FieldDef, TaskSchema,
  ExtractionResult, EvalRunMetrics, EvalRunResult, LeaderboardEntry.
  Money is Decimal at the typed boundary.
- Explicit eval-run state machine (`state_machine.py`): RECEIVED →
  LOADING → EXTRACTING → SCORING → VALIDATING → ROUTING → RECORDED →
  CLOSED, with BLOCKED and NEEDS_HUMAN_REVIEW first-class and a full
  audit trail. Illegal transitions raise.
- Deterministic verification (`verification/`): recomputes score math,
  aggregate math, routing math, cost-total math, and validation math
  from the raw inputs. Verified against the real runner: 33 checks pass
  on the bundled invoices run. Per-call cost verification is out of
  scope until token counts flow through the provider interface (Phase 3).
- Structured telemetry (`telemetry.py`): structlog JSON logs +
  LatencyTracker (p50/p95). Settings (`config.py`, EXTRACTEVAL_ prefix).
  Typed errors (`errors.py`).
- FastAPI skeleton (`api/`): `/health` only for now; routes land in
  Phase 5. Dockerfile + docker-compose (port 8000).
- ruff + mypy strict (new modules); legacy modules stay lenient until
  the Phase 3 typed runner. 43 tests passing (24 legacy + 19 new).

## Unreleased (2026-11-29) — production rebuild, Phase 2

- Deterministic messy-data generator (`scripts/generate_messy_data.py`,
  seed 42): 55 cases in `evals/cases/` (40 standard + 15 adversarial)
  with ground truth computed by the real code. Verdicts: auto_approve
  16, review 35, reject 4. The baseline auto-approves 29 of 41
  extraction cases — 10 are errors escaped (EE-020, EE-022, EE-033,
  EE-037–042, EE-046).
- Grounding checks (`grounding.py`): is an extracted value actually
  in the source text (substring for strings, value match for numbers,
  any date-like string for dates). Verdict policy (`policy.py`): the
  standard the router is measured against; fixed guard limits $0.05
  per request / $1.00 daily.
- Cross-check test: every label in every case file re-derived with
  the real modules — 0 mismatches. Determinism test: two generations
  are byte-identical. 53 tests passing (24 legacy + 29 new).

## Unreleased (2026-11-29) — production rebuild, Phase 3

- Typed pipeline (`pipeline.py`): `Pipeline.run()` (live eval) and
  `evaluate_cases()` / `evaluate_cost_case()` (the Phase 2 recorded
  set), driven by the state machine with a full audit trail. Six
  gates before any auto-approval: cost verification from token
  counts, budget guard ($0.05/request, $1.00/day), grounding,
  ambiguity, fragments, sign mismatch. Any gate failing routes the
  case to review; a reject stays a reject.
- Ambiguity detection (`ambiguity.py`): field-specific candidates;
  total-labeled amounts only (line items, shipping, tax, subtotals
  are not total candidates); format-ambiguous dates (day and month
  both ≤12 and different, unless the format is declared); extracted
  amount not among the total-labeled amounts.
- Typed providers (`providers.py`): `ProviderCall` with token counts;
  mock spends $0 by construction, anthropic returns real usage.
- Verification extended: `check_cost_call`, `check_budget`,
  thresholds threaded through `check_routing_math` / `verify_run`.
- `extracteval verify <task>` CLI: runs the pipeline, prints the
  review queue, exits 1 only on verification failure.
- On the 55 Phase 2 cases the pipeline matches ground truth **55/55**
  (all 10 baseline escapes caught, all 16 auto-approvals kept,
  0 errors escaped). On the bundled invoices task it agrees with the
  legacy runner (exact_match 0.8667). EE-043 and EE-047 rewritten to
  be genuinely ambiguous. 71 tests passing (24 legacy + 47 new).

## Unreleased (2026-11-29) — production rebuild, Phase 4

- Benchmark (`benchmark.py`, `evals/run_benchmark.py`): baseline vs
  optimised on the 55 Phase 2 cases, with latency (p50/p95) and
  cost. **Baseline 50.9% accuracy, 27 errors escaped, 37.2%
  auto-approve precision vs optimised 100%, 0 escaped, 100%.**
  Approved spend on the cost cases: $2.48114 vs $0.00376 (**99.8%
  less**). Latency p95: 0.086 ms vs 0.203 ms — the gates cost
  ~0.12 ms per case (timing varies run to run; both stay well under
  a millisecond). LLM-mode projection ($0.027 for 41 extractions)
  is a labelled estimate, identical for both paths.
- `docs/BENCHMARK.md` + `docs/BENCHMARK.json` (generated) and
  `docs/FAILURE_ANALYSIS.md` (baseline failure modes by archetype;
  five honest limits of the optimised path). 74 tests passing
  (24 legacy + 50 new).

## Unreleased (2026-11-29) — production rebuild, Phase 5

- SQLite store (`store.py`): `eval_runs`, `eval_rows`,
  `review_items` at `data/extracteval.db`. Every operation opens
  its own connection (a shared connection fails on uvicorn worker
  threads — caught by the live smoke test, not by TestClient).
- Human review queue: approve accepts the extraction (row becomes
  auto_approve), reject marks it wrong; a second decision is a 409.
- FastAPI: POST /runs, GET /runs, GET /runs/{id}, GET /review,
  POST /review/{id}/decide, GET /dashboard (Approve/Reject
  buttons), GET /health. `extracteval serve` (default port 8000).
- Live smoke test passed on port 8125: run created (15 cases,
  exact_match 0.8667), inv_15 queued, approved, second decide 409,
  queue emptied, dashboard 200, unknown run/task 404.
- 90 tests passing (24 legacy + 66 new). All five phases complete.

## Unreleased (2026-11-01)

- `not_future` now parses "3 Mar 2025", "March 3, 2025", and "03/03/2025" as well as ISO dates; unparseable values still fail the rule.
- `extracteval compare` validates all `--providers` names up front and exits 2 with a clear error naming the bad provider, instead of running evals and then dying with a traceback and no leaderboard.

- Added a trusted-publishing workflow (`.github/workflows/publish.yml`) for PyPI — no API token stored in the repo.

- Fixed tests so they pass from any working directory (task path is now built from the test file, not from the current folder). 24 tests passing from any folder.
- Added CONTRIBUTING.md and a bug-report template.
- Added a demo video (`demo.mp4`): a real terminal run of `extracteval run tasks/invoices.yaml` with the mock provider, no API key.
- Added a link to the live browser demo on the portfolio site.

## 0.1.0 — 2026-09-30

- Restored the leaderboard print in `extracteval compare`, with a regression test.
- Added `--version` to the CLI.
- Test suite: 19 tests passing.

## Earlier

- Schema-driven extraction tasks in YAML, type-aware scoring, multi-model leaderboard, supervisor routing, CLI and dashboard.
- No releases were tagged before 0.1.0, so earlier changes are not listed by date here.
