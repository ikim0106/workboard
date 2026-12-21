from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from workboard import db, gitinfo, procs
from workboard.config import Config, LLMConfig
from workboard.hooks import Recorder


class Clock:
    def __init__(self, start: float) -> None:
        self.value = start

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> float:
        self.value += seconds
        return self.value


class StoreTestCase(unittest.TestCase):
    """A fresh store in a temporary WORKBOARD_HOME for every test."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"WORKBOARD_HOME": self.tmp.name, "WORKBOARD_CONFIG": str(Path(self.tmp.name) / "none.toml")}
        self.saved_env = {key: os.environ.get(key) for key in self.env}
        os.environ.update(self.env)
        self.addCleanup(self.restore_env)
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        self.spawned: list[tuple[str, str]] = []
        self.agent = procs.AgentProcess(pid=4242, comm="/usr/local/bin/claude", args="claude")
        self.git_info = gitinfo.GitInfo(repo="/src/app", worktree="/src/app", branch="main")
        self.clock = Clock(1_700_000_000.0)

    def restore_env(self) -> None:
        for key, value in self.saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def recorder(self, terminal_lookup: bool = False) -> Recorder:
        return Recorder(
            self.conn,
            spawn=lambda kind, sid: self.spawned.append((kind, sid)),
            find_agent=lambda tool: self.agent,
            git=lambda cwd: self.git_info,
            clock=self.clock,
            terminal_lookup=terminal_lookup,
        )

    def event(self, tool: str, event: str, session: str, **extra) -> None:
        payload = {"hook_event_name": event, "session_id": session, "cwd": "/src/app", **extra}
        self.recorder().handle(tool, payload)


def llm_config() -> Config:
    return Config(llm=LLMConfig(base_url="http://model.invalid/v1", classify_model="m", digest_model="m", api_key_env="X"))
