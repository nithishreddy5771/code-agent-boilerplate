"""A run that fails, loops or hangs is recorded as failed, never as finished."""

import time

from code_agent_boilerplate import deep_agent
from code_agent_boilerplate.config import Settings
from code_agent_boilerplate.models import DeepAgentRunRequest

BODY = {
    "repository": {"id": "svc", "url": "git@example.com:o/svc.git", "allowed_edit_paths": ["src/"]},
    "request": "Change x.",
    "execute": True,
}


def _settings(tmp_path, **overrides) -> Settings:
    source = tmp_path / "repositories" / "svc" / "src"
    source.mkdir(parents=True, exist_ok=True)
    (source / "app.py").write_text("x = 1\n")
    return Settings(
        sandbox_source_root=tmp_path / "repositories",
        sandbox_work_root=tmp_path / "work",
        state_db_path=tmp_path / "state" / "state.db",
        **overrides,
    )


def test_a_prepared_run_is_only_queued(tmp_path):
    settings = _settings(tmp_path)
    _, state = deep_agent.prepare_run(DeepAgentRunRequest(**BODY), settings)
    assert state.status == "queued"
    assert deep_agent.get_run(state.run_id, settings).status == "queued"


def test_a_provider_failure_is_recorded_on_the_run(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    request = DeepAgentRunRequest(**BODY)
    _, state = deep_agent.prepare_run(request, settings)

    def boom(settings, workspace):
        raise RuntimeError("bedrock unavailable")

    monkeypatch.setattr(deep_agent, "_build_agent", boom)
    result = deep_agent.execute_run(state, request, settings)
    assert result.status == "failed"
    assert "bedrock unavailable" in result.error
    assert deep_agent.get_run(state.run_id, settings).status == "failed"


def test_a_hanging_run_times_out(tmp_path, monkeypatch):
    settings = _settings(tmp_path, max_run_seconds=0.05)
    request = DeepAgentRunRequest(**BODY)
    _, state = deep_agent.prepare_run(request, settings)

    class SlowAgent:
        def invoke(self, payload, config):
            time.sleep(0.5)
            return {"messages": []}

    monkeypatch.setattr(deep_agent, "_build_agent", lambda s, w: SlowAgent())
    result = deep_agent.execute_run(state, request, settings)
    assert result.status == "failed"
    assert "exceeded" in result.error


def test_the_step_budget_stops_a_runaway_loop(tmp_path, monkeypatch):
    settings = _settings(tmp_path, max_agent_steps=1)
    request = DeepAgentRunRequest(**BODY)
    _, state = deep_agent.prepare_run(request, settings)

    class LoopingAgent:
        def invoke(self, payload, config):
            for callback in config["callbacks"]:
                callback.on_llm_start()
                callback.on_llm_start()
            return {"messages": []}

    monkeypatch.setattr(deep_agent, "_build_agent", lambda s, w: LoopingAgent())
    result = deep_agent.execute_run(state, request, settings)
    assert result.status == "failed"
    assert "model calls" in result.error
