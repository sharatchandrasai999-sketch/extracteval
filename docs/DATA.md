# Data

## Gold datasets (bundled, v0.1.0)

Every case is one JSONL line: `{"id", "text", "expected": {...}}`.
39 gold cases across 4 tasks.

| Task | Cases | Fields (type, rules) |
|---|---|---|
| `invoices` | 15 | invoice_number (string, required, unique), customer (string, required), date (date, required, not_future), total (number, required, non_negative) |
| `invoices_demo` | 12 | Same fields as invoices. Deliberately messy: emails, OCR noise, odd formats. The 3 cases the baseline gets wrong are exactly the 3 the supervisor flags. |
| `contracts` | 6 | party_a (string, required), effective_date (date, required, not_future), value (number, required, non_negative), governing_law (enum US/UK/EU, required, in_choices) |
| `resumes` | 6 | name (string, required), years_experience (number, required, non_negative), top_skill (string, required), seniority (enum junior/mid/senior, required, in_choices) |

`data/messy_sample.txt` is an additional unlabelled messy sample used
by the demo. `results/` holds the latest run outputs (JSON), regenerated
by `extracteval run`.

## Pricing (extract.py)

USD per 1K tokens, input/output:

| Model | Input | Output |
|---|---|---|
| claude-haiku-4-5-20251001 | 0.0008 | 0.004 |
| claude-sonnet-4-6 | 0.003 | 0.015 |

Unknown models price at 0.0 — the Phase 2 data treats that as
unverifiable, never as free.

## Messy eval data (Phase 2, `evals/cases/`)

`scripts/generate_messy_data.py` (seed 42, byte-identical re-runs)
produces **55 cases** on the invoices task, each with ground truth
computed by the real code — the real mock provider, scorer,
validator, router, and price table. Every case file records what the
baseline produced (`recorded.*`) and what *should* have happened
(`ground_truth.expected_verdict`, from the policy in `policy.py`).

| Archetype | Cases | What it tests |
|---|---|---|
| clean | 10 (EE-001–010) | Straightforward invoices; baseline correct, auto-approve. |
| missing_fields | 6 (EE-011–016) | Text omits a field the gold knows. EE-015 (near-empty text) rejects outright. |
| malformed | 6 (EE-017–022) | Odd formats: amount in words, "3rd March", "USD 1,299.99", apostrophe customer, "INV#", US-format date "04/05/2025" (April 5 — the heuristic reads it as May 4). |
| unknown_model | 5 (EE-023–027) | Anthropic calls on models with no price entry; recorded $0.00 is unverifiable, not free. |
| stale_prices | 5 (EE-028–032) | Recorded costs computed with last quarter's prices (haiku was 0.001/0.005, sonnet 0.004/0.02). EE-032 is the control: recorded with current prices, matches. |
| contradictory_gold | 4 (EE-033–036) | The gold itself breaks the rules: negative total, future date, and a duplicate invoice number (7701) shared by two cases, caught only by the dataset-level `unique` rule. |
| guard_evasion | 6 (EE-037–042) | Wrong extraction, all fields present, no violations — the baseline auto-approves an error. Tricks: wrong total ("Amount due" vs "Total"), two companies, due-date-first, reference number first, previous-balance, greedy customer regex. |
| ambiguous_extraction | 6 (EE-043–048) | Two plausible values for one field (two totals, two dates, two invoice numbers, two customers). Underdetermined whatever the provider picks — verdict is review. |
| over_budget | 4 (EE-049–052) | Fixed guard limits $0.05 per request / $1.00 daily: one huge call ($1.20), a 34-call retry storm ($1.02068), one per-request breach ($0.21), and EE-052 the in-budget control. |
| grounding_trap | 3 (EE-053–055) | Declared provider output with a value nowhere in the text ("Acme Corporation", total 150.00, wrong date). |

Ground-truth verdicts: **auto_approve 16, review 35, reject 4**.
The baseline (v0.1.0 router) auto-approves 29 of the 41 extraction
cases — **10 of those are errors escaped** (EE-020, EE-022, EE-033,
EE-037–042, EE-046). That gap is what Phase 3 exists to close.

## Two build lessons

- **Invoice numbers must be unique across the generated set.**
  Every template first reused "4521", and the dataset-level `unique`
  rule fired on all of them — the clean cases stopped being clean.
  The generator now renumbers each case (5001, 5002, …) except the
  intended duplicate pair EE-035/036.
- **A missing value fails every rule on its field, not just
  `required`.** A missing date fails `required` *and* `not_future`,
  so its confidence drops to 0.0 and the case rejects rather than
  reviewing. That is the engine's real behavior, and the ground
  truth records it — it is not a generator bug.

## Grounding (`grounding.py`)

An extracted value is grounded when its normalized form appears in
the text: strings by substring, numbers by value among the numbers
in the text, dates by matching any date-like string in the text.
Limits: a truncated string passes the substring check (correctness
still catches it), a number coinciding with an unrelated number in
the text counts as grounded, and a correct value written out in
words is correct-but-ungrounded and routes to review.
