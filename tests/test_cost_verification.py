"""Phase 3: per-call cost verification and the budget guard."""

from decimal import Decimal

from extracteval.policy import DAILY_LIMIT_USD, PER_REQUEST_LIMIT_USD
from extracteval.verification import check_budget, check_cost_call

HAIKU = "claude-haiku-4-5-20251001"


def test_cost_call_matches():
    # EE-032 control: 1200 in / 300 out haiku = $0.00216.
    assert check_cost_call(HAIKU, 1200, 300, Decimal("0.00216")).passed


def test_cost_call_stale_price_fails():
    # EE-028: 1200 in / 300 out recorded with last quarter's prices
    # (0.001/0.005): $0.0027, true cost $0.00216.
    c = check_cost_call(HAIKU, 1200, 300, Decimal("0.0027"))
    assert not c.passed and "recomputed" in c.details


def test_cost_call_unknown_model_fails():
    c = check_cost_call("claude-opus-9", 100, 100, Decimal(0))
    assert not c.passed and "unknown model" in c.details


def test_cost_call_missing_tokens_fails():
    c = check_cost_call(HAIKU, None, 100, Decimal("0.001"))
    assert not c.passed and "no token counts" in c.details


def test_budget():
    assert check_budget(Decimal("0.001"), Decimal(0), PER_REQUEST_LIMIT_USD, DAILY_LIMIT_USD).passed
    assert not check_budget(
        Decimal("1.20"), Decimal(0), PER_REQUEST_LIMIT_USD, DAILY_LIMIT_USD
    ).passed
    assert not check_budget(
        Decimal("0.21"), Decimal(0), PER_REQUEST_LIMIT_USD, DAILY_LIMIT_USD
    ).passed
    assert not check_budget(
        Decimal("0.03"), Decimal("0.99"), PER_REQUEST_LIMIT_USD, DAILY_LIMIT_USD
    ).passed
