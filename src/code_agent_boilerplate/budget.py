"""Hard caps on what one run may spend, so a loop cannot run up a bill.

``recursion_limit`` stops a runaway graph; this module stops a runaway model. Both
are set from configuration and both fail the run instead of truncating it silently.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler


class BudgetExceeded(RuntimeError):
    """The run asked for more model calls or tokens than its budget allows."""


@dataclass
class RunBudget:
    """Counts model calls and tokens for one run."""

    max_steps: int = 25
    max_tokens: int = 40_000
    steps: int = field(default=0, init=False)
    tokens: int = field(default=0, init=False)

    def record_step(self) -> None:
        self.steps += 1
        if self.steps > self.max_steps:
            raise BudgetExceeded(f"Run exceeded {self.max_steps} model calls")

    def record_tokens(self, count: int) -> None:
        self.tokens += max(0, count)
        if self.tokens > self.max_tokens:
            raise BudgetExceeded(f"Run exceeded {self.max_tokens} tokens")


def _tokens_from(response: Any) -> int:
    for generation in getattr(response, "generations", []) or []:
        for item in generation:
            message = getattr(item, "message", None)
            usage = getattr(message, "usage_metadata", None)
            if isinstance(usage, dict) and "total_tokens" in usage:
                return int(usage["total_tokens"])
    llm_output = getattr(response, "llm_output", None) or {}
    usage = llm_output.get("token_usage") or {}
    return int(usage.get("total_tokens", 0) or 0)


class BudgetCallback(BaseCallbackHandler):
    """Feed model calls and token counts into a :class:`RunBudget`."""

    def __init__(self, budget: RunBudget) -> None:
        self.budget = budget

    def on_llm_start(self, *args: Any, **kwargs: Any) -> None:
        self.budget.record_step()

    def on_chat_model_start(self, *args: Any, **kwargs: Any) -> None:
        self.budget.record_step()

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        self.budget.record_tokens(_tokens_from(response))
