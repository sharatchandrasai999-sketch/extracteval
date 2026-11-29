"""Phase 5: the SQLite store and the human review queue."""

import pytest

from extracteval.errors import AlreadyDecidedError, NotFoundError
from extracteval.pipeline import Pipeline
from extracteval.schema import load_task
from extracteval.store import Store


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


@pytest.fixture()
def saved_run(store):
    task = load_task("tasks/invoices.yaml")
    result = Pipeline().run(task, "mock")
    store.save_run(result)
    return result


def test_save_and_get_run_round_trips(store, saved_run):
    got = store.get_run(saved_run.run_id)
    assert got["task"] == "invoices"
    assert got["metrics"]["n_cases"] == 15
    assert len(got["rows"]) == 15
    assert got["rows"][0]["case_id"] == "inv_01"
    assert got["rows"][0]["predicted"]["total"] == 133.0
    assert store.list_runs()[0]["run_id"] == saved_run.run_id


def test_get_run_missing_raises(store):
    with pytest.raises(NotFoundError):
        store.get_run("no-such-run")


def test_review_queue_is_populated_for_review_rows(store, saved_run):
    pending = store.list_review(status="pending")
    assert len(pending) == 1
    assert pending[0]["case_id"] == "inv_15"
    assert "customer" in pending[0]["reason"]


def test_queue_review_is_idempotent(store, saved_run):
    first = store.queue_review(saved_run.run_id, "inv_15", "again")
    pending = store.list_review(status="pending")
    assert len(pending) == 1
    assert pending[0]["id"] == first


def test_decide_approve_accepts_the_extraction(store, saved_run):
    item = store.list_review(status="pending")[0]
    decided = store.decide_review(item["id"], "approve")
    assert decided["status"] == "approve"
    run = store.get_run(saved_run.run_id)
    row = next(r for r in run["rows"] if r["case_id"] == "inv_15")
    assert row["decision"] == "auto_approve"
    assert store.list_review(status="pending") == []


def test_decide_reject_marks_the_extraction_wrong(store, saved_run):
    item = store.list_review(status="pending")[0]
    store.decide_review(item["id"], "reject")
    run = store.get_run(saved_run.run_id)
    row = next(r for r in run["rows"] if r["case_id"] == "inv_15")
    assert row["decision"] == "reject"


def test_second_decision_is_a_conflict(store, saved_run):
    item = store.list_review(status="pending")[0]
    store.decide_review(item["id"], "approve")
    with pytest.raises(AlreadyDecidedError):
        store.decide_review(item["id"], "reject")


def test_decide_missing_item_raises(store):
    with pytest.raises(NotFoundError):
        store.decide_review(999, "approve")


def test_decide_bad_decision_raises(store, saved_run):
    item = store.list_review(status="pending")[0]
    with pytest.raises(ValueError):
        store.decide_review(item["id"], "maybe")
