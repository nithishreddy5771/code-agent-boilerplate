"""The gated pipeline: analyse, evaluate, implement, test, review, draft PR.

The order of the stages and the human gates live here; the model, the test runner
and the source control are injected as plain callables. A gate pauses the run with
LangGraph's ``interrupt``, so a run waiting for a decision survives a restart and
can be resumed later with the same checkpointer as the Deep Agent runs.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from .config import Settings
from .models import RunStage

GATES = (RunStage.EVALUATE, RunStage.IMPLEMENT, RunStage.DRAFT_PR)


class PipelineState(TypedDict, total=False):
    """State carried between stages. Checkpoints serialise it, so keep it plain data."""

    request: str
    repository_id: str
    stage: str
    plan: str
    evaluation: str
    changes: list[dict[str, str]]
    test_output: str
    review: str
    pr_url: str
    decision: str
    note: str


@dataclass(frozen=True)
class PipelineProviders:
    """Everything the pipeline needs from the outside world.

    Implement these with your own model, test runner and source control. The
    starter ships no default because every one of them touches something real:
    a model spend, a repository, or a pull request.
    """

    analyse: Callable[[str], str]
    evaluate: Callable[[str, str], str]
    implement: Callable[[str, str], list[dict[str, str]]]
    run_tests: Callable[[list[dict[str, str]]], str]
    review: Callable[[list[dict[str, str]], str], str]
    open_draft_pr: Callable[[list[dict[str, str]], str], str]


def _config(run_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": run_id}}


def _checkpointer(settings: Settings):
    from langgraph.checkpoint.sqlite import SqliteSaver

    settings.state_db_path.parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(settings.state_db_path, check_same_thread=False))


def _gate(stage: RunStage, payload: dict[str, Any]) -> dict[str, Any]:
    """Pause for a human decision and fold the answer back into the state."""
    answer = interrupt({"stage": stage.value, "payload": payload})
    if not isinstance(answer, dict) or answer.get("decision") not in ("approve", "reject"):
        raise ValueError("A gate resumes with {'decision': 'approve' | 'reject'}.")
    return {
        "decision": answer["decision"],
        "note": answer.get("note"),
        "stage": stage.value if answer["decision"] == "approve" else "rejected",
    }


def _route(stage: RunStage) -> Callable[[PipelineState], str]:
    def route(state: PipelineState) -> str:
        return "reject" if state.get("decision") == "reject" else stage.value

    return route


def build_pipeline(providers: PipelineProviders, settings: Settings) -> CompiledStateGraph:
    """Compile the pipeline graph. The same settings resume an existing run."""

    def analyse(state: PipelineState) -> dict[str, Any]:
        return {"plan": providers.analyse(state["request"]), "stage": RunStage.ANALYSE.value}

    def gate_evaluate(state: PipelineState) -> dict[str, Any]:
        return _gate(RunStage.EVALUATE, {"plan": state.get("plan", "")})

    def evaluate(state: PipelineState) -> dict[str, Any]:
        return {
            "evaluation": providers.evaluate(state["request"], state.get("plan", "")),
            "stage": RunStage.EVALUATE.value,
        }

    def gate_implement(state: PipelineState) -> dict[str, Any]:
        return _gate(
            RunStage.IMPLEMENT,
            {"plan": state.get("plan", ""), "evaluation": state.get("evaluation", "")},
        )

    def implement(state: PipelineState) -> dict[str, Any]:
        changes = providers.implement(state.get("plan", ""), state.get("evaluation", ""))
        return {"changes": changes, "stage": RunStage.IMPLEMENT.value}

    def test(state: PipelineState) -> dict[str, Any]:
        return {
            "test_output": providers.run_tests(state.get("changes", [])),
            "stage": RunStage.TEST.value,
        }

    def review(state: PipelineState) -> dict[str, Any]:
        return {
            "review": providers.review(state.get("changes", []), state.get("test_output", "")),
            "stage": RunStage.REVIEW.value,
        }

    def gate_draft_pr(state: PipelineState) -> dict[str, Any]:
        return _gate(
            RunStage.DRAFT_PR,
            {
                "changes": state.get("changes", []),
                "test_output": state.get("test_output", ""),
                "review": state.get("review", ""),
            },
        )

    def draft_pr(state: PipelineState) -> dict[str, Any]:
        url = providers.open_draft_pr(state.get("changes", []), state["request"])
        return {"pr_url": url, "stage": RunStage.DRAFT_PR.value}

    graph = StateGraph(PipelineState)
    graph.add_node(RunStage.ANALYSE.value, analyse)
    graph.add_node("gate_evaluate", gate_evaluate)
    graph.add_node(RunStage.EVALUATE.value, evaluate)
    graph.add_node("gate_implement", gate_implement)
    graph.add_node(RunStage.IMPLEMENT.value, implement)
    graph.add_node(RunStage.TEST.value, test)
    graph.add_node(RunStage.REVIEW.value, review)
    graph.add_node("gate_draft_pr", gate_draft_pr)
    graph.add_node(RunStage.DRAFT_PR.value, draft_pr)

    graph.add_edge(START, RunStage.ANALYSE.value)
    graph.add_edge(RunStage.ANALYSE.value, "gate_evaluate")
    graph.add_conditional_edges(
        "gate_evaluate",
        _route(RunStage.EVALUATE),
        {RunStage.EVALUATE.value: RunStage.EVALUATE.value, "reject": END},
    )
    graph.add_edge(RunStage.EVALUATE.value, "gate_implement")
    graph.add_conditional_edges(
        "gate_implement",
        _route(RunStage.IMPLEMENT),
        {RunStage.IMPLEMENT.value: RunStage.IMPLEMENT.value, "reject": END},
    )
    graph.add_edge(RunStage.IMPLEMENT.value, RunStage.TEST.value)
    graph.add_edge(RunStage.TEST.value, RunStage.REVIEW.value)
    graph.add_edge(RunStage.REVIEW.value, "gate_draft_pr")
    graph.add_conditional_edges(
        "gate_draft_pr",
        _route(RunStage.DRAFT_PR),
        {RunStage.DRAFT_PR.value: RunStage.DRAFT_PR.value, "reject": END},
    )
    graph.add_edge(RunStage.DRAFT_PR.value, END)

    return graph.compile(checkpointer=_checkpointer(settings))


def pending_gate(result: dict[str, Any]) -> dict[str, Any] | None:
    """The gate a paused run is waiting on, or None when the run finished."""
    interrupts = result.get("__interrupt__", []) if isinstance(result, dict) else []
    for item in interrupts:
        value = getattr(item, "value", item)
        if isinstance(value, dict):
            return value
    return None


def start_run(
    graph: CompiledStateGraph, run_id: str, request: str, repository_id: str
) -> dict[str, Any]:
    return graph.invoke(
        {"request": request, "repository_id": repository_id, "stage": RunStage.ANALYSE.value},
        config=_config(run_id),
    )


def resume_run(
    graph: CompiledStateGraph, run_id: str, decision: str, note: str | None = None
) -> dict[str, Any]:
    return graph.invoke(
        Command(resume={"decision": decision, "note": note}), config=_config(run_id)
    )


def pending_gate_from_snapshot(snapshot: Any) -> dict[str, Any] | None:
    """The gate a stored run is waiting on, read back from its checkpoint."""
    for task in getattr(snapshot, "tasks", ()) or ():
        for item in getattr(task, "interrupts", ()) or ():
            value = getattr(item, "value", None)
            if isinstance(value, dict):
                return value
    return None


def read_run(graph: CompiledStateGraph, run_id: str) -> PipelineState | None:
    snapshot = graph.get_state(_config(run_id))
    return dict(snapshot.values) if snapshot and snapshot.values else None
