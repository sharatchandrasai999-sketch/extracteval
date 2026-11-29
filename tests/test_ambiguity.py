"""Phase 3: ambiguity detection, sign mismatch, fragments."""

from datetime import date

from extracteval.ambiguity import (
    ambiguous_fields,
    find_candidates,
    has_ambiguous_date_format,
    has_sign_mismatch,
)
from extracteval.grounding import is_fragment
from extracteval.schema import load_task

TASK = load_task("tasks/invoices.yaml")
CLEAN = "INVOICE #5001\nBilled to: Acme Corp\nDate: March 3, 2025\nTOTAL DUE: $133.00"


def test_clean_text_has_one_candidate_per_field():
    assert ambiguous_fields(TASK, CLEAN) == []


def test_total_candidates():
    assert find_candidates("total", "number", CLEAN) == {133.0}
    # Only amounts the text labels as a total count. "Paid $50" is not
    # a total label; "Subtotal 900" is not either.
    text = "Total $141.00. Paid $50.00. Amount due $91.00"
    assert find_candidates("total", "number", text) == {141.0, 91.0}
    assert find_candidates("total", "number", "Widget A x10 @ $12.50\nShipping: $8.00") == set()
    assert find_candidates("total", "number", "Subtotal 900, discount -100, you owe $800.00") == {
        800.0
    }
    # The extracted amount must be among the total-labeled amounts.
    assert "total" not in ambiguous_fields(TASK, CLEAN, {"total": 133.0})
    assert "total" in ambiguous_fields(TASK, "Total $141.00. Paid $50.00.", {"total": 50.0})


def test_date_candidates_and_format_ambiguity():
    assert find_candidates("date", "date", CLEAN) == {date(2025, 3, 3)}
    assert has_ambiguous_date_format("Date: 04/05/2025")
    assert not has_ambiguous_date_format("Date: 14/04/2025")
    assert not has_ambiguous_date_format("Date: March 3, 2025")
    assert "date" in ambiguous_fields(TASK, "Date: 04/05/2025")


def test_invoice_and_company_candidates():
    assert find_candidates(
        "invoice_number", "string", "Reference INV-2024-001. Invoice #4521."
    ) == {"2024-001", "4521"}
    assert find_candidates("customer", "string", "Invoice for Acme Corp. Ship to Beta LLC.") == {
        "acme corp",
        "beta llc",
    }


def test_sign_mismatch():
    assert has_sign_mismatch("total", 45.0, "TOTAL DUE: -$45.00")
    assert not has_sign_mismatch("total", -45.0, "TOTAL DUE: -$45.00")
    assert not has_sign_mismatch("total", 133.0, CLEAN)
    assert not has_sign_mismatch("customer", "Acme Corp", CLEAN)


def test_fragment():
    assert is_fragment("O", "Billed to: O'Brien & Sons LLC")
    assert not is_fragment("Acme Corp", CLEAN)
    assert not is_fragment("4521", "INVOICE #4521")
    assert not is_fragment(133.0, CLEAN)
    assert not is_fragment(None, CLEAN)
