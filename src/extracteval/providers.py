"""Typed providers (Phase 3).

The legacy providers return (predicted, cost, latency) and never
report token counts, so a per-call cost cannot be verified against
the price table. The typed providers return a ProviderCall that
carries token counts when the provider reports them. The mock never
spends: its cost is 0 by construction and its token counts are None.
The anthropic typed provider returns the real usage tokens from the
API response, so its cost is verifiable.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from .errors import UnknownProviderError
from .extract import _build_prompt, _estimate_cost, mock_provider
from .models import ProviderCall
from .schema import Task


def mock_call(text: str, task: Task, expected: dict[str, Any] | None = None) -> ProviderCall:
    predicted, _cost, latency = mock_provider(text, task, expected)
    return ProviderCall(
        predicted=predicted,
        cost_usd=Decimal(0),
        latency_s=latency,
        input_tokens=None,
        output_tokens=None,
        model="mock-baseline",
    )


def anthropic_call(text: str, task: Task, model: str = "claude-haiku-4-5-20251001") -> ProviderCall:
    import anthropic  # type: ignore[import-not-found]

    client = anthropic.Anthropic()
    t0 = time.time()
    resp = client.messages.create(
        model=model,
        max_tokens=400,
        messages=[{"role": "user", "content": _build_prompt(text, task)}],
    )
    latency = time.time() - t0
    raw = "".join(b.text for b in resp.content if b.type == "text").strip()
    raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    cost = Decimal(str(_estimate_cost(model, resp.usage.input_tokens, resp.usage.output_tokens)))
    try:
        predicted = json.loads(raw)
    except json.JSONDecodeError:
        predicted = {}
    return ProviderCall(
        predicted=predicted,
        cost_usd=cost,
        latency_s=latency,
        input_tokens=resp.usage.input_tokens,
        output_tokens=resp.usage.output_tokens,
        model=model,
    )


def get_typed_provider(name: str) -> Callable[..., ProviderCall]:
    """Return a (text, task, expected, model) -> ProviderCall function."""
    if name == "mock":
        return mock_call
    if name == "anthropic":
        return anthropic_call
    raise UnknownProviderError(f"Unknown provider '{name}'. Use 'mock' or 'anthropic'.")
