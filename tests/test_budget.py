"""A run stops when it passes its step or token budget."""

from types import SimpleNamespace

import pytest

from code_agent_boilerplate.budget import BudgetCallback, BudgetExceeded, RunBudget


def test_step_cap():
    budget = RunBudget(max_steps=2, max_tokens=100)
    budget.record_step()
    budget.record_step()
    with pytest.raises(BudgetExceeded):
        budget.record_step()


def test_token_cap():
    budget = RunBudget(max_steps=5, max_tokens=10)
    budget.record_tokens(6)
    budget.record_tokens(4)
    with pytest.raises(BudgetExceeded):
        budget.record_tokens(1)


def test_callback_counts_usage_metadata():
    budget = RunBudget(max_steps=5, max_tokens=100)
    callback = BudgetCallback(budget)
    message = SimpleNamespace(usage_metadata={"total_tokens": 30})
    response = SimpleNamespace(generations=[[SimpleNamespace(message=message)]], llm_output={})
    callback.on_llm_start()
    callback.on_llm_end(response)
    assert (budget.steps, budget.tokens) == (1, 30)


def test_callback_falls_back_to_llm_output_usage():
    budget = RunBudget(max_steps=5, max_tokens=100)
    callback = BudgetCallback(budget)
    response = SimpleNamespace(generations=[], llm_output={"token_usage": {"total_tokens": 12}})
    callback.on_chat_model_start()
    callback.on_llm_end(response)
    assert (budget.steps, budget.tokens) == (1, 12)
