"""Tests for CLI input handling."""
import argparse
import json
from pathlib import Path

import pytest

from extracteval import __version__
from extracteval.cli import cmd_compare, cmd_try, main
from extracteval.runner import compare
from extracteval.schema import load_task

TASK = Path(__file__).resolve().parent.parent / "tasks" / "invoices.yaml"


def _args(text):
    return argparse.Namespace(task=str(TASK), text=text,
                              provider="mock", model=None)


def test_try_warns_on_empty_text(capsys):
    cmd_try(_args(text=""))
    assert "warning: empty --text" in capsys.readouterr().err


def test_try_warns_on_whitespace_only(capsys):
    cmd_try(_args(text="   \n"))
    assert "warning: empty --text" in capsys.readouterr().err


def test_try_quiet_on_real_text(capsys):
    cmd_try(_args(text="INVOICE #42 for Acme, 3 Mar 2025, $99"))
    captured = capsys.readouterr()
    assert "warning" not in captured.err
    out = json.loads(captured.out)
    assert set(out) == {"invoice_number", "customer", "date", "total"}


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "extracteval" in out
    assert __version__ in out


def test_compare_prints_leaderboard(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    task_path = Path(__file__).resolve().parent.parent / "tasks" / "invoices.yaml"
    cmd_compare(argparse.Namespace(task=str(task_path), providers="mock"))
    out = capsys.readouterr().out
    assert "Leaderboard" in out
    assert "invoices" in out

def test_compare_validates_providers_before_any_eval(monkeypatch):
    from extracteval import runner
    calls = []
    monkeypatch.setattr(runner, "run_eval",
                        lambda *a, **k: calls.append(1) or {"metrics": {}})
    task = load_task(TASK)
    with pytest.raises(ValueError, match="bogus"):
        compare(task, [("mock", None), ("bogus", None)])
    assert calls == []  # no eval ran - the typo is caught before any work
    monkeypatch.undo()
    board = compare(task, [("mock", None)])
    assert len(board) == 1 and board[0]["provider"] == "mock"

def test_compare_cli_rejects_unknown_provider_cleanly(capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cmd_compare(argparse.Namespace(task=str(TASK), providers="mock,bogus"))
    assert exc.value.code == 2
    assert "bogus" in capsys.readouterr().err
    assert not list(tmp_path.rglob("*leaderboard*.json"))  # nothing written
