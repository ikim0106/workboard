"""Repository, worktree and branch for a session's folder."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class GitInfo:
    repo: str  # main checkout of the repository, shared by all its worktrees
    worktree: str
    branch: str

    @property
    def repo_name(self) -> str:
        return os.path.basename(self.repo)


def info(cwd: str | None) -> GitInfo | None:
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        result = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel", "--git-common-dir", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = result.stdout.strip().splitlines()
    if result.returncode != 0 or len(lines) < 3:
        return None
    toplevel, common_dir, branch = lines[0], lines[1], lines[2]
    common_dir = os.path.realpath(os.path.join(cwd, common_dir))
    repo = os.path.dirname(common_dir) if os.path.basename(common_dir) == ".git" else common_dir
    return GitInfo(repo=repo, worktree=os.path.realpath(toplevel), branch=branch)


def repo_name(path: str | None) -> str:
    return os.path.basename(path) if path else "—"
