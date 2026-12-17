"""Deep Agents runtime backed by AWS Bedrock and an isolated sandbox."""

from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

from .config import Settings
from .models import (
    ApprovalDecision,
    DeepAgentRunRequest,
    DeepAgentRunResponse,
    RunState,
)
from .sandbox import create_sandbox
from .store import RunStore

# Names must match the Deep Agents filesystem tools exactly, or the interrupt
# silently never fires: ls, read_file, write_file, edit_file, delete, glob, grep.
_WRITE_APPROVALS = {
    "write_file": True,
    "edit_file": True,
    "delete": True,
}

# What the API advertises as gated: the interrupted tools, plus the actions this
# starter deliberately does not expose as tools at all.
APPROVAL_REQUIRED_FOR = [*_WRITE_APPROVALS, "branch", "push", "draft_pr"]

SYSTEM_PROMPT = """You are a careful code agent working in an isolated sandbox.
Only inspect and modify files within the workspace. Respect the repository's
allowed edit paths. Never seek, reveal, or create credentials. Explain your
plan before requesting a write; all writes require human approval. Do not push,
merge, deploy, or create pull requests."""


class DeepAgentUnavailable(RuntimeError):
    """Raised when optional Deep Agents dependencies are not installed."""


def _build_agent(settings: Settings, workspace: str):
    """Create a Bedrock Deep Agent lazily so planning works without AWS SDK setup."""
    try:
        from deepagents import create_deep_agent
        from deepagents.backends import FilesystemBackend
        from langchain_aws import ChatBedrockConverse
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:  # pragma: no cover - depends on optional runtime install
        raise DeepAgentUnavailable(
            "Install the project's dependencies before executing a Deep Agent run."
        ) from exc

    settings.state_db_path.parent.mkdir(parents=True, exist_ok=True)
    checkpointer = SqliteSaver(sqlite3.connect(settings.state_db_path, check_same_thread=False))
    model = ChatBedrockConverse(model_id=settings.deep_agent_model_id, region_name=settings.aws_region)
    return create_deep_agent(
        model=model,
        backend=FilesystemBackend(root_dir=workspace, virtual_mode=True),
        system_prompt=SYSTEM_PROMPT,
        interrupt_on=_WRITE_APPROVALS,
        checkpointer=checkpointer,
    )


def run_deep_agent(request: DeepAgentRunRequest, settings: Settings) -> DeepAgentRunResponse:
    """Stage a repo and optionally invoke Bedrock through Deep Agents.

    ``execute=False`` is deliberately the default: it lets callers validate
    contracts and sandbox boundaries before granting a live model invocation.
    """
    if not settings.deep_agent_enabled:
        raise DeepAgentUnavailable("Deep Agent execution is disabled by configuration.")

    run_id = str(uuid4())
    workspace = create_sandbox(request.repository, settings)
    response = DeepAgentRunResponse(
        run_id=run_id,
        status="sandbox_ready",
        workspace=str(workspace),
        model=f"bedrock:{settings.deep_agent_model_id}",
        approval_required_for=APPROVAL_REQUIRED_FOR,
    )
    if not request.execute:
        return response

    state = RunState(run_id=run_id, status="running", workspace=str(workspace))
    store = RunStore(settings.state_db_path)
    store.save(state)
    agent = _build_agent(settings, str(workspace))
    result = agent.invoke(
        {"messages": [{"role": "user", "content": request.request}]},
        config={"configurable": {"thread_id": run_id}},
    )
    state = _record_result(store, state, result)
    response.status = state.status
    response.output = state.output
    return response


def _pending_actions(result: Any) -> list[dict[str, Any]]:
    """Collect the writes the agent paused on, from an invoke result."""
    interrupts = result.get("__interrupt__", []) if isinstance(result, dict) else []
    actions: list[dict[str, Any]] = []
    for item in interrupts:
        value = getattr(item, "value", item)
        if isinstance(value, dict):
            actions.extend(value.get("action_requests", []))
    return actions


def _record_result(store: RunStore, state: RunState, result: Any) -> RunState:
    pending = _pending_actions(result)
    messages = result.get("messages", []) if isinstance(result, dict) else []
    state.pending_actions = pending
    state.status = "awaiting_approval" if pending else "complete"
    state.output = str(messages[-1].content) if messages else ""
    store.save(state)
    return state


def get_run(run_id: str, settings: Settings) -> RunState | None:
    return RunStore(settings.state_db_path).get(run_id)


def decide_run(
    run_id: str, decisions: list[ApprovalDecision], settings: Settings
) -> RunState:
    """Approve, edit or reject the writes a run paused on, then let it continue."""
    store = RunStore(settings.state_db_path)
    state = store.get(run_id)
    if state is None:
        raise KeyError(run_id)
    if state.status != "awaiting_approval":
        raise ValueError(f"Run {run_id} is not waiting for approval (status: {state.status}).")
    if len(decisions) != len(state.pending_actions):
        raise ValueError(
            f"Expected {len(state.pending_actions)} decision(s), got {len(decisions)}."
        )
    payload = []
    for decision in decisions:
        if decision.type == "edit" and not decision.edited_action:
            raise ValueError("An edit decision needs edited_action.")
        payload.append(decision.model_dump(exclude_none=True))

    from langgraph.types import Command

    agent = _build_agent(settings, state.workspace)
    result = agent.invoke(
        Command(resume={"decisions": payload}),
        config={"configurable": {"thread_id": run_id}},
    )
    return _record_result(store, state, result)
