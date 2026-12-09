"""HTTP entry point for the boilerplate."""

from fastapi import FastAPI, HTTPException

from . import __version__
from .config import settings
from .deep_agent import DeepAgentUnavailable, decide_run, get_run, run_deep_agent
from .models import (
    CreateRunRequest,
    DecisionRequest,
    DeepAgentRunRequest,
    DeepAgentRunResponse,
    RunPlan,
    RunState,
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
