"""The pipeline walks its stages in order and stops at every human gate."""

from code_agent_boilerplate.config import Settings
from code_agent_boilerplate.pipeline import (
    PipelineProviders,
    build_pipeline,
    pending_gate,
    read_run,
    resume_run,
    start_run,
)


class Providers:
    """Records which provider calls the graph actually made."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def analyse(self, request: str) -> str:
        self.calls.append("analyse")
        return f"plan for: {request}"

    def evaluate(self, request: str, plan: str) -> str:
        self.calls.append("evaluate")
        return "small, safe change"

    def implement(self, plan: str, evaluation: str) -> list[dict[str, str]]:
        self.calls.append("implement")
        return [{"path": "src/app.py", "content": "x = 2\n"}]

    def run_tests(self, changes: list[dict[str, str]]) -> str:
        self.calls.append("test")
        return "1 passed"

    def review(self, changes: list[dict[str, str]], output: str) -> str:
        self.calls.append("review")
        return "looks fine"

    def open_draft_pr(self, changes: list[dict[str, str]], request: str) -> str:
        self.calls.append("draft_pr")
        return "https://github.com/o/r/pull/2"


def _settings(tmp_path) -> Settings:
    return Settings(state_db_path=tmp_path / "state" / "state.db")


def _graph(tmp_path, providers: Providers):
    return build_pipeline(
        PipelineProviders(
            analyse=providers.analyse,
            evaluate=providers.evaluate,
            implement=providers.implement,
            run_tests=providers.run_tests,
            review=providers.review,
            open_draft_pr=providers.open_draft_pr,
        ),
        _settings(tmp_path),
    )


def test_first_gate_stops_before_evaluating(tmp_path):
    providers = Providers()
    graph = _graph(tmp_path, providers)
    result = start_run(graph, "run-1", "change x", "svc")
    gate = pending_gate(result)
    assert gate is not None and gate["stage"] == "evaluate"
    assert gate["payload"]["plan"] == "plan for: change x"
    assert providers.calls == ["analyse"]
    assert read_run(graph, "run-1")["stage"] == "analyse"


def test_approving_every_gate_reaches_the_draft_pr(tmp_path):
    providers = Providers()
    graph = _graph(tmp_path, providers)

    result = start_run(graph, "run-2", "change x", "svc")
    assert pending_gate(result)["stage"] == "evaluate"

    result = resume_run(graph, "run-2", "approve")
    assert pending_gate(result)["stage"] == "implement"
    assert providers.calls == ["analyse", "evaluate"]

    result = resume_run(graph, "run-2", "approve")
    assert pending_gate(result)["stage"] == "draft_pr"
    assert providers.calls == ["analyse", "evaluate", "implement", "test", "review"]
    assert pending_gate(result)["payload"]["test_output"] == "1 passed"

    result = resume_run(graph, "run-2", "approve")
    assert pending_gate(result) is None
    state = read_run(graph, "run-2")
    assert state["pr_url"] == "https://github.com/o/r/pull/2"
    assert providers.calls[-1] == "draft_pr"


def test_rejecting_a_gate_stops_the_run(tmp_path):
    providers = Providers()
    graph = _graph(tmp_path, providers)
    start_run(graph, "run-3", "change x", "svc")
    resume_run(graph, "run-3", "approve")

    result = resume_run(graph, "run-3", "reject", "too risky")
    assert pending_gate(result) is None
    state = read_run(graph, "run-3")
    assert state["stage"] == "rejected"
    assert state["note"] == "too risky"
    assert "draft_pr" not in providers.calls


def test_a_paused_run_survives_a_restart(tmp_path):
    providers = Providers()
    start_run(_graph(tmp_path, providers), "run-4", "change x", "svc")

    # A second graph on the same state database resumes the run from its checkpoint.
    restarted = _graph(tmp_path, providers)
    result = resume_run(restarted, "run-4", "approve")
    assert pending_gate(result)["stage"] == "implement"
    assert providers.calls == ["analyse", "evaluate"]


def test_unknown_run_has_no_state(tmp_path):
    assert read_run(_graph(tmp_path, Providers()), "missing") is None
