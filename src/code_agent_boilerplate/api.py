"""HTTP entry point for the boilerplate."""

from typing import Any
from uuid import uuid4

from fastapi import FastAPI, HTTPException

from . import __version__
from .config import settings
from .deep_agent import DeepAgentUnavailable, decide_run, get_run, run_deep_agent
from .models import (
    CreateRunRequest,
    DecisionRequest,
    DeepAgentRunRequest,
    DeepAgentRunResponse,
    PipelineDecisionRequest,
    PipelineRunState,
    RunPlan,
    RunState,
)
from .pipeline import (
    PipelineProviders,
    build_pipeline,
    pending_gate,
    pending_gate_from_snapshot,
    read_run,
    resume_run,
    start_run,
)
from .workflow import plan_run

app = FastAPI(title=settings.code_agent_name, version=__version__)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "environment": settings.code_agent_env, "version": __version__}


@app.post("/v1/runs", response_model=RunPlan, status_code=201)
def create_run(request: CreateRunRequest) -> RunPlan:
    return plan_run(request)


@app.post("/v1/deep-agent/runs", response_model=DeepAgentRunResponse, status_code=201)
def create_deep_agent_run(request: DeepAgentRunRequest) -> DeepAgentRunResponse:
    """Create a sandboxed Deep Agent run; live Bedrock invocation is opt-in."""
    try:
        return run_deep_agent(request, settings)
    except (DeepAgentUnavailable, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/v1/deep-agent/runs/{run_id}", response_model=RunState)
def read_deep_agent_run(run_id: str) -> RunState:
    state = get_run(run_id, settings)
    if state is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return state


@app.post("/v1/deep-agent/runs/{run_id}/decisions", response_model=RunState)
def decide_deep_agent_run(run_id: str, body: DecisionRequest) -> RunState:
    """Approve, edit or reject the writes a paused run is waiting on."""
    try:
        return decide_run(run_id, body.decisions, settings)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Run not found") from exc
    except (DeepAgentUnavailable, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# The pipeline needs a model, a test runner and source control to do anything
# real, so a deployment wires them in once at startup. Until then the endpoints
# answer 409 instead of pretending a run happened.
_pipeline_providers: PipelineProviders | None = None


def configure_pipeline(providers: PipelineProviders) -> None:
    """Register the providers the pipeline calls. Call this once at startup."""
    global _pipeline_providers
    _pipeline_providers = providers


def _pipeline_graph():
    if _pipeline_providers is None:
        raise HTTPException(status_code=409, detail="Pipeline providers are not configured.")
    return build_pipeline(_pipeline_providers, settings)


def _pipeline_state(
    run_id: str, values: dict[str, Any], gate: dict[str, Any] | None
) -> PipelineRunState:
    stage = str(values.get("stage", ""))
    if gate is not None:
        status = "awaiting_approval"
    elif stage == "rejected":
        status = "rejected"
    else:
        status = "complete"
    return PipelineRunState(
        run_id=run_id,
        stage=stage,
        status=status,
        pending_gate=gate,
        plan=values.get("plan"),
        evaluation=values.get("evaluation"),
        changes=values.get("changes") or [],
        test_output=values.get("test_output"),
        review=values.get("review"),
        pr_url=values.get("pr_url"),
    )


@app.post("/v1/pipelines/runs", response_model=PipelineRunState, status_code=201)
def create_pipeline_run(request: CreateRunRequest) -> PipelineRunState:
    """Start a gated pipeline run; it stops at the first human gate."""
    graph = _pipeline_graph()
    run_id = str(uuid4())
    result = start_run(graph, run_id, request.request, request.repository.id)
    return _pipeline_state(run_id, read_run(graph, run_id) or {}, pending_gate(result))


@app.get("/v1/pipelines/runs/{run_id}", response_model=PipelineRunState)
def read_pipeline_run(run_id: str) -> PipelineRunState:
    graph = _pipeline_graph()
    values = read_run(graph, run_id)
    if values is None:
        raise HTTPException(status_code=404, detail="Run not found")
    snapshot = graph.get_state({"configurable": {"thread_id": run_id}})
    return _pipeline_state(run_id, values, pending_gate_from_snapshot(snapshot))


@app.post("/v1/pipelines/runs/{run_id}/decisions", response_model=PipelineRunState)
def decide_pipeline_run(run_id: str, body: PipelineDecisionRequest) -> PipelineRunState:
    """Approve or reject the stage a paused pipeline run is waiting on."""
    graph = _pipeline_graph()
    values = read_run(graph, run_id)
    if values is None:
        raise HTTPException(status_code=404, detail="Run not found")
    snapshot = graph.get_state({"configurable": {"thread_id": run_id}})
    if pending_gate_from_snapshot(snapshot) is None:
        raise HTTPException(status_code=409, detail="Run is not waiting for a decision.")
    try:
        result = resume_run(graph, run_id, body.decision, body.note)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _pipeline_state(run_id, read_run(graph, run_id) or {}, pending_gate(result))
