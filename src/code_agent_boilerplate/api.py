"""HTTP entry point for the boilerplate."""

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request

from . import __version__
from .config import settings
from .deep_agent import (
    DeepAgentUnavailable,
    decide_run,
    execute_run,
    get_run,
    prepare_run,
)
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
from .observability import configure_logging, init_tracing
from .pipeline import (
    PipelineProviders,
    build_pipeline,
    pending_gate,
    pending_gate_from_snapshot,
    read_run,
    resume_run,
    start_run,
)
from .runner import build_executor
from .security import RateLimited, RateLimiter
from .workflow import plan_run


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Set up logging and tracing once, before the first request."""
    configure_logging(settings.log_level)
    init_tracing(settings.otel_endpoint)
    yield


app = FastAPI(title=settings.code_agent_name, version=__version__, lifespan=lifespan)

# Every route that can spend money or touch a repository sits behind these two
# checks, and the API fails closed: with no key configured it refuses to run.
_executor: Any = None
_limiter: RateLimiter | None = None
_limiter_settings: tuple[int, int] | None = None


def configure_executor(executor: Any) -> None:
    """Replace the run executor, for example with a bounded thread pool."""
    global _executor
    _executor = executor


def _run_executor() -> Any:
    global _executor
    if _executor is None:
        _executor = build_executor(settings.max_workers)
    return _executor


def _rate_limiter() -> RateLimiter:
    global _limiter, _limiter_settings
    key = (settings.rate_limit_per_minute, id(settings))
    if _limiter is None or _limiter_settings != key:
        _limiter = RateLimiter(settings.rate_limit_per_minute)
        _limiter_settings = key
    return _limiter


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """No configured key means no access, not open access."""
    if not settings.api_key:
        raise HTTPException(status_code=503, detail="API key is not configured.")
    if not secrets.compare_digest(x_api_key or "", settings.api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing API key.")


def guard(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    """Auth and rate limit for one request."""
    require_api_key(x_api_key)
    try:
        _rate_limiter().check(request.client.host if request.client else "unknown")
    except RateLimited as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "environment": settings.code_agent_env, "version": __version__}


@app.post("/v1/runs", response_model=RunPlan, status_code=201, dependencies=[Depends(guard)])
def create_run(request: CreateRunRequest) -> RunPlan:
    return plan_run(request)


@app.post(
    "/v1/deep-agent/runs",
    response_model=DeepAgentRunResponse,
    status_code=201,
    dependencies=[Depends(guard)],
)
def create_deep_agent_run(request: DeepAgentRunRequest) -> DeepAgentRunResponse:
    """Stage the run, then execute it off the request. Live Bedrock is opt-in."""
    try:
        response, state = prepare_run(request, settings)
    except (DeepAgentUnavailable, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if request.execute:
        _run_executor().submit(execute_run, state, request, settings)
    return response


@app.get(
    "/v1/deep-agent/runs/{run_id}", response_model=RunState, dependencies=[Depends(guard)]
)
def read_deep_agent_run(run_id: str) -> RunState:
    state = get_run(run_id, settings)
    if state is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return state


@app.post(
    "/v1/deep-agent/runs/{run_id}/decisions",
    response_model=RunState,
    dependencies=[Depends(guard)],
)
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


@app.post(
    "/v1/pipelines/runs",
    response_model=PipelineRunState,
    status_code=201,
    dependencies=[Depends(guard)],
)
def create_pipeline_run(request: CreateRunRequest) -> PipelineRunState:
    """Start a gated pipeline run; it stops at the first human gate."""
    graph = _pipeline_graph()
    run_id = str(uuid4())
    result = start_run(graph, run_id, request.request, request.repository.id)
    return _pipeline_state(run_id, read_run(graph, run_id) or {}, pending_gate(result))


@app.get(
    "/v1/pipelines/runs/{run_id}",
    response_model=PipelineRunState,
    dependencies=[Depends(guard)],
)
def read_pipeline_run(run_id: str) -> PipelineRunState:
    graph = _pipeline_graph()
    values = read_run(graph, run_id)
    if values is None:
        raise HTTPException(status_code=404, detail="Run not found")
    snapshot = graph.get_state({"configurable": {"thread_id": run_id}})
    return _pipeline_state(run_id, values, pending_gate_from_snapshot(snapshot))


@app.post(
    "/v1/pipelines/runs/{run_id}/decisions",
    response_model=PipelineRunState,
    dependencies=[Depends(guard)],
)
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
