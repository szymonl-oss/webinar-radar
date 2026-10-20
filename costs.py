"""Cennik modeli i licznik kosztu/wywołań API w jednym przebiegu."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import config

# USD za 1 mln tokenów (cennik Claude API, październik 2026). Aktualizuj przy zmianie cen.
# (input, output, cache_read, próg_dlugiego_promptu, input_powyzej_progu, output_powyzej_progu)
PRICES: dict[str, dict[str, float]] = {
    "claude-haiku-5-5": {
        "input": 0.10,
        "output": 0.50,
        "cache_read": 0.01,
        "long_threshold": 100_000,
        "input_long": 0.50,
        "output_long": 2.50,
    },
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.20},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20},
}
CACHE_WRITE_MULTIPLIER = 1.25
WEB_SEARCH_COST_USD = 0.01  # wyszukiwarka Claude: $10 za 1000 wyszukiwań


def cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    """Szacowany koszt pojedynczego wywołania w USD."""
    p = PRICES.get(model)
    if p is None:
        return 0.0
    prompt_total = input_tokens + cache_read_tokens + cache_write_tokens
    long_prompt = "long_threshold" in p and prompt_total > p["long_threshold"]
    in_price = p["input_long"] if long_prompt else p["input"]
    out_price = p["output_long"] if long_prompt else p["output"]
    return (
        input_tokens * in_price
        + cache_write_tokens * in_price * CACHE_WRITE_MULTIPLIER
        + cache_read_tokens * p["cache_read"]
        + output_tokens * out_price
    ) / 1_000_000


class BudgetExceeded(RuntimeError):
    """Przekroczono MAX_API_CALLS_PER_RUN."""


@dataclass
class UsageTracker:
    """Liczy wywołania, tokeny i koszt w ramach jednego przebiegu."""

    max_calls: int = config.MAX_API_CALLS_PER_RUN
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost: float = 0.0
    by_model: dict[str, int] = field(default_factory=dict)
    searches: int = 0

    def remaining(self) -> int:
        return max(0, self.max_calls - self.calls)

    def reserve(self) -> None:
        """Wywołaj przed każdym zapytaniem do API; rzuca BudgetExceeded po przekroczeniu limitu."""
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"Osiągnięto limit {self.max_calls} wywołań API w przebiegu")
        self.calls += 1

    def record(self, model: str, usage: Any) -> None:
        """Dolicza tokeny i koszt z obiektu `response.usage` SDK (lub None)."""
        self.by_model[model] = self.by_model.get(model, 0) + 1
        if usage is None:
            return
        tin = int(getattr(usage, "input_tokens", 0) or 0)
        tout = int(getattr(usage, "output_tokens", 0) or 0)
        cread = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        cwrite = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        self.tokens_in += tin + cread + cwrite
        self.tokens_out += tout
        self.cost += cost_usd(model, tin, tout, cread, cwrite)

    def record_searches(self, count: int) -> None:
        """Dolicza wyszukiwania w internecie (narzędzie web search, płatne za zapytanie)."""
        self.searches += int(count or 0)
        self.cost += int(count or 0) * WEB_SEARCH_COST_USD
