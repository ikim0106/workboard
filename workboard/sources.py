"""Read what Claude Code and Codex already know about their sessions.

Claude Code keeps a registry of running sessions (one JSON file per process)
and a transcript per session. Codex keeps a name index of its threads and a
rollout log per thread. Workboard reads these files; it never writes them.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

PROMPT_MARKERS_TO_SKIP = ("<", "# AGENTS.md", "Caveat:")
RUNNING_KINDS = ("interactive", "bg")


def claude_home() -> Path:
    return Path(os.environ.get("WORKBOARD_CLAUDE_HOME") or Path.home() / ".claude")


def codex_home() -> Path:
    return Path(os.environ.get("WORKBOARD_CODEX_HOME") or Path.home() / ".codex")


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def parse_time(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def is_real_prompt(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and not stripped.startswith(PROMPT_MARKERS_TO_SKIP)


def read_jsonl(path: Path):
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


# Claude Code


@dataclass(frozen=True)
class RunningClaude:
    pid: int
    session_id: str
    cwd: str
    kind: str
    name: str | None
    status: str | None


def running_claude() -> list[RunningClaude]:
    sessions = []
    for path in (claude_home() / "sessions").glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        pid = data.get("pid")
        if not isinstance(pid, int) or not data.get("sessionId") or data.get("kind") not in RUNNING_KINDS:
            continue
        if not pid_alive(pid):
            continue
        sessions.append(
            RunningClaude(
                pid=pid,
                session_id=data["sessionId"],
                cwd=data.get("cwd") or "",
                kind=data["kind"],
                name=data.get("name"),
                status=data.get("status"),
            )
        )
    return sessions


def claude_transcript(session_id: str) -> Path | None:
    return next(iter((claude_home() / "projects").glob(f"*/{session_id}.jsonl")), None)


def claude_prompts(path: Path) -> list[tuple[float | None, str]]:
    prompts = []
    for entry in read_jsonl(path):
        if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        if isinstance(content, list):
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            content = "\n".join(texts) if texts else None
        if isinstance(content, str) and is_real_prompt(content):
            prompts.append((parse_time(entry.get("timestamp")), content))
    return prompts


def claude_title(path: Path) -> str | None:
    title = None
    for entry in read_jsonl(path):
        if entry.get("type") in ("ai-title", "custom-title"):
            title = entry.get("title") or entry.get("customTitle") or title
    return title


# Codex


def codex_thread_names() -> dict[str, tuple[str, float]]:
    """Thread id -> (name, updated time), newest entry wins."""
    names: dict[str, tuple[str, float]] = {}
    for entry in read_jsonl(codex_home() / "session_index.jsonl"):
        thread_id, name = entry.get("id"), entry.get("thread_name")
        if thread_id and name:
            names[thread_id] = (name, parse_time(entry.get("updated_at")) or 0.0)
    return names


def codex_rollout(thread_id: str) -> Path | None:
    return next(iter((codex_home() / "sessions").glob(f"*/*/*/rollout-*-{thread_id}.jsonl")), None)


def codex_meta(path: Path) -> dict:
    for entry in read_jsonl(path):
        if entry.get("type") == "session_meta":
            return entry.get("payload") or {}
    return {}


def codex_prompts(path: Path) -> list[tuple[float | None, str]]:
    prompts = []
    for entry in read_jsonl(path):
        payload = entry.get("payload") or {}
        if entry.get("type") != "response_item" or payload.get("type") != "message" or payload.get("role") != "user":
            continue
        text = "\n".join(
            part.get("text", "") for part in payload.get("content", []) if part.get("type") == "input_text"
        )
        if is_real_prompt(text):
            prompts.append((parse_time(entry.get("timestamp")), text))
    return prompts


# Turn markers in a Codex log, and whether each leaves a turn running.
CODEX_TURN_EVENTS = {"task_started": True, "task_complete": False, "turn_aborted": False}


def codex_turn_open(path: Path, chunk: int = 256 * 1024) -> bool | None:
    """Whether the newest turn in a Codex log is still running; None if the log has no turn yet.

    Reads backwards from the end, so a long log costs only its last few hundred kilobytes.
    """
    markers = tuple(name.encode() for name in CODEX_TURN_EVENTS)
    try:
        with path.open("rb") as handle:
            end = handle.seek(0, 2)
            carry = b""
            while end > 0:
                start = max(0, end - chunk)
                handle.seek(start)
                lines = (handle.read(end - start) + carry).split(b"\n")
                # The first piece may be the end of a line that starts in the previous chunk.
                carry = lines.pop(0) if start > 0 else b""
                for line in reversed(lines):
                    if b"event_msg" not in line or not any(marker in line for marker in markers):
                        continue
                    try:
                        kind = (json.loads(line).get("payload") or {}).get("type")
                    except ValueError:
                        continue
                    if kind in CODEX_TURN_EVENTS:
                        return CODEX_TURN_EVENTS[kind]
                end = start
    except OSError:
        return None
    return None


def codex_is_interactive(meta: dict) -> bool:
    originator = (meta.get("originator") or "").lower()
    return "exec" not in originator
