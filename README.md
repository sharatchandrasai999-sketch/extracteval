# 🧪 ExtractEval

[![CI](https://github.com/sharatchandrasai999-sketch/extracteval/actions/workflows/ci.yml/badge.svg)](https://github.com/sharatchandrasai999-sketch/extracteval/actions/workflows/ci.yml) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![License](https://img.shields.io/github/license/sharatchandrasai999-sketch/extracteval)

**A schema-driven framework for structured extraction *and* its evaluation.**
Define an extraction task in a YAML file — fields, types, and a labeled dataset —
and get extraction, type-aware scoring, a multi-model leaderboard, a CLI, and a
web dashboard for free. No code changes to add a new task.

```bash
extracteval run     tasks/invoices.yaml
extracteval compare tasks/invoices.yaml --providers mock,anthropic:claude-haiku-4-5-20251001
extracteval try     tasks/invoices.yaml --text "INVOICE #42 for Acme, 3 Mar 2025, $99"
```

Runs out of the box with **no API key** via an offline provider, so anyone can
clone it and see real numbers in one command.

| | |
|---|---|
| ▶️ **Live demo** | [sharatchandrasai999-sketch.github.io/extracteval](https://sharatchandrasai999-sketch.github.io/extracteval/) (runs this repo's real Python code in your browser) |
| 🎬 **Video** | [demo.mp4](demo.mp4), a real terminal run with the mock provider |
| 💻 **Code** | this repo, `src/extracteval/` |
| 📏 **Proof** | `docs/ARCHITECTURE.md`, `docs/DECISIONS.md` |

| Production benchmark | Baseline | ExtractEval |
|---|---|---|
| Accuracy | 50.9% | **100%** |
| Errors escaped to auto-approval | 27 | **0** |
| Approved spend | $2.48114 | **$0.00376** |
| Tests | | **90 passing** |

> **Production rebuild complete** (Nov 2026): all five phases done.
> Baseline 50.9% accuracy with 27 errors escaped vs the optimised
> pipeline at 100% with 0 escaped; approved spend $2.48114 down to
> $0.00376. The typed pipeline runs six gates before any
> auto-approval, results persist to SQLite, a human review queue
> decides the rest, and the API + dashboard serve it all
> (`extracteval serve`, then open `/dashboard`). All v0.1.0 behavior
> is preserved; see `docs/ARCHITECTURE.md` and `docs/DECISIONS.md`.

![ExtractEval scoring 15 invoice cases with supervisor routing](extracteval_demo.png)

## Demo

A real terminal run with the mock provider, no API key:

![ExtractEval demo video](demo.mp4)

Or try it live in your browser, no install: [ExtractEval live demo](https://sharatchandrasai999-sketch.github.io/extracteval/)


---

## The idea

Almost everyone can prompt an LLM to extract data. Almost nobody ships the part
that matters in production: a way to **measure** whether a prompt or model change
actually helped. ExtractEval makes the evaluation the first-class object.

The clever bit is the **decoupling**. A *task* (what to extract) is pure config.
A *provider* (how to extract — LLM, regex baseline, future fine-tuned model) is a
swappable function. The scorer reads field *types* from the schema and compares
accordingly. So the same harness evaluates invoices today and resumes tomorrow,
and ranks any set of models on accuracy, cost, and latency.

```mermaid
flowchart LR
    T[tasks/*.yaml] --> S[Schema<br/>typed fields + rules]
    G[data/*.jsonl<br/>gold labels] --> R[Runner]
    P[Providers<br/>mock / anthropic / your model] --> R
    S --> R
    R --> SC[Type-aware scorer]
    SC --> M[Per-field accuracy,<br/>cost, latency, leaderboard]
    R --> SV{Supervisor<br/>confidence + rules}
    SV -- confident + valid --> A[auto_approve]
    SV -- unsure --> RV[review by a person]
    SV -- rule broken --> RJ[reject]
```

| Step | What happens |
|---|---|
| 1. Define | a YAML task names the fields, their types and validation rules |
| 2. Extract | any provider (offline mock, Anthropic, your own) fills the schema |
| 3. Score | type-aware comparison: numbers numerically, dates normalized, strings case-folded |
| 4. Supervise | confidence score plus rules decide `auto_approve`, `review` or `reject` |
| 5. Compare | `compare` ranks providers on accuracy, cost and latency |

## What you get

- **Config-driven tasks** — add a new extraction problem with a YAML file, zero code.
- **Type-aware scoring** — numbers compared numerically (`$1,299.99 == 1299.990`),
  dates normalized, enums and strings case-folded. Measures meaning, not formatting.
- **Per-field accuracy** — see exactly which fields are weak, not one blurry number.
- **Multi-model leaderboard** — `compare` ranks providers/models by accuracy, cost, latency.
- **The supervisor layer** (see below) — per-result confidence, human-in-the-loop
  routing, and a validation rules engine.
- **CLI + web dashboard + tests + CI** — it behaves like a real tool, not a notebook.

## The supervisor layer — why you still need this even with great AI

An LLM extracts, but it won't tell you whether to trust *this particular result*,
and it doesn't know *your* business rules. Those gaps don't shrink as AI improves —
they grow as you hand AI more volume. ExtractEval fills them:

- **Per-result confidence + routing.** Every extraction gets a confidence score and
  a decision: `auto_approve`, `review`, or `reject`. Safe by default — when unsure,
  it routes to a human instead of guessing. This is what lets you process thousands
  of documents unattended: auto-accept the confident ones, send only the risky ones
  to a person. The headline metric is **auto-approve accuracy** — how correct the
  auto-approved slice actually is — plus **errors escaped**, which should stay at 0.
- **Validation rules engine.** Declare business logic per field in YAML
  (`rules: [required, non_negative, not_future, in_choices, unique]`). This catches
  results that are "perfectly extracted but obviously wrong" — a negative total, a
  future date, a duplicate invoice number. The model doesn't know these rules; the
  engine does, and a violation blocks auto-approval.

On the bundled messy demo set, the three invoices the baseline gets wrong are exactly
the three the supervisor flags — so the auto-approved batch comes out **100% correct
with zero errors escaped**. That's the whole pitch: the AI is the worker, this is the
supervisor, and more workers need more supervision, not less.

## Quickstart

```bash
pip install -e ".[dev,app]"     # or: make install
make test                       # 90 passing tests
extracteval run tasks/invoices.yaml
streamlit run src/extracteval/app.py
```

Use a real model:

```bash
export ANTHROPIC_API_KEY=sk-...
extracteval run tasks/invoices.yaml --provider anthropic
extracteval compare tasks/invoices.yaml --providers mock,anthropic:claude-haiku-4-5-20251001
```

## Add your own task (the whole point)

The bundled `contracts` task is a worked example — here's how it's defined.

1. Drop a JSONL of `{"id", "text", "expected": {...}}` into `data/`.
2. Write a YAML task pointing at it (fields can carry validation rules):

```yaml
name: contracts
description: Pull key terms from messy contract clauses.
data: data/contracts.jsonl
fields:
  - name: party_a
    type: string
    rules: [required]
  - name: effective_date
    type: date
    rules: [required, not_future]
  - name: value
    type: number
    rules: [required, non_negative]
  - name: governing_law
    type: enum
    choices: [US, UK, EU]
    rules: [required, in_choices]
```

3. `extracteval run tasks/contracts.yaml`. Done — extraction, scoring, validation,
   confidence routing, report, and dashboard, all with no code changes.

## Project layout

```
extracteval/
├── pyproject.toml            # installable package + `extracteval` CLI
├── tasks/                    # YAML task definitions (invoices, resumes, contracts, ...)
├── data/                     # labeled gold datasets (JSONL)
├── src/extracteval/
│   ├── schema.py             # YAML -> typed schema (fields carry validation rules)
│   ├── extract.py            # providers: anthropic + offline mock/heuristic
│   ├── score.py              # type-aware per-field scoring
│   ├── validate.py           # validation rules engine (required, unique, ...)
│   ├── confidence.py         # per-result confidence + auto-approve/review routing
│   ├── runner.py             # run eval + multi-model compare
│   ├── report.py             # terminal tables + leaderboards + routing summary
│   ├── cli.py                # run / compare / try
│   └── app.py                # Streamlit dashboard
├── tests/                    # pytest (CLI, confidence, schema, scoring, validation)
└── .github/workflows/ci.yml  # tests + CLI smoke test on every push
```

## Honest notes on the offline provider

With no API key, the `mock` provider uses a real regex baseline for the invoices
task, and a deterministic "noisy oracle" stub for tasks without one (it perturbs
the gold answer so the harness still shows realistic sub-100% scores). It exists
so the repo is runnable and the harness is demonstrable without spend — the real
target is plugging in `--provider anthropic` (or your own model) and watching the
numbers move.

## Roadmap

- LLM-as-judge scoring for fuzzy fields (name variants, paraphrases).
- A CI gate that fails a PR if exact-match regresses past a threshold.
- More providers (OpenAI, local models) behind the same interface.
- HTML report export for sharing eval runs.

## License

MIT — see [LICENSE](LICENSE).

## About

**ExtractEval** is an open-source framework for schema-driven extraction and its evaluation. It's built and maintained by [Sharat Chandra Sai Boddu](https://github.com/sharatchandrasai999-sketch), an AI engineer with a master's in Artificial Intelligence who works on the practical side of LLMs: cost, evaluation, and the guardrails that make models shippable.

- Portfolio: [sharatchandrasai999-sketch.github.io](https://sharatchandrasai999-sketch.github.io)
- Email: sharatchandrasai999@gmail.com
- Found a bug or have a feature in mind? Open an issue — everything gets read.














