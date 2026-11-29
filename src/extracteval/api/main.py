"""FastAPI app (Phase 5): /health, run management, the human review
queue, and a dashboard. The factory form (create_app) is what tests
and the server use, so the app is constructible without side effects.
"""

from __future__ import annotations

import html
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from .. import __version__
from ..config import settings as default_settings
from ..errors import (
    AlreadyDecidedError,
    NotFoundError,
    UnknownProviderError,
    UnknownTaskError,
    VerificationFailedError,
)
from ..models import EvalRunResult
from ..pipeline import Pipeline
from ..schema import load_task
from ..store import Store
from ..telemetry import configure_logging, log


class RunRequest(BaseModel):
    task: str = "invoices"
    provider: str = "mock"
    model: str | None = None


class DecideRequest(BaseModel):
    decision: str


def _resolve_task(name: str) -> Path:
    """A task name ("invoices"), a relative path, or an absolute one."""
    candidate = Path(name)
    if candidate.is_file():
        return candidate
    repo_tasks = Path(__file__).parents[2] / "tasks" / f"{name}.yaml"
    if repo_tasks.is_file():
        return repo_tasks
    cwd_tasks = Path.cwd() / "tasks" / f"{name}.yaml"
    if cwd_tasks.is_file():
        return cwd_tasks
    raise UnknownTaskError(f"no task file for '{name}'")


def _dashboard_html(store: Store) -> str:
    counts = store.counts()
    runs = store.list_runs(limit=10)
    pending = store.list_review(status="pending")
    run_rows = "".join(
        f"<tr><td>{html.escape(r['run_id'])}</td>"
        f"<td>{html.escape(r['task'])}</td>"
        f"<td>{html.escape(r['provider'])}</td>"
        f"<td>{html.escape(r['timestamp'])}</td>"
        f"<td>{html.escape(r['status'])}</td></tr>"
        for r in runs
    )
    review_rows = "".join(
        f"<tr><td>{i['id']}</td>"
        f"<td>{html.escape(i['run_id'])}</td>"
        f"<td>{html.escape(i['case_id'])}</td>"
        f"<td>{html.escape(i['reason'])}</td>"
        f"<td><button onclick=\"decide({i['id']},'approve')\">Approve</button> "
        f"<button onclick=\"decide({i['id']},'reject')\">Reject</button></td></tr>"
        for i in pending
    )
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>ExtractEval dashboard</title>
<style>body{{font-family:system-ui,sans-serif;margin:2em}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;
padding:.4em .8em;text-align:left}}button{{cursor:pointer}}</style>
<script>async function decide(id, d){{
const r = await fetch('/review/'+id+'/decide', {{method:'POST',
headers:{{'Content-Type':'application/json'}}, body: JSON.stringify({{decision:d}})}});
if (r.ok) location.reload(); else alert(await r.text());}}</script>
</head><body>
<h1>ExtractEval</h1>
<p>{counts["runs"]} runs, {counts["pending_reviews"]} pending reviews.</p>
<h2>Pending review</h2>
<table><tr><th>#</th><th>Run</th><th>Case</th><th>Reason</th><th></th></tr>
{review_rows or '<tr><td colspan="5">Queue is empty.</td></tr>'}</table>
<h2>Recent runs</h2>
<table><tr><th>Run</th><th>Task</th><th>Provider</th><th>When</th><th>Status</th></tr>
{run_rows or '<tr><td colspan="5">No runs yet.</td></tr>'}</table>
</body></html>"""


def create_app(db_path: str | Path | None = None) -> FastAPI:
    configure_logging()
    app = FastAPI(title="ExtractEval API", version=__version__)
    app.state.store = Store(db_path or default_settings.database_path)

    @app.middleware("http")
    async def _log_requests(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        t0 = time.monotonic()
        response = await call_next(request)
        log.info(
            "http.request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            latency_ms=round((time.monotonic() - t0) * 1000, 2),
        )
        return response

    @app.exception_handler(NotFoundError)
    async def _not_found(request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(AlreadyDecidedError)
    async def _conflict(request: Request, exc: AlreadyDecidedError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(UnknownProviderError)
    async def _bad_provider(request: Request, exc: UnknownProviderError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(UnknownTaskError)
    async def _bad_task(request: Request, exc: UnknownTaskError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(VerificationFailedError)
    async def _verification_failed(request: Request, exc: VerificationFailedError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": str(exc)})

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "extracteval", "version": __version__}

    @app.post("/runs", status_code=201, response_model=EvalRunResult)
    def create_run(body: RunRequest) -> EvalRunResult:
        task = load_task(str(_resolve_task(body.task)))
        result = Pipeline().run(task, provider=body.provider, model=body.model)
        app.state.store.save_run(result)
        return result

    @app.get("/runs")
    def list_runs(limit: int = 20) -> list[dict[str, Any]]:
        runs: list[dict[str, Any]] = app.state.store.list_runs(limit=limit)
        return runs

    @app.get("/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, Any]:
        run: dict[str, Any] = app.state.store.get_run(run_id)
        return run

    @app.get("/review")
    def list_review(status: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = app.state.store.list_review(status=status)
        return items

    @app.post("/review/{item_id}/decide")
    def decide_review(item_id: int, body: DecideRequest) -> dict[str, Any]:
        item: dict[str, Any] = app.state.store.decide_review(item_id, body.decision)
        return item

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard() -> str:
        return _dashboard_html(app.state.store)

    return app


app = create_app()
