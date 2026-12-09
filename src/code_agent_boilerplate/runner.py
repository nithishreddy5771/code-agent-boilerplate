"""Run the slow work outside the request.

A Bedrock run takes minutes, so the HTTP call only prepares the run and returns;
the work happens on an executor and the caller polls the run state.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any


class InlineExecutor:
    """Runs the job before returning. Used by tests and single-threaded setups."""

    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        fn(*args, **kwargs)

    def shutdown(self, wait: bool = True) -> None:
        """Match the pool's interface; an inline run has nothing to shut down."""


def build_executor(max_workers: int) -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="code-agent-run")
