"""Pick up sessions that are already running, including ones started before workboard."""

from __future__ import annotations

import fcntl
import sqlite3
from datetime import datetime

from workboard import classify, db, gitinfo, hooks, macos, paths, sources
from workboard.config import Config
from workboard.macos import Terminal

MAX_TODAY_PROMPTS = 30


def start_of_today() -> float:
    return datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def import_prompts(conn: sqlite3.Connection, session_id: str, prompts: list[tuple[float | None, str]]) -> None:
    """Keep the first prompts (for sorting) and today's prompts (for the digest)."""
    today = start_of_today()
    keep = prompts[:3] + [p for p in prompts[3:] if (p[0] or 0) >= today][-MAX_TODAY_PROMPTS:]
    now = db.now()
    for at, text in keep:
        conn.execute(
            "INSERT INTO turns (session_id, started_at, prompt, ended_at) VALUES (?, ?, ?, ?)",
            (session_id, at or now, db.clip(text), at or now),
        )
    conn.execute("UPDATE sessions SET prompt_count = ? WHERE id = ?", (len(prompts), session_id))


def insert_session(
    conn: sqlite3.Connection,
    tool: str,
    native_id: str,
    cwd: str,
    title: str | None,
    state: str,
    prompts: list[tuple[float | None, str]],
    pid: int | None = None,
    terminal_id: str | None = None,
) -> str:
    session_id = db.session_key(tool, native_id)
    git = gitinfo.info(cwd)
    times = [at for at, _ in prompts if at]
    now = db.now()
    conn.execute(
        "INSERT INTO sessions (id, tool, native_id, cwd, repo, worktree, branch, terminal_title, pid, pid_comm,"
        " terminal_id, state, started_at, last_event_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            session_id,
            tool,
            native_id,
            cwd,
            git.repo if git else None,
            git.worktree if git else None,
            git.branch if git else None,
            title,
            pid,
            tool if pid else None,
            terminal_id,
            state,
            min(times) if times else now,
            max(times) if times else now,
        ),
    )
    import_prompts(conn, session_id, prompts)
    return session_id


def adopt_claude(conn: sqlite3.Connection, running: list[sources.RunningClaude]) -> int:
    added = 0
    for rc in running:
        session_id = db.session_key("claude", rc.session_id)
        row = db.get_session(conn, session_id)
        if row is not None:
            if row["ignored"]:
                continue
            reopened = row["pid"] != rc.pid or row["state"] == db.STATE_ENDED
            conn.execute(
                "UPDATE sessions SET terminal_title = COALESCE(?, terminal_title), pid = ?, pid_comm = 'claude',"
                " state = CASE WHEN ? THEN ? ELSE state END, ended_at = CASE WHEN ? THEN NULL ELSE ended_at END"
                " WHERE id = ?",
                (rc.name, rc.pid, reopened, db.STATE_IDLE, reopened, session_id),
            )
            continue
        transcript = sources.claude_transcript(rc.session_id)
        prompts = sources.claude_prompts(transcript) if transcript else []
        state = db.STATE_WORKING if rc.status == "busy" else db.STATE_IDLE
        insert_session(conn, "claude", rc.session_id, rc.cwd, rc.name, state, prompts, pid=rc.pid)
        added += 1
    return added


def codex_thread_for(terminal: Terminal, names: dict[str, tuple[str, float]]) -> str | None:
    variants = macos.title_variants(terminal)
    matches = [(updated, thread_id) for thread_id, (name, updated) in names.items() if name in variants]
    if not matches:
        return None
    if len(matches) > 1:
        same_folder = []
        for updated, thread_id in matches:
            rollout = sources.codex_rollout(thread_id)
            meta = sources.codex_meta(rollout) if rollout else {}
            if macos.same_dir(meta.get("cwd"), terminal.working_directory):
                same_folder.append((updated, thread_id))
        matches = same_folder or matches
    return max(matches)[1]


def adopt_codex(conn: sqlite3.Connection, terminals: list[Terminal]) -> int:
    names = sources.codex_thread_names()
    if not names:
        return 0
    added = 0
    for terminal in terminals:
        thread_id = codex_thread_for(terminal, names)
        if thread_id is None:
            continue
        session_id = db.session_key("codex", thread_id)
        title = names[thread_id][0]
        row = db.get_session(conn, session_id)
        if row is not None:
            if not row["ignored"]:
                conn.execute(
                    "UPDATE sessions SET terminal_id = ?, terminal_title = ?,"
                    " state = CASE WHEN state = ? AND pid IS NULL THEN ? ELSE state END,"
                    " ended_at = CASE WHEN state = ? AND pid IS NULL THEN NULL ELSE ended_at END WHERE id = ?",
                    (terminal.id, title, db.STATE_ENDED, db.STATE_IDLE, db.STATE_ENDED, session_id),
                )
            continue
        rollout = sources.codex_rollout(thread_id)
        meta = sources.codex_meta(rollout) if rollout else {}
        if meta and not sources.codex_is_interactive(meta):
            continue
        prompts = sources.codex_prompts(rollout) if rollout else []
        cwd = meta.get("cwd") or terminal.working_directory
        insert_session(conn, "codex", thread_id, cwd, title, db.STATE_IDLE, prompts, terminal_id=terminal.id)
        added += 1
    return added


def adopt(conn: sqlite3.Connection, running: list[sources.RunningClaude], terminals: list[Terminal] | None) -> int:
    added = adopt_claude(conn, running)
    if terminals is not None:
        added += adopt_codex(conn, terminals)
    return added


def has_unsorted_work(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sessions WHERE ignored = 0 AND assignment = ? AND prompt_count > 0 LIMIT 1",
        (db.ASSIGN_PENDING,),
    ).fetchone()
    return row is not None


def classify_pending(conn: sqlite3.Connection, cfg: Config) -> None:
    """Sort pending sessions one at a time, so related sessions join one workstream."""
    lock_path = paths.home() / "classify.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # another run is already sorting
        while True:
            row = conn.execute(
                "SELECT id FROM sessions WHERE ignored = 0 AND assignment = ? AND prompt_count > 0"
                " ORDER BY started_at LIMIT 1",
                (db.ASSIGN_PENDING,),
            ).fetchone()
            if row is None:
                return
            before = db.get_session(conn, row["id"])["assignment"]
            classify.run(conn, row["id"], cfg, wait_for_title=0)
            if db.get_session(conn, row["id"])["assignment"] == before:
                conn.execute(
                    "UPDATE sessions SET assignment = ? WHERE id = ?", (db.ASSIGN_UNSORTED, row["id"])
                )


def kick_classifier(conn: sqlite3.Connection) -> None:
    if has_unsorted_work(conn):
        hooks.spawn_background("classify-pending", "-")
