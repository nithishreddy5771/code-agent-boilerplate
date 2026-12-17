import os

import pytest

from code_agent_boilerplate.config import Settings
from code_agent_boilerplate.models import RepositoryContract
from code_agent_boilerplate.sandbox import SandboxError, create_sandbox


def _setup(tmp_path):
    source_root = tmp_path / "repositories"
    repo = source_root / "svc"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("ok = True\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("outside-secret\n")
    settings = Settings(sandbox_source_root=source_root, sandbox_work_root=tmp_path / "work")
    return repo, outside, settings


def _contract(*paths):
    return RepositoryContract(id="svc", url="git@example.com:o/svc.git", allowed_edit_paths=list(paths))


def test_symlinked_file_inside_allowed_dir_is_not_copied(tmp_path):
    repo, outside, settings = _setup(tmp_path)
    os.symlink(outside / "secret.txt", repo / "src" / "link.txt")
    ws = create_sandbox(_contract("src/"), settings)
    assert (ws / "src" / "app.py").is_file()
    assert not (ws / "src" / "link.txt").exists()
    assert not (ws / "src" / "link.txt").is_symlink()


def test_symlinked_directory_inside_allowed_dir_is_not_copied(tmp_path):
    repo, outside, settings = _setup(tmp_path)
    os.symlink(outside, repo / "src" / "linkdir")
    ws = create_sandbox(_contract("src/"), settings)
    assert not (ws / "src" / "linkdir").exists()
    assert not any("outside-secret" in p.read_text() for p in ws.rglob("*") if p.is_file())


def test_allowed_path_that_is_a_symlink_outside_repo_is_rejected(tmp_path):
    repo, outside, settings = _setup(tmp_path)
    os.symlink(outside, repo / "evil")
    with pytest.raises(SandboxError):
        create_sandbox(_contract("evil"), settings)


def test_allowed_path_symlink_within_repo_is_skipped(tmp_path):
    repo, _, settings = _setup(tmp_path)
    os.symlink(repo / "src", repo / "alias")
    ws = create_sandbox(_contract("alias"), settings)
    assert not (ws / "alias").exists()
