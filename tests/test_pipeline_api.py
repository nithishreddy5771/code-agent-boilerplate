"""The pipeline endpoints pause, resume, and refuse to run without providers."""

import pytest
from fastapi.testclient import TestClient

from code_agent_boilerplate import api
from code_agent_boilerplate.config import Settings
from code_agent_boilerplate.pipeline import PipelineProviders


class Providers:
    def analyse(self, request: str) -> str:
        return "plan"

    def evaluate(self, request: str, plan: str) -> str:
        return "fine"

    def implement(self, plan: str, evaluation: str) -> list[dict[str, str]]:
        return [{"path": "src/app.py", "content": "x = 2\n"}]

    def run_tests(self, changes: list[dict[str, str]]) -> str:
        return "1 passed"

    def review(self, changes: list[dict[str, str]], output: str) -> str:
        return "looks fine"

    def open_draft_pr(self, changes: list[dict[str, str]], request: str) -> str:
        return "https://github.com/o/r/pull/4"


BODY = {
    "repository": {"id": "svc", "url": "git@example.com:o/svc.git", "allowed_edit_paths": ["src/"]},
    "request": "Change x.",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "settings", Settings(state_db_path=tmp_path / "state" / "state.db"))
    providers = Providers()
    api.configure_pipeline(
        PipelineProviders(
            analyse=providers.analyse,
            evaluate=providers.evaluate,
            implement=providers.implement,
            run_tests=providers.run_tests,
            review=providers.review,
            open_draft_pr=providers.open_draft_pr,
        )
    )
    yield TestClient(api.app, headers={"x-api-key": "test-key"})
    api._pipeline_providers = None


def test_without_providers_the_endpoint_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "settings", Settings(state_db_path=tmp_path / "state" / "state.db"))
    api._pipeline_providers = None
    client = TestClient(api.app, headers={"x-api-key": "test-key"})
    assert client.post("/v1/pipelines/runs", json=BODY).status_code == 409


def test_run_pauses_then_completes(client):
    created = client.post("/v1/pipelines/runs", json=BODY)
    assert created.status_code == 201
    run_id = created.json()["run_id"]
    assert created.json()["status"] == "awaiting_approval"
    assert created.json()["pending_gate"]["stage"] == "evaluate"

    assert client.get(f"/v1/pipelines/runs/{run_id}").json()["status"] == "awaiting_approval"

    client.post(f"/v1/pipelines/runs/{run_id}/decisions", json={"decision": "approve"})
    client.post(f"/v1/pipelines/runs/{run_id}/decisions", json={"decision": "approve"})
    final = client.post(f"/v1/pipelines/runs/{run_id}/decisions", json={"decision": "approve"})
    assert final.json()["status"] == "complete"
    assert final.json()["pr_url"] == "https://github.com/o/r/pull/4"


def test_reject_marks_the_run_rejected(client):
    run_id = client.post("/v1/pipelines/runs", json=BODY).json()["run_id"]
    decided = client.post(
        f"/v1/pipelines/runs/{run_id}/decisions",
        json={"decision": "reject", "note": "not now"},
    )
    assert decided.json()["status"] == "rejected"
    assert decided.json()["pr_url"] is None


def test_deciding_a_finished_run_is_a_conflict(client):
    run_id = client.post("/v1/pipelines/runs", json=BODY).json()["run_id"]
    client.post(f"/v1/pipelines/runs/{run_id}/decisions", json={"decision": "reject"})
    again = client.post(f"/v1/pipelines/runs/{run_id}/decisions", json={"decision": "approve"})
    assert again.status_code == 409


def test_unknown_run_is_404(client):
    assert client.get("/v1/pipelines/runs/nope").status_code == 404
