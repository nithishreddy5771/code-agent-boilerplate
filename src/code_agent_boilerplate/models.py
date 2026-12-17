"""Public contracts for a safe code-agent run."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class RunStage(StrEnum):
    ANALYSE = "analyse"
    EVALUATE = "evaluate"
    IMPLEMENT = "implement"
    TEST = "test"
    REVIEW = "review"
    DRAFT_PR = "draft_pr"


class RepositoryContract(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]*$")
    url: str
    default_branch: str = "main"
    allowed_edit_paths: list[str] = Field(min_length=1)


class CreateRunRequest(BaseModel):
    repository: RepositoryContract
    request: str = Field(min_length=1, max_length=20_000)
    issue_url: str | None = None


class RunPlan(BaseModel):
    run_id: str
    status: str
    repository: str
    human_gates: list[RunStage]
    next_stage: RunStage
    safety_notes: list[str]


class DeepAgentRunRequest(BaseModel):
    """A Deep Agent request rooted at a repository below the configured source root."""

    repository: RepositoryContract
    request: str = Field(min_length=1, max_length=20_000)
    execute: bool = False


class DeepAgentRunResponse(BaseModel):
    run_id: str
    status: str
    workspace: str
    model: str
    output: str | None = None
    approval_required_for: list[str]


class ApprovalDecision(BaseModel):
    """One human decision for one pending write, matched to the request by position."""

    type: Literal["approve", "edit", "reject"]
    edited_action: dict[str, Any] | None = None
    message: str | None = None


class DecisionRequest(BaseModel):
    decisions: list[ApprovalDecision] = Field(min_length=1)


class RunState(BaseModel):
    run_id: str
    status: str
    workspace: str
    pending_actions: list[dict[str, Any]] = []
    output: str | None = None
    error: str | None = None


class PipelineDecisionRequest(BaseModel):
    """One human decision at one pipeline gate."""

    decision: Literal["approve", "reject"]
    note: str | None = None


class PipelineRunState(BaseModel):
    """A pipeline run as the API reports it."""

    run_id: str
    stage: str
    status: Literal["awaiting_approval", "rejected", "complete"]
    pending_gate: dict[str, Any] | None = None
    plan: str | None = None
    evaluation: str | None = None
    changes: list[dict[str, str]] = []
    test_output: str | None = None
    review: str | None = None
    pr_url: str | None = None
