from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from code_agent_boilerplate import api, deep_agent
from code_agent_boilerplate.config import Settings


class FakeAgent:
    """Pauses once on a write, then finishes once it gets decisions."""

    def __init__(self):
        self.resumed_with = None

    def invoke(self, payload, config):
        if isinstance(payload, dict):
            action = {"name": "write_file", "args": {"file_path": "/src/app.py"}}
            interrupt = SimpleNamespace(value={"action_requests": [action]})
            return {"__interrupt__": [interrupt], "messages": [SimpleNamespace(content="paused")]}
        self.resumed_with = payload.resume
        return {"messages": [SimpleNamespace(content="done")]}


@pytest.fixture
def env(tmp_path, monkeypatch):
    source = tmp_path / "repositories" / "svc" / "src"
    source.mkdir(parents=True)
    (source / "app.py").write_text("x = 1\n")
    settings = Settings(
        sandbox_source_root=tmp_path / "repositories",
        sandbox_work_root=tmp_path / "work",
        state_db_path=tmp_path / "state" / "state.db",
    )
    agent = FakeAgent()
    monkeypatch.setattr(api, "settings", settings)
    monkeypatch.setattr(deep_agent, "_build_agent", lambda s, w: agent)
    return TestClient(api.app, headers={"x-api-key": "test-key"}), agent


BODY = {
    "repository": {"id": "svc", "url": "git@example.com:o/svc.git", "allowed_edit_paths": ["src/"]},
    "request": "Change x.",
    "execute": True,
}


def _start(client):
    res = client.post("/v1/deep-agent/runs", json=BODY)
    assert res.status_code == 201
    return res.json()["run_id"]


def test_run_pauses_and_state_is_readable(env):
    client, _ = env
    run_id = _start(client)
    state = client.get(f"/v1/deep-agent/runs/{run_id}").json()
    assert state["status"] == "awaiting_approval"
    assert state["pending_actions"][0]["name"] == "write_file"


def test_approve_resumes_run(env):
    client, agent = env
    run_id = _start(client)
    res = client.post(f"/v1/deep-agent/runs/{run_id}/decisions", json={"decisions": [{"type": "approve"}]})
    assert res.status_code == 200
    assert res.json()["status"] == "complete"
    assert agent.resumed_with == {"decisions": [{"type": "approve"}]}


def test_reject_passes_message(env):
    client, agent = env
    run_id = _start(client)
    client.post(
        f"/v1/deep-agent/runs/{run_id}/decisions",
        json={"decisions": [{"type": "reject", "message": "no"}]},
    )
    assert agent.resumed_with["decisions"][0] == {"type": "reject", "message": "no"}


def test_edit_requires_edited_action(env):
    client, _ = env
    run_id = _start(client)
    res = client.post(f"/v1/deep-agent/runs/{run_id}/decisions", json={"decisions": [{"type": "edit"}]})
    assert res.status_code == 409


def test_wrong_decision_count_and_double_decide(env):
    client, _ = env
    run_id = _start(client)
    two = {"decisions": [{"type": "approve"}, {"type": "approve"}]}
    assert client.post(f"/v1/deep-agent/runs/{run_id}/decisions", json=two).status_code == 409
    one = {"decisions": [{"type": "approve"}]}
    assert client.post(f"/v1/deep-agent/runs/{run_id}/decisions", json=one).status_code == 200
    assert client.post(f"/v1/deep-agent/runs/{run_id}/decisions", json=one).status_code == 409


def test_unknown_run_is_404(env):
    client, _ = env
    assert client.get("/v1/deep-agent/runs/nope").status_code == 404
    res = client.post("/v1/deep-agent/runs/nope/decisions", json={"decisions": [{"type": "approve"}]})
    assert res.status_code == 404


def test_state_survives_restart(env, tmp_path):
    client, _ = env
    run_id = _start(client)
    fresh = deep_agent.get_run(run_id, api.settings)  # new store connection reads from disk
    assert fresh is not None and fresh.status == "awaiting_approval"
