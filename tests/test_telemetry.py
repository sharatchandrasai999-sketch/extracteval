"""Phase 1: latency tracker."""

import pytest

from extracteval.telemetry import LatencyTracker


def test_empty_tracker_is_zero():
    t = LatencyTracker()
    assert t.p50() == 0.0
    assert t.p95() == 0.0


def test_p50_p95_on_known_samples():
    t = LatencyTracker()
    for s in [0.1, 0.2, 0.3, 0.4, 0.5]:
        t.record(s)
    assert t.p50() == 0.3
    assert t.p95() == pytest.approx(0.48, abs=0.01)


def test_single_sample():
    t = LatencyTracker()
    t.record(0.25)
    assert t.p50() == 0.25
    assert t.p95() == 0.25
