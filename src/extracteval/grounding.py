"""Grounding checks (Phase 2): is an extracted value actually in the
source text?

A provider can return a plausible value that appears nowhere in the
document — an expansion ("Acme Corporation" for "Acme Corp"), a
number it computed, a date it inferred. Grounding is the cheap,
deterministic test for that: the normalized value must appear in the
text, in a form the field type allows.

Honest limits, documented: a truncated string ("O" for "O'Brien")
passes the substring check — correctness still catches it, because
the value is wrong. A number that coincides with an unrelated number
in the text (a year, an invoice number) counts as grounded — again,
correctness is the check that catches a wrong value. Grounding only
bites when a value is *correct-looking but not in the text at all*,
which is exactly the hallucination case. A correct value written out
in words ("two hundred and forty dollars") is correct-but-ungrounded
and routes to review — the safe call when the text cannot literally
verify it.
"""

from __future__ import annotations

import re
from datetime import date

from .validate import _parse_date

_MONTHS = {
    m: i
    for i, m in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1
    )
}

_DATE_PATTERNS = [
    re.compile(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})"),
    re.compile(r"(\d{1,2})[-/](\d{1,2})[-/](20\d{2})"),
    re.compile(r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})"),
    re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})\.?\s+(20\d{2})"),
]


def _norm_str(value: object) -> str:
    return str(value).strip().lower().rstrip(".") if value is not None else ""


def _dates_in_text(text: str) -> set[date]:
    found: set[date] = set()
    low = text.lower()
    for pat in _DATE_PATTERNS:
        for m in pat.finditer(low):
            groups = m.groups()
            try:
                if pat is _DATE_PATTERNS[0]:
                    y, mo, d = int(groups[0]), int(groups[1]), int(groups[2])
                elif pat is _DATE_PATTERNS[1]:
                    d, mo, y = int(groups[0]), int(groups[1]), int(groups[2])
                elif pat is _DATE_PATTERNS[2]:
                    mo = _MONTHS[groups[0][:3]]
                    d, y = int(groups[1]), int(groups[2])
                else:
                    d = int(groups[0])
                    mo = _MONTHS[groups[1][:3]]
                    y = int(groups[2])
                found.add(date(y, mo, d))
            except (ValueError, KeyError):
                continue
    return found


def _numbers_in_text(text: str) -> set[float]:
    found: set[float] = set()
    for m in re.finditer(r"\$?\s*([\d,]+(?:\.\d{1,2})?)", text):
        try:
            found.add(float(m.group(1).replace(",", "")))
        except ValueError:
            continue
    return found


def is_fragment(value: object, text: str) -> bool:
    """True when the extracted value is a fragment of a longer word in
    the text — a match that starts or ends mid-word. Catches a
    truncated extraction such as "O" for "O'Brien & Sons LLC": the
    value is grounded (it appears in the text) but it is not a whole
    value. A match counts as whole only when both neighbours are
    non-word characters (space, punctuation, line start/end). Only
    string values can be fragments: a number's float form ("133.0")
    is a prefix of its text form ("133.00") and must not count."""
    if not isinstance(value, str) or value.strip() == "":
        return False
    norm_value = _norm_str(value)
    norm_text = _norm_str(text)
    start = 0
    while True:
        idx = norm_text.find(norm_value, start)
        if idx == -1:
            return False
        before = norm_text[idx - 1] if idx > 0 else " "
        after_idx = idx + len(norm_value)
        after = norm_text[after_idx] if after_idx < len(norm_text) else " "
        if before.isalnum() or before == "'":
            return True
        if after.isalnum() or after == "'":
            return True
        start = idx + 1


def is_grounded(field_type: str, value: object, text: str) -> bool:
    """True when the extracted value can be found in the text."""
    if value is None or str(value).strip() == "":
        return False
    if field_type == "number":
        try:
            num = float(str(value).replace(",", "").replace("$", "").strip())
        except ValueError:
            return False
        return any(abs(n - num) < 0.005 for n in _numbers_in_text(text))
    if field_type == "date":
        parsed = _parse_date(value)
        if parsed is None:
            return False
        return parsed in _dates_in_text(text)
    # string and enum: normalized substring.
    return _norm_str(value) in _norm_str(text)
