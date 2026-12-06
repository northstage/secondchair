"""Token and cost counter with a per-session cap (docs/ARCHITECTURE.md, AI providers).

Prices checked 2026-10-27 against the Claude API model table (cache write = 1.25x input for the 5-minute
TTL; Haiku 5.5 is $0.50/$2.50 for prompts over 100K tokens, which this app never sends). Re-check when
models change; the constructor takes overrides.
"""
from __future__ import annotations

import os
from typing import NamedTuple

SPEND_ENV = "SECONDCHAIR_ALLOW_SPEND"
SPEND_MESSAGE = (f"This calls the paid API. Preparation work runs on the Claude subscription instead. "
                 f"If you were asked to spend, set {SPEND_ENV}=1 for this one run and say which cap applies.")


def spend_allowed() -> bool:
    """Scripts and tests that spend API money run only when this was asked for explicitly, whatever their own cap."""
    return os.environ.get(SPEND_ENV) == "1"


class ModelPrice(NamedTuple):
    input: float         # USD per million input tokens
    output: float        # USD per million output tokens
    cache_read: float    # USD per million tokens read from the prompt cache
    cache_write: float   # USD per million tokens written to the prompt cache


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": ModelPrice(4.00, 20.00, 0.20, 5.00), 
    "claude-sonnet-5-5": ModelPrice(2.00, 10.00, 0.20, 2.50),
    "claude-haiku-5-5": ModelPrice(0.10, 0.50, 0.01, 0.125),
}


class CostMeter:
    """Adds up the cost of each model call from its usage. `over_cap` is True once the total reaches the cap."""

    def __init__(self, cap_usd: float | None = None, prices: dict[str, ModelPrice] | None = None) -> None:
        self.cap_usd = cap_usd
        self.prices: dict[str, ModelPrice] = {**PRICES, **(prices or {})}
        self.unpriced: set[str] = set()   # models without a price; charged at the most expensive one
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self._total = 0.0

    def price_for(self, model: str) -> ModelPrice:
        if model in self.prices:
            return self.prices[model]
        self.unpriced.add(model)
        return max(self.prices.values(), key=lambda p: p.input)

    def add(self, model: str, input_tokens: int, output_tokens: int,
            cache_read: int = 0, cache_write: int = 0) -> float:
        """Record one call and return its cost in USD."""
        counts = (input_tokens, output_tokens, cache_read, cache_write)
        if any(n < 0 for n in counts):
            raise ValueError("token counts cannot be negative")
        price = self.price_for(model)
        cost = (input_tokens * price.input + output_tokens * price.output
                + cache_read * price.cache_read + cache_write * price.cache_write) / 1_000_000
        self._total += cost
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cache_read_tokens += cache_read
        self.cache_write_tokens += cache_write
        return cost

    @property
    def total_usd(self) -> float:
        return self._total

    @property
    def over_cap(self) -> bool:
        return self.cap_usd is not None and self._total >= self.cap_usd
