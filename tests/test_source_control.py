"""Source control stays inside the workspace and never leaks the token."""

import subprocess

import pytest

from code_agent_boilerplate.source_control import (
    GitHubSourceControl,
    SourceControlError,
    parse_repository,
)


def _git(cwd, *args) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    _git(work, "config", "user.name", "tester")
    _git(work, "config", "user.email", "tester@example.com")
    (work / "app.py").write_text("x = 1\n")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "init")
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    return work, bare


def test_parse_repository_variants():
    assert parse_repository("https://github.com/o/r.git") == ("o", "r")
    assert parse_repository("https://github.com/o/r") == ("o", "r")
    assert parse_repository("git@github.com:o/r.git") == ("o", "r")
    with pytest.raises(SourceControlError):
        parse_repository("https://github.com/only-owner")


def test_write_changes_refuses_paths_outside_the_workspace(repo):
    work, _ = repo
    control = GitHubSourceControl(workspace=work, repository_url="https://github.com/o/r", token="t")
    with pytest.raises(SourceControlError):
        control.write_changes([{"path": "../escape.py", "content": "x"}])
    with pytest.raises(SourceControlError):
        control.write_changes([{"path": "/etc/passwd", "content": "x"}])
    assert control.write_changes([{"path": "src/new.py", "content": "y = 2\n"}]) == ["src/new.py"]
    assert (work / "src" / "new.py").read_text() == "y = 2\n"


def test_commit_branch_then_push_to_a_remote(repo):
    work, bare = repo
    control = GitHubSourceControl(workspace=work, repository_url="https://github.com/o/r", token="t")
    control.write_changes([{"path": "src/app.py", "content": "x = 2\n"}])
    sha = control.commit_branch("agent/change", "Apply the change")
    assert len(sha.strip()) == 40
    control.push("agent/change", remote_url=str(bare))
    assert "Apply the change" in _git(bare, "log", "--oneline", "agent/change")


def test_draft_pull_request_payload(repo):
    work, _ = repo
    seen = {}

    def poster(path, payload):
        seen["path"] = path
        seen["payload"] = payload
        return {"html_url": "https://github.com/o/r/pull/3"}

    control = GitHubSourceControl(
        workspace=work,
        repository_url="git@github.com:o/r.git",
        token="tok",
        poster=poster,
    )
    url = control.open_draft_pull_request("agent/change", "Title", "Body")
    assert url == "https://github.com/o/r/pull/3"
    assert seen["path"] == "/repos/o/r/pulls"
    assert seen["payload"]["draft"] is True
    assert seen["payload"]["head"] == "agent/change"
    assert seen["payload"]["base"] == "main"


def test_git_failure_redacts_the_token(repo):
    work, _ = repo
    secret = "supersecret-token"

    def runner(args, **kwargs):
        message = f"fatal: cannot read https://x-access-token:{secret}@github.com/o/r.git"
        return subprocess.CompletedProcess(args, 1, "", message)

    control = GitHubSourceControl(
        workspace=work, repository_url="https://github.com/o/r", token=secret, runner=runner
    )
    with pytest.raises(SourceControlError) as failure:
        control.push("agent/change")
    assert secret not in str(failure.value)
    assert "***" in str(failure.value)
