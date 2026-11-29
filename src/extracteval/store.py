"""SQLite store + human review queue (Phase 5).

Three tables: `eval_runs` (one row per pipeline run, metrics as
JSON), `eval_rows` (one row per case, predicted/expected/scores as
JSON), and `review_items` (one row per case that routed to review).

Review semantics: approving an item accepts the extraction — the
row's decision becomes auto_approve. Rejecting it marks the
extraction wrong — the row's decision becomes reject. A second
decision on the same item is a conflict (AlreadyDecidedError, the
API maps it to 409). Queueing the same (run, case) twice returns
the existing item.

Threading: uvicorn serves requests on worker threads, and a
sqlite3 connection may only be used on the thread that created it.
So every operation opens its own short-lived connection instead of
sharing one.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import AlreadyDecidedError, NotFoundError
from .models import EvalRunResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_runs (
    run_id TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    status TEXT NOT NULL,
    metrics_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS eval_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES eval_runs(run_id),
    case_id TEXT NOT NULL,
    predicted_json TEXT NOT NULL,
    expected_json TEXT NOT NULL,
    scores_json TEXT NOT NULL,
    violations_json TEXT NOT NULL,
    confidence REAL NOT NULL,
    decision TEXT NOT NULL,
    cost_usd TEXT NOT NULL,
    latency_s REAL NOT NULL,
    gate_reasons_json TEXT NOT NULL,
    UNIQUE (run_id, case_id)
);
CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES eval_runs(run_id),
    case_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    UNIQUE (run_id, case_id)
);
"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def close(self) -> None:
        """No persistent connection to close; kept for callers that
        hold a Store for the life of a test or a request."""

    # -- runs -----------------------------------------------------------
    def save_run(self, result: EvalRunResult) -> str:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO eval_runs (run_id, task, provider, model,"
                " timestamp, status, metrics_json)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    result.run_id,
                    result.task,
                    result.provider,
                    result.model,
                    result.timestamp.isoformat(timespec="seconds"),
                    result.status,
                    result.metrics.model_dump_json(),
                ),
            )
            for row in result.rows:
                conn.execute(
                    "INSERT INTO eval_rows (run_id, case_id, predicted_json,"
                    " expected_json, scores_json, violations_json,"
                    " confidence, decision, cost_usd, latency_s,"
                    " gate_reasons_json)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        result.run_id,
                        row.case_id,
                        json.dumps(row.predicted),
                        json.dumps(row.expected),
                        json.dumps(row.scores),
                        json.dumps(row.violations),
                        row.confidence,
                        row.decision,
                        str(row.cost_usd),
                        row.latency_s,
                        json.dumps(row.gate_reasons),
                    ),
                )
                if row.decision == "review":
                    reason = "; ".join(row.gate_reasons + row.violations) or "routed to review"
                    self._queue_review(conn, result.run_id, row.case_id, reason)
        return result.run_id

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            cur = conn.execute(
                "SELECT run_id, task, provider, model, timestamp, status"
                " FROM eval_runs ORDER BY timestamp DESC LIMIT ?",
                (limit,),
            )
            return [dict(r) for r in cur.fetchall()]

    def get_run(self, run_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            cur = conn.execute("SELECT * FROM eval_runs WHERE run_id = ?", (run_id,))
            run = cur.fetchone()
            if run is None:
                raise NotFoundError(f"no run with id '{run_id}'")
            rows = conn.execute(
                "SELECT * FROM eval_rows WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
            return {
                "run_id": run["run_id"],
                "task": run["task"],
                "provider": run["provider"],
                "model": run["model"],
                "timestamp": run["timestamp"],
                "status": run["status"],
                "metrics": json.loads(run["metrics_json"]),
                "rows": [
                    {
                        "case_id": r["case_id"],
                        "predicted": json.loads(r["predicted_json"]),
                        "expected": json.loads(r["expected_json"]),
                        "scores": json.loads(r["scores_json"]),
                        "violations": json.loads(r["violations_json"]),
                        "confidence": r["confidence"],
                        "decision": r["decision"],
                        "cost_usd": r["cost_usd"],
                        "latency_s": r["latency_s"],
                        "gate_reasons": json.loads(r["gate_reasons_json"]),
                    }
                    for r in rows
                ],
            }

    # -- review queue -----------------------------------------------------
    def _queue_review(
        self, conn: sqlite3.Connection, run_id: str, case_id: str, reason: str
    ) -> int:
        conn.execute(
            "INSERT OR IGNORE INTO review_items"
            " (run_id, case_id, reason, created_at) VALUES (?, ?, ?, ?)",
            (run_id, case_id, reason, _now()),
        )
        cur = conn.execute(
            "SELECT id FROM review_items WHERE run_id = ? AND case_id = ?", (run_id, case_id)
        )
        return int(cur.fetchone()["id"])

    def queue_review(self, run_id: str, case_id: str, reason: str) -> int:
        with self._connect() as conn:
            return self._queue_review(conn, run_id, case_id, reason)

    def list_review(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status is None:
                cur = conn.execute("SELECT * FROM review_items ORDER BY created_at DESC")
            else:
                cur = conn.execute(
                    "SELECT * FROM review_items WHERE status = ? ORDER BY created_at DESC",
                    (status,),
                )
            return [dict(r) for r in cur.fetchall()]

    def decide_review(self, item_id: int, decision: str) -> dict[str, Any]:
        if decision not in ("approve", "reject"):
            raise ValueError("decision must be 'approve' or 'reject'")
        with self._connect() as conn:
            cur = conn.execute("SELECT * FROM review_items WHERE id = ?", (item_id,))
            item = cur.fetchone()
            if item is None:
                raise NotFoundError(f"no review item with id {item_id}")
            if item["status"] != "pending":
                raise AlreadyDecidedError(
                    f"review item {item_id} already decided: {item['status']}"
                )
            new_decision = "auto_approve" if decision == "approve" else "reject"
            conn.execute(
                "UPDATE review_items SET status = ?, decided_at = ? WHERE id = ?",
                (decision, _now(), item_id),
            )
            conn.execute(
                "UPDATE eval_rows SET decision = ? WHERE run_id = ? AND case_id = ?",
                (new_decision, item["run_id"], item["case_id"]),
            )
            return self._get_review_item(conn, item_id)

    def _get_review_item(self, conn: sqlite3.Connection, item_id: int) -> dict[str, Any]:
        cur = conn.execute("SELECT * FROM review_items WHERE id = ?", (item_id,))
        item = cur.fetchone()
        if item is None:
            raise NotFoundError(f"no review item with id {item_id}")
        return dict(item)

    def get_review_item(self, item_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            return self._get_review_item(conn, item_id)

    # -- aggregates -------------------------------------------------------
    def counts(self) -> dict[str, int]:
        with self._connect() as conn:
            runs = conn.execute("SELECT COUNT(*) FROM eval_runs").fetchone()[0]
            pending = conn.execute(
                "SELECT COUNT(*) FROM review_items WHERE status = 'pending'"
            ).fetchone()[0]
            return {"runs": int(runs), "pending_reviews": int(pending)}
