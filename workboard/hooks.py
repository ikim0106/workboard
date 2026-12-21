"""Record Claude Code and Codex hook events.

Hooks must stay fast and silent: anything printed to stdout from a
UserPromptSubmit hook is added to the conversation, and a failing hook can
interrupt the agent. Slow work (classification, terminal lookup) runs in a
detached background process.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable

from workboard import db, gitinfo, paths, procs

TOOLS = ("claude", "codex")
CLASSIFY_AT_PROMPTS = (1, 3)

Spawner = Callable[[str, str], None]
AgentFinder = Callable[[str], "procs.AgentProcess | None"]


def spawn_background(kind: str, session_id: str) -> None:
    subprocess.Popen(
        [sys.executable, str(paths.WB_SCRIPT), "_bg", kind, session_id],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def include_non_interactive() -> bool:
    return os.environ.get("WORKBOARD_INCLUDE_NONINTERACTIVE") == "1"


def in_ghostty() -> bool:
    return os.environ.get("TERM_PROGRAM", "").lower() == "ghostty"


class Recorder:
    def __init__(
        self,
        conn: sqlite3.Connection,
        spawn: Spawner = spawn_background,
        find_agent: AgentFinder | None = None,
        git: Callable[[str | None], gitinfo.GitInfo | None] = gitinfo.info,
        clock: Callable[[], float] = db.now,
        terminal_lookup: bool | None = None,
    ) -> None:
        self.conn = conn
        self.spawn = spawn
        self.find_agent = find_agent or (lambda tool: procs.find_agent(tool))
        self.git = git
        self.clock = clock
        self.terminal_lookup = in_ghostty() if terminal_lookup is None else terminal_lookup

    def handle(self, tool: str, payload: dict) -> None:
        if tool not in TOOLS:
            raise ValueError(f"unknown tool {tool!r}")
        event = payload.get("hook_event_name")
        native_id = payload.get("session_id")
        if not event or not native_id:
            return
        if payload.get("agent_id"):
            return  # a subagent's prompt, not the user's
        handler = {
            "SessionStart": self.on_start,
            "UserPromptSubmit": self.on_prompt,
            "Stop": self.on_stop,
            "Notification": self.on_notification,
            "PermissionRequest": self.on_permission,
            "SessionEnd": self.on_end,
        }.get(event)
        if handler is not None:
            handler(tool, native_id, payload)

    # Session bookkeeping

    def ensure_session(self, tool: str, native_id: str, payload: dict) -> sqlite3.Row | None:
        session_id = db.session_key(tool, native_id)
        row = db.get_session(self.conn, session_id)
        if row is not None:
            return None if row["ignored"] else row

        at = self.clock()
        agent = self.find_agent(tool)
        ignored = bool(agent and not agent.interactive and not include_non_interactive())
        cwd = payload.get("cwd")
        git = self.git(cwd)
        self.conn.execute(
            "INSERT INTO sessions (id, tool, native_id, ignored, cwd, repo, worktree, branch,"
            " pid, pid_comm, state, started_at, last_event_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                tool,
                native_id,
                int(ignored),
                cwd,
                git.repo if git else None,
                git.worktree if git else None,
                git.branch if git else None,
                agent.pid if agent else None,
                os.path.basename(agent.comm) if agent else None,
                db.STATE_IDLE,
                at,
                at,
            ),
        )
        row = db.get_session(self.conn, session_id)
        return None if ignored else row

    def refresh_git(self, session: sqlite3.Row, cwd: str | None) -> str | None:
        git = self.git(cwd or session["cwd"])
        if git is None:
            return session["branch"]
        self.conn.execute(
            "UPDATE sessions SET repo = ?, worktree = ?, branch = ? WHERE id = ?",
            (git.repo, git.worktree, git.branch, session["id"]),
        )
        return git.branch

    def touch(self, session: sqlite3.Row, branch: str | None, at: float) -> None:
        if session["workstream_id"]:
            db.touch_workstream(self.conn, session["workstream_id"], branch, at)

    def close_open_turn(self, session_id: str, message: str | None, at: float) -> None:
        turn = self.conn.execute(
            "SELECT id FROM turns WHERE session_id = ? AND ended_at IS NULL ORDER BY started_at DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        if turn is None:
            if message:
                # An asynchronous Stop can land after SessionEnd already closed the turn.
                self.conn.execute(
                    "UPDATE turns SET last_assistant_message = ? WHERE id = ("
                    " SELECT id FROM turns WHERE session_id = ? ORDER BY started_at DESC LIMIT 1)"
                    " AND last_assistant_message IS NULL",
                    (db.clip(message), session_id),
                )
            return
        self.conn.execute(
            "UPDATE turns SET ended_at = ?, last_assistant_message = COALESCE(?, last_assistant_message)"
            " WHERE id = ?",
            (at, db.clip(message), turn["id"]),
        )

    # Events

    def on_start(self, tool: str, native_id: str, payload: dict) -> None:
        session = self.ensure_session(tool, native_id, payload)
        if session is None:
            return
        at = self.clock()
        agent = self.find_agent(tool)  # a resumed session runs in a new process
        self.conn.execute(
            "UPDATE sessions SET state = ?, ended_at = NULL, last_event_at = ?,"
            " pid = COALESCE(?, pid), pid_comm = COALESCE(?, pid_comm) WHERE id = ?",
            (
                db.STATE_IDLE,
                at,
                agent.pid if agent else None,
                os.path.basename(agent.comm) if agent else None,
                session["id"],
            ),
        )

    def on_prompt(self, tool: str, native_id: str, payload: dict) -> None:
        session = self.ensure_session(tool, native_id, payload)
        if session is None:
            return
        at = self.clock()
        if session["state"] == db.STATE_ENDED:
            agent = self.find_agent(tool)
            if agent is not None:
                self.conn.execute(
                    "UPDATE sessions SET pid = ?, pid_comm = ?, ended_at = NULL WHERE id = ?",
                    (agent.pid, os.path.basename(agent.comm), session["id"]),
                )
        self.close_open_turn(session["id"], None, at)
        self.conn.execute(
            "INSERT INTO turns (session_id, started_at, prompt) VALUES (?, ?, ?)",
            (session["id"], at, db.clip(payload.get("prompt"))),
        )
        count = session["prompt_count"] + 1
        branch = self.refresh_git(session, payload.get("cwd"))
        self.conn.execute(
            "UPDATE sessions SET prompt_count = ?, state = ?, last_event_at = ? WHERE id = ?",
            (count, db.STATE_WORKING, at, session["id"]),
        )
        self.touch(session, branch, at)

        if session["assignment"] in (db.ASSIGN_PENDING, db.ASSIGN_UNSORTED) and count in CLASSIFY_AT_PROMPTS:
            self.spawn("classify", session["id"])
        if self.terminal_lookup:
            self.spawn("terminal", session["id"])

    def on_stop(self, tool: str, native_id: str, payload: dict) -> None:
        session = self.ensure_session(tool, native_id, payload)
        if session is None:
            return
        at = self.clock()
        message = payload.get("last_assistant_message")
        if message is None and payload.get("transcript_path"):
            message = last_assistant_text(payload["transcript_path"])
        self.close_open_turn(session["id"], message, at)
        branch = self.refresh_git(session, payload.get("cwd"))
        self.conn.execute(
            "UPDATE sessions SET state = ?, last_event_at = ? WHERE id = ? AND state != ?",
            (db.STATE_IDLE, at, session["id"], db.STATE_ENDED),
        )
        self.touch(session, branch, at)

    def on_notification(self, tool: str, native_id: str, payload: dict) -> None:
        kind = payload.get("notification_type") or ""
        message = (payload.get("message") or "").lower()
        if kind == "permission_prompt" or (not kind and ("permission" in message or "approval" in message)):
            self.mark_needs_input(tool, native_id, payload)

    def on_permission(self, tool: str, native_id: str, payload: dict) -> None:
        self.mark_needs_input(tool, native_id, payload)

    def mark_needs_input(self, tool: str, native_id: str, payload: dict) -> None:
        session = self.ensure_session(tool, native_id, payload)
        if session is None:
            return
        self.conn.execute(
            "UPDATE sessions SET state = ?, last_event_at = ? WHERE id = ? AND state != ?",
            (db.STATE_NEEDS_INPUT, self.clock(), session["id"], db.STATE_ENDED),
        )

    def on_end(self, tool: str, native_id: str, payload: dict) -> None:
        session_id = db.session_key(tool, native_id)
        session = db.get_session(self.conn, session_id)
        if session is None or session["ignored"]:
            return
        at = self.clock()
        message = None
        if tool == "claude" and payload.get("transcript_path"):
            missing = self.conn.execute(
                "SELECT 1 FROM turns WHERE session_id = ? AND last_assistant_message IS NULL"
                " AND id = (SELECT id FROM turns WHERE session_id = ? ORDER BY started_at DESC LIMIT 1)",
                (session_id, session_id),
            ).fetchone()
            if missing:
                message = last_assistant_text(payload["transcript_path"])
        self.close_open_turn(session_id, message, at)
        self.conn.execute(
            "UPDATE sessions SET state = ?, ended_at = ?, last_event_at = ? WHERE id = ?",
            (db.STATE_ENDED, at, at, session_id),
        )


def last_assistant_text(transcript_path: str, tail_bytes: int = 512 * 1024) -> str | None:
    """Read the newest assistant text from a Claude Code transcript (JSONL)."""
    try:
        with open(transcript_path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - tail_bytes))
            lines = handle.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") != "assistant":
            continue
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, str) and content.strip():
            return content
        if isinstance(content, list):
            texts = [block.get("text", "") for block in content if isinstance(block, dict) and block.get("type") == "text"]
            text = "\n".join(t for t in texts if t.strip())
            if text:
                return text
    return None


def run_hook(tool: str, stdin_text: str) -> None:
    payload = json.loads(stdin_text) if stdin_text.strip() else {}
    if os.environ.get("WORKBOARD_DEBUG") == "1":
        from workboard import logs

        logs.write(f"hook {tool} {payload.get('hook_event_name')} fields={sorted(payload)}")
    conn = db.connect()
    try:
        Recorder(conn).handle(tool, payload)
    finally:
        conn.close()
