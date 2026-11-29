# Architecture Decision Records

## ADR-001 — Typed Pydantic schemas as the boundary, legacy dicts untouched

**Context.** The v0.1.0 code passes plain dicts between extract,
score, validate, confidence, and the runner. Rewriting those modules
to Pydantic in one pass risks changing what the 24 existing tests
prove.

**Decision.** Add `models/schemas.py` as a *parallel* typed boundary
with the same field names and meanings. The legacy modules keep
working on dicts; the Phase 3 typed runner is checked against these
schemas. Conversion between dict and schema happens at the layer
boundary, never inside the scoring or validation logic.

**Consequence.** Two representations of the same row exist until
Phase 3 lands. The schemas are the source of truth for what a row
*is*; the dicts are the source of truth for what the code *does*.

## ADR-002 — Decimal money at the typed boundary, floats inside providers

**Context.** Provider costs are floats (`_estimate_cost` returns a
float; the mock returns `0.0`). Float money accumulates rounding
error across a leaderboard.

**Decision.** Every typed schema stores money as `Decimal`. Floats
are converted at the boundary with `Decimal(str(value))` — never
`Decimal(value)`, which would bake the float's binary error into the
Decimal. The runner keeps floats until Phase 3; verification sums
row costs as Decimals and compares against the reported total
rounded to 6 decimals, matching the runner's own rounding.

**Consequence.** The typed layer is exact; the legacy layer is
unchanged. The boundary is the only place the two meet.

## ADR-003 — Verification recomputes, it does not re-trust

**Context.** The harness reports scores, aggregates, routing
decisions, and costs. A bug in the runner — or a hand-edited
`results/` file — would be reported as fact.

**Decision.** `verification/` recomputes each reported number from
the raw inputs with the same pure functions (`score_one`,
`aggregate`, `score_confidence` + `route`, `validate_row` +
`run_dataset_rules`, Decimal cost sums) and compares. A check fails
when the recomputation disagrees, and the failure message names the
discrepancy. Verification is pure: no I/O, no provider calls.

**Consequence.** Verification can only catch what it recomputes.
Per-call cost against the price table is out of scope until token
counts flow through the provider interface (Phase 3).

## ADR-004 — The run state machine is explicit, review is not failure

**Context.** An eval run has stages (load, extract, score, validate,
route, record) and a run that fails halfway must say where it
stopped. Separately, a run whose cases route to review is a *normal*
outcome, not an error.

**Decision.** `EvalRunStateMachine` has one legal path
RECEIVED → LOADING → EXTRACTING → SCORING → VALIDATING → ROUTING →
RECORDED → CLOSED, with BLOCKED reachable from any stage and
NEEDS_HUMAN_REVIEW reachable from ROUTING. Illegal transitions
raise. Review flags are recorded per case (`flag_review`); the run
still completes and closes.

**Consequence.** Any future runner, API, or store can read the audit
trail and know exactly where a run is and why it stopped there.

## ADR-005 — Settings from the environment, thresholds keep legacy defaults

**Context.** Thresholds (0.90 / 0.20), the default provider, and the
results directory are hard-coded across `confidence.py`, `cli.py`,
and `runner.py`.

**Decision.** `config.py` (pydantic-settings, `EXTRACTEVAL_` prefix)
holds the tunables for the *new* layer, with the legacy values as
defaults. Legacy modules keep their constants until Phase 3 threads
settings through — changing them in two places at once is how a
default silently drifts.

**Consequence.** One source of truth for new code; the old constants
stay authoritative for old code until the typed runner replaces it.

## ADR-006 — Ambiguity routes to review, and "ambiguous" means the text does not settle it

**Context.** The Phase 2 guard-evasion cases are wrong extractions
with all fields present and no violations: nothing in the legacy
router can see them. The naive fix — review whenever the text
contains several numbers — over-fires: a normal invoice has line
items, shipping, and tax alongside its total.

**Decision.** A field is ambiguous only when the text does not
settle it: more than one distinct *candidate* for the field, where
candidates are field-specific (total-labeled amounts only — an
amount after total/amount/due/balance/payable/owe/outstanding/grand;
all dates; all invoice references; all company names), plus a
numeric date whose day and month are both ≤12 and differ (unless
the text declares DD/MM or MM/DD), plus an extracted amount that is
not among the total-labeled amounts. Two cases in the Phase 2 set
were rewritten to meet this bar (EE-043, EE-047) rather than
lowering the bar to meet them.

**Consequence.** On the bundled invoices task the gates add no false
reviews; on the 55 messy cases they catch every guard-evasion and
ambiguous extraction. A text with two total labels that agree is not
ambiguous, even if it also mentions a tax.

## ADR-007 — Cost is unverifiable unless token counts prove it

**Context.** A recorded cost of $0.00 on an unknown model is a lie
the legacy code cannot see: unknown models price at 0.0.

**Decision.** Typed providers return token counts when the provider
reports them (`ProviderCall`). `check_cost_call` recomputes the cost
from the tokens and the live price table. Unknown model or missing
tokens = verification failure, never a free pass. The mock is the
one exception: it spends nothing by construction, so its cost must
be exactly $0.00 and needs no tokens.

**Consequence.** Stale prices (recorded with last quarter's rates)
and unknown models both route to review. A provider that stops
reporting usage fails closed.

## ADR-008 — The pipeline verifies its own base decisions, not the gates'

**Context.** Verification recomputes what the router said. The
pipeline's gates can override a base auto-approve to review, so
verifying the final decision against `route()` would fail on every
gated case.

**Decision.** Each row keeps `base_decision` (what `route()` said)
and `decision` (after the gates). Verification runs on base rows;
the typed result carries the final decisions and its metrics are
computed from them. A verification failure still blocks the run.

**Consequence.** Verification stays a check on arithmetic, not on
policy. The gates are policy, tested directly against the 55-case
ground truth.

## ADR-009 — Review decisions are terminal, and approve means accept the extraction

**Context.** A case routed to review needs a human verdict, and the
verdict has to mean something concrete for the stored row.

**Decision.** Approve accepts the extraction: the row's decision
becomes auto_approve. Reject marks it wrong: the row's decision
becomes reject. The item records its status and decision time.
Deciding an already-decided item is a conflict (409), not a silent
overwrite — a second human cannot quietly reverse the first.

**Consequence.** The review queue is a record, not a suggestion box.
The dashboard's Approve/Reject buttons are the only way to move an
item out of pending.

## ADR-010 — One SQLite file, three tables, JSON for the row payloads

**Context.** Runs, rows, and review items need persistence, but the
project does not need a database server.

**Decision.** `data/extracteval.db` (configurable via
`EXTRACTEVAL_DATABASE_PATH`) holds `eval_runs`, `eval_rows`, and
`review_items`. Predicted/expected/scores/violations/gate reasons
are stored as JSON text — they are already dicts, and querying
inside them is not a requirement. Every store operation opens its
own short-lived connection: uvicorn serves requests on worker
threads, and a sqlite3 connection may only be used on the thread
that created it (a shared connection fails live with
ProgrammingError even though TestClient passes).

**Consequence.** The store is a file the user can copy, inspect
with the sqlite3 CLI, or delete to reset. No migrations yet; the
schema is created with IF NOT EXISTS.
