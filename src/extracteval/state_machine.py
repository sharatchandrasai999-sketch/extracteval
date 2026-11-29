"""Explicit state machine for an eval run (Phase 1).

An eval run is not one function call; it is a sequence of stages, and
a run that fails halfway must say where it stopped. The machine makes
that explicit: every transition is recorded in the audit trail with
the run id, and an illegal transition raises instead of silently
proceeding. The runner wires this in Phase 3; until then the machine
is exercised directly by its tests.
"""

from __future__ import annotations

from enum import Enum

from .errors import InvalidTransitionError


class RunState(str, Enum):
    RECEIVED = "received"
    LOADING = "loading"
    EXTRACTING = "extracting"
    SCORING = "scoring"
    VALIDATING = "validating"
    ROUTING = "routing"
    RECORDED = "recorded"
    CLOSED = "closed"
    BLOCKED = "blocked"
    NEEDS_HUMAN_REVIEW = "needs_human_review"


# Allowed edges. CLOSED and BLOCKED are terminal. NEEDS_HUMAN_REVIEW is
# entered from ROUTING when any case routes to review, and from there the
# run is recorded and closed like any other run — review is a state of
# the run's *results*, not a failure of the run itself.
_TRANSITIONS: dict[RunState, set[RunState]] = {
    RunState.RECEIVED: {RunState.LOADING, RunState.BLOCKED},
    RunState.LOADING: {RunState.EXTRACTING, RunState.BLOCKED},
    RunState.EXTRACTING: {RunState.SCORING, RunState.BLOCKED},
    RunState.SCORING: {RunState.VALIDATING, RunState.BLOCKED},
    RunState.VALIDATING: {RunState.ROUTING, RunState.BLOCKED},
    RunState.ROUTING: {
        RunState.RECORDED,
        RunState.NEEDS_HUMAN_REVIEW,
        RunState.BLOCKED,
    },
    RunState.NEEDS_HUMAN_REVIEW: {RunState.RECORDED, RunState.BLOCKED},
    RunState.RECORDED: {RunState.CLOSED, RunState.BLOCKED},
    RunState.CLOSED: set(),
    RunState.BLOCKED: set(),
}


class EvalRunStateMachine:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.state = RunState.RECEIVED
        self.audit_trail: list[str] = [f"{run_id}: RECEIVED"]
        self.review_case_ids: list[str] = []

    def transition(self, target: RunState, *, reason: str = "") -> None:
        if target not in _TRANSITIONS[self.state]:
            raise InvalidTransitionError(
                f"run {self.run_id}: {self.state.value} -> {target.value} is not a legal transition"
            )
        entry = f"{self.run_id}: {self.state.value} -> {target.value}"
        if reason:
            entry += f" ({reason})"
        self.audit_trail.append(entry)
        self.state = target

    def flag_review(self, case_id: str) -> None:
        """Record that one case routes to a human. The run still
        completes; the flag is what the review queue reads."""
        self.review_case_ids.append(case_id)

    @property
    def needs_human_review(self) -> bool:
        return bool(self.review_case_ids)

    @property
    def is_terminal(self) -> bool:
        return self.state in (RunState.CLOSED, RunState.BLOCKED)
