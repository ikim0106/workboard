"""Find the agent process behind a hook, and check which agents are still alive."""

from __future__ import annotations

import os
import shlex
import subprocess
from dataclasses import dataclass

NON_INTERACTIVE_SUBCOMMANDS = {"codex": {"exec", "e", "review"}}
NON_INTERACTIVE_FLAGS = {"claude": {"-p", "--print"}}


@dataclass(frozen=True)
class AgentProcess:
    pid: int
    comm: str
    args: str

    @property
    def interactive(self) -> bool:
        try:
            tokens = shlex.split(self.args)
        except ValueError:
            tokens = self.args.split()
        if not tokens:
            return True
        name = os.path.basename(self.comm)
        markers = NON_INTERACTIVE_FLAGS.get(name, set()) | NON_INTERACTIVE_SUBCOMMANDS.get(name, set())
        # Options can take values (`codex -m model exec`), so look at every argument.
        return not (set(tokens[1:]) & markers)


def process_table() -> dict[int, tuple[int, str]]:
    """Map pid -> (ppid, command name) for every process."""
    result = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, timeout=5
    )
    table: dict[int, tuple[int, str]] = {}
    for line in result.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        try:
            table[int(parts[0])] = (int(parts[1]), parts[2])
        except ValueError:
            continue
    return table


def process_args(pid: int) -> str:
    result = subprocess.run(
        ["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True, timeout=5
    )
    return result.stdout.strip()


def matches_tool(comm: str, tool: str) -> bool:
    return os.path.basename(comm) == tool


def find_agent(tool: str, start_pid: int | None = None, max_depth: int = 8) -> AgentProcess | None:
    """Walk up from the hook process to the claude or codex process that ran it."""
    table = process_table()
    pid = start_pid or os.getppid()
    for _ in range(max_depth):
        entry = table.get(pid)
        if entry is None:
            return None
        ppid, comm = entry
        if matches_tool(comm, tool):
            return AgentProcess(pid=pid, comm=comm, args=process_args(pid))
        if ppid <= 1:
            return None
        pid = ppid
    return None


def alive(sessions: list, table: dict[int, tuple[int, str]] | None = None) -> set[str]:
    """Return the ids of sessions whose recorded agent process is still running."""
    table = table if table is not None else process_table()
    live = set()
    for session in sessions:
        pid = session["pid"]
        if not pid:
            continue
        entry = table.get(pid)
        if entry and os.path.basename(entry[1]) == (session["pid_comm"] or session["tool"]):
            live.add(session["id"])
    return live
