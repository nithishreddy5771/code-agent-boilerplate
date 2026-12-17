"""GitHub source control: commit a branch, push it, open a draft pull request.

The token never reaches the git config, a log line or an error message: pushes use
a one-off credential URL and every failure message is redacted before it is raised.
"""

from __future__ import annotations

import json
import subprocess
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


class SourceControlError(RuntimeError):
    """A git or GitHub operation failed."""


def parse_repository(url: str) -> tuple[str, str]:
    """Return ``(owner, name)`` for an https or ssh GitHub URL."""
    raw = url.strip()
    if raw.startswith("git@"):
        _, _, path = raw.partition(":")
    else:
        path = urlparse(raw).path
    parts = [part for part in path.strip("/").split("/") if part]
    if len(parts) < 2:
        raise SourceControlError(f"Cannot read an owner and a name from {url!r}")
    name = parts[1].removesuffix(".git")
    return parts[0], name


@dataclass
class GitHubSourceControl:
    """Commit the workspace to a branch, push it, and open a draft pull request."""

    workspace: Path
    repository_url: str
    token: str
    api_url: str = "https://api.github.com"
    author_name: str = "code-agent"
    author_email: str = "code-agent@users.noreply.github.com"
    base_branch: str = "main"
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run
    poster: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None

    # -- files ---------------------------------------------------------------

    def write_changes(self, changes: Sequence[dict[str, str]]) -> list[str]:
        """Write ``{"path", "content"}`` changes inside the workspace.

        A path that resolves outside the workspace is refused, because the model
        that produced it is not trusted to stay in bounds.
        """
        root = Path(self.workspace).expanduser().resolve()
        written: list[str] = []
        for change in changes:
            relative = Path(change["path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise SourceControlError(f"Refusing a path outside the workspace: {change['path']!r}")
            target = (root / relative).resolve()
            if root not in target.parents and target != root:
                raise SourceControlError(f"Refusing a path outside the workspace: {change['path']!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(change["content"])
            written.append(str(relative))
        return written

    # -- git -----------------------------------------------------------------

    def commit_branch(self, branch: str, message: str) -> str:
        """Create ``branch`` in the workspace, commit everything, return the commit sha."""
        self._git("checkout", "-b", branch)
        self._git("add", "-A")
        self._git(
            "-c",
            f"user.name={self.author_name}",
            "-c",
            f"user.email={self.author_email}",
            "commit",
            "-m",
            message,
        )
        return self._git("rev-parse", "HEAD").strip()

    def push(self, branch: str, remote_url: str | None = None) -> None:
        """Push ``branch`` to the remote, using a one-off credential URL by default."""
        url = remote_url or self._credential_url()
        self._git("push", url, f"{branch}:refs/heads/{branch}")

    # -- GitHub --------------------------------------------------------------

    def open_draft_pull_request(
        self, branch: str, title: str, body: str, base: str | None = None
    ) -> str:
        """Open a draft pull request and return its HTML URL."""
        owner, name = parse_repository(self.repository_url)
        payload = {
            "title": title,
            "head": branch,
            "base": base or self.base_branch,
            "body": body,
            "draft": True,
        }
        response = self._post(f"/repos/{owner}/{name}/pulls", payload)
        url = response.get("html_url")
        if not url:
            raise SourceControlError("GitHub did not return a pull request URL.")
        return str(url)

    # -- internals -----------------------------------------------------------

    def _credential_url(self) -> str:
        owner, name = parse_repository(self.repository_url)
        return f"https://x-access-token:{self.token}@github.com/{owner}/{name}.git"

    def _redact(self, text: str) -> str:
        return text.replace(self.token, "***") if self.token else text

    def _git(self, *args: str) -> str:
        completed = self.runner(
            ["git", *args],
            cwd=str(self.workspace),
            capture_output=True,
            text=True,
        )
        if completed.returncode != 0:
            raise SourceControlError(
                self._redact(f"git {' '.join(args[:2])} failed: {completed.stderr.strip()}")
            )
        return completed.stdout

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.poster is not None:
            return self.poster(path, payload)
        request = urllib.request.Request(
            f"{self.api_url}{path}",
            data=json.dumps(payload).encode(),
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())
