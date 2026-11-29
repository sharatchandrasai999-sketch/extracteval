"""Phase 1: eval-run state machine."""

import pytest

from extracteval.errors import InvalidTransitionError
from extracteval.state_machine import EvalRunStateMachine, RunState


def _drive_to_routing(sm):
    for s in (
        RunState.LOADING,
        RunState.EXTRACTING,
        RunState.SCORING,
        RunState.VALIDATING,
        RunState.ROUTING,
    ):
        sm.transition(s)


def test_happy_path_closes():
    sm = EvalRunStateMachine("run-1")
    _drive_to_routing(sm)
    sm.transition(RunState.RECORDED)
    sm.transition(RunState.CLOSED)
    assert sm.state == RunState.CLOSED
    assert sm.is_terminal
    assert sm.audit_trail[0] == "run-1: RECEIVED"
    assert sm.audit_trail[-1] == "run-1: recorded -> closed"


def test_illegal_transition_raises():
    sm = EvalRunStateMachine("run-1")
    with pytest.raises(InvalidTransitionError):
        sm.transition(RunState.CLOSED)


def test_blocked_from_any_stage():
    sm = EvalRunStateMachine("run-1")
    sm.transition(RunState.LOADING)
    sm.transition(RunState.EXTRACTING)
    sm.transition(RunState.BLOCKED, reason="provider error")
    assert sm.is_terminal
    assert "provider error" in sm.audit_trail[-1]
    with pytest.raises(InvalidTransitionError):
        sm.transition(RunState.CLOSED)


def test_review_path_records_and_closes():
    sm = EvalRunStateMachine("run-1")
    _drive_to_routing(sm)
    sm.flag_review("inv_03")
    sm.transition(RunState.NEEDS_HUMAN_REVIEW, reason="1 case to review")
    assert sm.needs_human_review
    assert sm.review_case_ids == ["inv_03"]
    sm.transition(RunState.RECORDED)
    sm.transition(RunState.CLOSED)
    assert sm.state == RunState.CLOSED
