"""Phase 2: grounding checks + the ground-truth verdict policy."""

from extracteval.grounding import is_grounded
from extracteval.policy import expected_verdict


def test_string_grounded_substring():
    assert is_grounded("string", "Acme Corp", "Billed to: Acme Corp")
    assert not is_grounded("string", "Acme Corporation", "Billed to: Acme Corp")


def test_number_grounded_digits():
    assert is_grounded("number", 133.0, "TOTAL DUE: $133.00")
    assert is_grounded("number", 1299.99, "Total: $1,299.99")
    assert not is_grounded("number", 150.0, "TOTAL DUE: $133.00")
    # Correct in words, but the digits are not in the text.
    assert not is_grounded("number", 240.0, "two hundred and forty dollars")


def test_date_grounded_any_format():
    assert is_grounded("date", "2025-03-03", "Date: March 3, 2025")
    assert is_grounded("date", "2025-04-14", "dated 14/04/2025")
    assert not is_grounded("date", "2025-03-03", "Date: March 4, 2025")
    assert not is_grounded("date", None, "Date: March 3, 2025")
    assert not is_grounded("date", "not a date", "Date: March 3, 2025")


def test_policy_clean_auto_approves():
    assert expected_verdict(all_correct=True) == "auto_approve"


def test_policy_everything_else_reviews():
    assert expected_verdict(all_correct=False) == "review"
    assert expected_verdict(all_correct=True, grounded={"total": False}) == "review"
    assert expected_verdict(all_correct=True, violations=["total: failed 'required'"]) == "review"
    assert expected_verdict(all_correct=True, ambiguous_fields=["total"]) == "review"
    assert expected_verdict(all_correct=True, cost_verifiable=False) == "review"
    assert expected_verdict(all_correct=True, cost_matches=False) == "review"
    assert expected_verdict(all_correct=True, over_budget=True) == "review"


def test_policy_low_confidence_rejects():
    assert expected_verdict(all_correct=False, confidence=0.0) == "reject"
    assert expected_verdict(all_correct=True, confidence=0.19) == "reject"
    assert expected_verdict(all_correct=True, confidence=0.20) == "auto_approve"
