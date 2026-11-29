"""Phase 5: the FastAPI routes, against a temporary store."""

import pytest
from fastapi.testclient import TestClient

from extracteval.api.main import create_app


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(db_path=tmp_path / "api.db"))


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_create_run_and_list(client):
    r = client.post("/runs", json={"task": "invoices"})
    assert r.status_code == 201
    body = r.json()
    assert body["task"] == "invoices"
    assert body["metrics"]["n_cases"] == 15
    assert body["status"] == "needs_human_review"
    runs = client.get("/runs").json()
    assert len(runs) == 1 and runs[0]["run_id"] == body["run_id"]
    full = client.get(f"/runs/{body['run_id']}").json()
    assert len(full["rows"]) == 15


def test_get_run_missing_is_404(client):
    assert client.get("/runs/nope").status_code == 404


def test_create_run_unknown_task_is_404(client):
    assert client.post("/runs", json={"task": "nope"}).status_code == 404


def test_create_run_unknown_provider_is_400(client):
    assert client.post("/runs", json={"task": "invoices", "provider": "nope"}).status_code == 400


def test_review_flow_and_conflict(client):
    client.post("/runs", json={"task": "invoices"})
    pending = client.get("/review", params={"status": "pending"}).json()
    assert len(pending) == 1
    item_id = pending[0]["id"]
    r = client.post(f"/review/{item_id}/decide", json={"decision": "approve"})
    assert r.status_code == 200
    assert r.json()["status"] == "approve"
    assert client.get("/review", params={"status": "pending"}).json() == []
    r2 = client.post(f"/review/{item_id}/decide", json={"decision": "reject"})
    assert r2.status_code == 409


def test_review_missing_is_404(client):
    assert client.post("/review/999/decide", json={"decision": "approve"}).status_code == 404


def test_dashboard_renders(client):
    client.post("/runs", json={"task": "invoices"})
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "ExtractEval" in r.text
    assert "pending review" in r.text.lower()
    assert "inv_15" in r.text
