"""SQLite store for workstreams, sessions and turns."""

from __future__ import annotations

import secrets
import sqlite3
import time
from pathlib import Path

from workboard import paths

STATUSES = ("active", "waiting", "blocked", "done", "dropped")
OPEN_STATUSES = ("active", "waiting", "blocked")
STATUS_LABELS = {
    "active": "Active",
    "waiting": "Waiting",
    "blocked": "Blocked",
    "done": "Done",
    "dropped": "Dropped",
}

# Session states are facts recorded by hooks, not user statuses.
STATE_WORKING = "working"
STATE_NEEDS_INPUT = "needs_input"
STATE_IDLE = "idle"
STATE_ENDED = "ended"

# How a session came to belong (or not) to a workstream.
ASSIGN_PENDING = "pending"
ASSIGN_UNSORTED = "unsorted"
ASSIGN_AUTO = "auto"
ASSIGN_MANUAL = "manual"
ASSIGN_DISMISSED = "dismissed"

TEXT_LIMIT = 4000

SCHEMA = """
CREATE TABLE IF NOT EXISTS workstreams (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    status_changed_at REAL NOT NULL,
    repo TEXT,
    branch TEXT,
    created_at REAL NOT NULL,
    last_activity_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    native_id TEXT NOT NULL,
    ignored INTEGER NOT NULL DEFAULT 0,
    workstream_id TEXT REFERENCES workstreams(id),
    assignment TEXT NOT NULL DEFAULT 'pending',
    suggested_workstream_id TEXT,
    suggested_title TEXT,
    cwd TEXT,
    repo TEXT,
    worktree TEXT,
    branch TEXT,
    terminal_title TEXT,
    pid INTEGER,
    pid_comm TEXT,
    terminal_id TEXT,
    state TEXT NOT NULL DEFAULT 'idle',
    started_at REAL NOT NULL,
    last_event_at REAL NOT NULL,
    ended_at REAL,
    prompt_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS sessions_workstream ON sessions(workstream_id);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    started_at REAL NOT NULL,
    prompt TEXT,
    ended_at REAL,
    last_assistant_message TEXT
);
CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, started_at);
CREATE TABLE IF NOT EXISTS status_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workstream_id TEXT NOT NULL,
    old_status TEXT,
    new_status TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    session_summary TEXT NOT NULL,
    chosen_title TEXT NOT NULL
);
"""


def now() -> float:
    return time.time()


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or paths.db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def clip(text: str | None, limit: int = TEXT_LIMIT) -> str | None:
    if text is None:
        return None
    return text if len(text) <= limit else text[:limit]


# Workstreams


def new_workstream_id(conn: sqlite3.Connection) -> str:
    while True:
        candidate = "w" + secrets.token_hex(3)
        exists = conn.execute("SELECT 1 FROM workstreams WHERE id = ?", (candidate,)).fetchone()
        if not exists:
            return candidate


def create_workstream(
    conn: sqlite3.Connection,
    title: str,
    repo: str | None = None,
    branch: str | None = None,
    at: float | None = None,
) -> str:
    at = at or now()
    ws_id = new_workstream_id(conn)
    conn.execute(
        "INSERT INTO workstreams (id, title, status, status_changed_at, repo, branch,"
        " created_at, last_activity_at) VALUES (?, ?, 'active', ?, ?, ?, ?, ?)",
        (ws_id, title.strip(), at, repo, branch, at, at),
    )
    conn.execute(
        "INSERT INTO status_log (workstream_id, old_status, new_status, at) VALUES (?, NULL, 'active', ?)",
        (ws_id, at),
    )
    return ws_id


def get_workstream(conn: sqlite3.Connection, ws_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM workstreams WHERE id = ?", (ws_id,)).fetchone()


def list_workstreams(conn: sqlite3.Connection, statuses: tuple[str, ...] | None = None) -> list[sqlite3.Row]:
    if statuses:
        marks = ",".join("?" for _ in statuses)
        return conn.execute(
            f"SELECT * FROM workstreams WHERE status IN ({marks}) ORDER BY last_activity_at DESC",
            statuses,
        ).fetchall()
    return conn.execute("SELECT * FROM workstreams ORDER BY last_activity_at DESC").fetchall()


def set_status(conn: sqlite3.Connection, ws_id: str, status: str, at: float | None = None) -> None:
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}; use one of {', '.join(STATUSES)}")
    at = at or now()
    row = get_workstream(conn, ws_id)
    if row is None:
        raise ValueError(f"no workstream {ws_id}")
    if row["status"] == status:
        return
    conn.execute(
        "UPDATE workstreams SET status = ?, status_changed_at = ? WHERE id = ?",
        (status, at, ws_id),
    )
    conn.execute(
        "INSERT INTO status_log (workstream_id, old_status, new_status, at) VALUES (?, ?, ?, ?)",
        (ws_id, row["status"], status, at),
    )


def rename_workstream(conn: sqlite3.Connection, ws_id: str, title: str) -> None:
    conn.execute("UPDATE workstreams SET title = ? WHERE id = ?", (title.strip(), ws_id))


def touch_workstream(conn: sqlite3.Connection, ws_id: str, branch: str | None, at: float) -> None:
    """Record activity, and follow the newest feature branch a session works on."""
    row = get_workstream(conn, ws_id)
    if row is None:
        return
    new_branch = row["branch"]
    if branch and (not is_default_branch(branch) or not new_branch):
        new_branch = branch
    conn.execute(
        "UPDATE workstreams SET last_activity_at = MAX(last_activity_at, ?), branch = ? WHERE id = ?",
        (at, new_branch, ws_id),
    )


def is_default_branch(branch: str | None) -> bool:
    return branch in (None, "", "HEAD", "main", "master", "develop", "trunk")


# Sessions


def session_key(tool: str, native_id: str) -> str:
    return f"{tool}:{native_id}"


def get_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()


def assign_session(
    conn: sqlite3.Connection,
    session_id: str,
    ws_id: str,
    assignment: str,
    at: float | None = None,
) -> None:
    at = at or now()
    conn.execute(
        "UPDATE sessions SET workstream_id = ?, assignment = ?, suggested_workstream_id = NULL,"
        " suggested_title = NULL WHERE id = ?",
        (ws_id, assignment, session_id),
    )
    session = get_session(conn, session_id)
    if session is not None:
        touch_workstream(conn, ws_id, session["branch"], session["last_event_at"] or at)
        if session["repo"]:
            conn.execute(
                "UPDATE workstreams SET repo = COALESCE(repo, ?) WHERE id = ?",
                (session["repo"], ws_id),
            )


def sessions_for_workstream(conn: sqlite3.Connection, ws_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM sessions WHERE workstream_id = ? AND ignored = 0 ORDER BY last_event_at DESC",
        (ws_id,),
    ).fetchall()


def first_prompts(conn: sqlite3.Connection, session_id: str, limit: int = 3) -> list[str]:
    rows = conn.execute(
        "SELECT prompt FROM turns WHERE session_id = ? AND prompt IS NOT NULL ORDER BY started_at LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return [row["prompt"] for row in rows]


def record_correction(conn: sqlite3.Connection, session_summary: str, chosen_title: str) -> None:
    conn.execute(
        "INSERT INTO corrections (at, session_summary, chosen_title) VALUES (?, ?, ?)",
        (now(), session_summary, chosen_title),
    )


def recent_corrections(conn: sqlite3.Connection, limit: int = 8) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM corrections ORDER BY at DESC LIMIT ?", (limit,)
    ).fetchall()
