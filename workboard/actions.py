"""User actions shared by the CLI and the menu."""

from __future__ import annotations

import shlex
import sqlite3

from workboard import classify, db, macos, procs

RESUME_COMMANDS = {
    "claude": "claude --resume {id}",
    "codex": "codex resume {id}",
}


class ActionError(Exception):
    pass


def resolve_workstream(conn: sqlite3.Connection, token: str) -> sqlite3.Row:
    row = db.get_workstream(conn, token)
    if row is not None:
        return row
    lowered = token.lower()
    matches = [
        ws
        for ws in db.list_workstreams(conn)
        if ws["id"].startswith(token) or ws["title"].lower().startswith(lowered)
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ActionError(f"no workstream matches {token!r}")
    raise ActionError(f"{token!r} matches {len(matches)} workstreams; use the id")


def resolve_session(conn: sqlite3.Connection, token: str) -> sqlite3.Row:
    row = db.get_session(conn, token)
    if row is not None:
        return row
    rows = conn.execute(
        "SELECT * FROM sessions WHERE ignored = 0 AND (native_id LIKE ? OR id LIKE ?)",
        (token + "%", token + "%"),
    ).fetchall()
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise ActionError(f"no session matches {token!r}")
    raise ActionError(f"{token!r} matches {len(rows)} sessions; use more of the id")


def set_status(conn: sqlite3.Connection, ws_token: str, status: str) -> sqlite3.Row:
    ws = resolve_workstream(conn, ws_token)
    db.set_status(conn, ws["id"], status)
    return db.get_workstream(conn, ws["id"])


def attach(conn: sqlite3.Connection, session_token: str, ws_token: str) -> None:
    session = resolve_session(conn, session_token)
    ws = resolve_workstream(conn, ws_token)
    db.record_correction(conn, classify.session_summary(conn, session), ws["title"])
    db.assign_session(conn, session["id"], ws["id"], db.ASSIGN_MANUAL)


def new_workstream(conn: sqlite3.Connection, session_token: str, title: str | None) -> str | None:
    session = resolve_session(conn, session_token)
    if not title:
        default = session["suggested_title"] or ""
        title = macos.ask_text("Name the new workstream", default)
        if not title:
            return None
    ws_id = db.create_workstream(conn, title, session["repo"], session["branch"])
    db.record_correction(conn, classify.session_summary(conn, session), title)
    db.assign_session(conn, session["id"], ws_id, db.ASSIGN_MANUAL)
    return ws_id


def dismiss(conn: sqlite3.Connection, session_token: str) -> None:
    session = resolve_session(conn, session_token)
    conn.execute(
        "UPDATE sessions SET assignment = ?, workstream_id = NULL WHERE id = ?",
        (db.ASSIGN_DISMISSED, session["id"]),
    )


def rename(conn: sqlite3.Connection, ws_token: str, title: str | None) -> bool:
    ws = resolve_workstream(conn, ws_token)
    if not title:
        title = macos.ask_text("Rename workstream", ws["title"])
        if not title:
            return False
    db.rename_workstream(conn, ws["id"], title)
    return True


def resume_command(session: sqlite3.Row) -> str:
    return RESUME_COMMANDS[session["tool"]].format(id=shlex.quote(session["native_id"]))


def go(conn: sqlite3.Connection, session_token: str) -> str:
    """Bring a live session's tab forward, or resume an ended session in a new tab."""
    session = resolve_session(conn, session_token)
    live = session["id"] in procs.alive([session])
    if live:
        if session["terminal_id"] and macos.focus(session["terminal_id"]):
            return "focused"
        matches = [t for t in macos.all_terminals() if macos.same_dir(t.working_directory, session["cwd"])]
        if len(matches) == 1 and macos.focus(matches[0].id):
            return "focused"
        macos.notify("That session is still running, but its tab could not be identified. Type a prompt in it once to link it.")
        return "unknown-tab"
    if macos.open_tab(session["cwd"] or str(session["worktree"] or "~"), resume_command(session)):
        return "resumed"
    raise ActionError("could not open a Ghostty tab")


def go_workstream(conn: sqlite3.Connection, ws_token: str) -> str:
    ws = resolve_workstream(conn, ws_token)
    sessions = db.sessions_for_workstream(conn, ws["id"])
    if not sessions:
        raise ActionError("this workstream has no sessions yet")
    live = procs.alive(sessions)
    target = next((s for s in sessions if s["id"] in live), sessions[0])
    return go(conn, target["id"])


def capture_terminal(conn: sqlite3.Connection, session_id: str) -> bool:
    """Link a session to the Ghostty tab the user just typed a prompt in."""
    session = db.get_session(conn, session_id)
    if session is None:
        return False
    terminal = macos.focused_terminal()
    if terminal is None or not macos.same_dir(terminal.working_directory, session["cwd"]):
        return False
    conn.execute(
        "UPDATE sessions SET terminal_id = ?, terminal_title = COALESCE(?, terminal_title) WHERE id = ?",
        (terminal.id, macos.clean_title(terminal.title, session["worktree"] or session["cwd"]), session_id),
    )
    # The same tab can host a newer session later (after /clear or a resume).
    conn.execute(
        "UPDATE sessions SET terminal_id = NULL WHERE terminal_id = ? AND id != ?",
        (terminal.id, session_id),
    )
    return True


def mark_dead_sessions_ended(conn: sqlite3.Connection) -> set[str]:
    """Sessions whose process is gone without a SessionEnd event are ended. Returns live ids."""
    rows = conn.execute(
        "SELECT * FROM sessions WHERE ignored = 0 AND state != ?", (db.STATE_ENDED,)
    ).fetchall()
    live = procs.alive(rows)
    at = db.now()
    for row in rows:
        if row["pid"] and row["id"] not in live:
            conn.execute(
                "UPDATE sessions SET state = ?, ended_at = ? WHERE id = ?",
                (db.STATE_ENDED, at, row["id"]),
            )
    return live

