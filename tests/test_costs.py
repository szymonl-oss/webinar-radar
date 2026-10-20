from types import SimpleNamespace

import pytest

from costs import BudgetExceeded, UsageTracker, cost_usd


def test_cost_haiku_and_long_prompt_tier():
    assert cost_usd("claude-haiku-5-5", 50_000, 0) == pytest.approx(0.005)
    assert cost_usd("claude-haiku-5-5", 150_000, 0) == pytest.approx(0.075)  # stawka >100k
    assert cost_usd("claude-sonnet-5-5", 1000, 1000) == pytest.approx(0.012)
    assert cost_usd("nieznany", 10, 10) == 0.0


def test_tracker_budget():
    t = UsageTracker(max_calls=2)
    t.reserve()
    t.record("claude-sonnet-5-5", SimpleNamespace(input_tokens=1000, output_tokens=1000))
    t.reserve()
    t.record("claude-haiku-5-5", None)
    assert t.calls == 2 and t.tokens_in == 1000 and t.cost == pytest.approx(0.012)
    with pytest.raises(BudgetExceeded):
        t.reserve()
