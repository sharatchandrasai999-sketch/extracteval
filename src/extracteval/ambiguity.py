"""Ambiguity detection (Phase 3): is the extraction underdetermined
by the text?

A provider that picks one of several plausible values is guessing,
not extracting. This module finds the *candidate* values for each
field in the text — all the totals, all the dates, all the invoice
references, all the company names — and flags a field when there is
more than one distinct candidate. It also flags two special cases a
candidate count misses: a numeric date whose day and month are both
12 or under (it could be read either way), and a sign mismatch (the
text's amount is negative, the extraction is positive).
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from .grounding import _dates_in_text
from .schema import Task

_SUFFIX = (
    r"(?:LLC|Inc|Ltd|Co|Corp|Corporation|Company|Group|Industries|"
    r"Holdings|Partners|Systems|Foods|Traders|Labs|Enterprises)"
)
# A company name is capitalised words ending in a known suffix. Each
# word must start with a capital, so "Invoice for Acme Corp" yields
# "Acme Corp", not the whole sentence.
_COMPANY_RE = re.compile(rf"\b([A-Z][A-Za-z0-9]+(?:\s+(?:[A-Z][A-Za-z0-9]+|&))*?\s+{_SUFFIX})\b")
_INVOICE_RE = re.compile(
    r"(?:invoice|inv|receipt|bill ref|ref|no\.?|number)\b[#:\s.\-]*"
    r"([A-Za-z]?[\-]?\d[A-Za-z0-9\-]*)",
    re.IGNORECASE,
)
# Amounts attached to a total-like label. The \b before the keyword
# matters: "Subtotal 900" must not count, "Grand total $486" must.
_TOTAL_LABEL_RE = re.compile(
    r"\b(?:total|amount|due|balance|payable|value|owe|owed|outstanding|"
    r"grand)\b[^0-9]{0,25}\$?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_SIGNED_AMOUNT_RE = re.compile(
    r"\b(?:total|amount|due|balance|payable|value)\b[^$0-9\-]{0,25}"
    r"(-)\s*\$?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_NUMERIC_DATE_RE = re.compile(r"(\d{1,2})[-/](\d{1,2})[-/](20\d{2})")
_FORMAT_DECLARATION_RE = re.compile(r"\b(?:dd/mm|mm/dd)\b", re.IGNORECASE)

_AMOUNT_FIELDS = {"total", "value", "amount"}


def _norm_company(name: str) -> str:
    return " ".join(name.strip().split()).rstrip(".").lower()


def _money_candidates(text: str) -> set[float]:
    """Amounts the text labels as a total (or amount due). Line items,
    shipping, tax, and subtotals are not total candidates: an invoice
    with "Shipping: $8.00" and "TOTAL DUE: $133.00" is not ambiguous
    about its total."""
    found: set[float] = set()
    for m in _TOTAL_LABEL_RE.finditer(text):
        try:
            found.add(float(m.group(1).replace(",", "")))
        except ValueError:
            continue
    return found


def _date_candidates(text: str) -> set[date]:
    return _dates_in_text(text)


def _invoice_candidates(text: str) -> set[str]:
    return {m.group(1).lstrip("#") for m in _INVOICE_RE.finditer(text)}


def _company_candidates(text: str) -> set[str]:
    return {_norm_company(m.group(1)) for m in _COMPANY_RE.finditer(text)}


def find_candidates(field_name: str, field_type: str, text: str) -> set[Any]:
    """All distinct values in the text that could fill this field."""
    if field_type == "number" and field_name in _AMOUNT_FIELDS:
        return _money_candidates(text)
    if field_type == "date":
        return _date_candidates(text)
    if field_name in ("invoice_number", "invoice_no"):
        return _invoice_candidates(text)
    if field_type == "string" and field_name in ("customer", "party_a", "name"):
        return _company_candidates(text)
    return set()


def has_ambiguous_date_format(text: str) -> bool:
    """A numeric date with day and month both 12 or under can be read
    as DD/MM or MM/DD — the text does not settle it. Two exceptions:
    when day and month are equal the two readings coincide, and when
    the text declares its format ("03/09/2025 (DD/MM)") it settles
    it."""
    if _FORMAT_DECLARATION_RE.search(text):
        return False
    for m in _NUMERIC_DATE_RE.finditer(text):
        day, month = int(m.group(1)), int(m.group(2))
        if day <= 12 and month <= 12 and day != month:
            return True
    return False


def has_sign_mismatch(field_name: str, value: object, text: str) -> bool:
    """The text's amount for this field is negative but the extracted
    value is positive (or the reverse). Only checked for amount
    fields; the sign lives in the text, the extraction dropped it."""
    if field_name not in _AMOUNT_FIELDS or value is None:
        return False
    try:
        num = float(str(value).replace(",", "").replace("$", "").strip())
    except ValueError:
        return False
    # Every match of the regex is a negative amount attached to the
    # field's keyword. A positive extraction disagrees with it.
    return num > 0 and bool(list(_SIGNED_AMOUNT_RE.finditer(text)))


def ambiguous_fields(task: Task, text: str, predicted: dict[str, Any] | None = None) -> list[str]:
    """Field names with more than one distinct candidate in the text,
    plus the format-ambiguity case for dates, plus the case where the
    extracted amount is not among the amounts the text labels as a
    total (the extractor grabbed a line item, a tax, or a subtotal)."""
    out = []
    predicted = predicted or {}
    for f in task.fields:
        candidates = find_candidates(f.name, f.type, text)
        if len(candidates) > 1 or f.type == "date" and has_ambiguous_date_format(text):
            out.append(f.name)
        elif (
            f.type == "number"
            and f.name in _AMOUNT_FIELDS
            and len(candidates) == 1
            and predicted.get(f.name) is not None
        ):
            try:
                value = float(str(predicted[f.name]).replace(",", ""))
            except ValueError:
                continue
            if not any(abs(value - c) < 0.005 for c in candidates):
                out.append(f.name)
    return out
