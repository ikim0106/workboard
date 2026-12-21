"""User actions shared by the CLI and the menu."""

from __future__ import annotations

import shlex
import sqlite3

from workboard import classify, db, macos, procs, sources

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


def current_title(session: sqlite3.Row) -> str | None:
    """The name the agent shows in the session's tab right now, if known."""
    if session["tool"] == "claude":
        for running in sources.running_claude():
            if running.session_id == session["native_id"] and running.name:
                return running.name
    elif session["tool"] == "codex":
        entry = sources.codex_thread_names().get(session["native_id"])
        if entry:
            return entry[0]
    return session["terminal_title"]


def find_terminal(session: sqlite3.Row, terminals: list[macos.Terminal]) -> macos.Terminal | None:
    """Find a session's tab by its title, then by the remembered tab, then by a unique folder."""
    title = current_title(session)
    if title:
        matches = [t for t in terminals if title in macos.title_variants(t)]
        if len(matches) > 1:
            matches = [t for t in matches if macos.same_dir(t.working_directory, session["cwd"])] or matches
        if matches:
            return matches[0]
    if session["terminal_id"]:
        remembered = next((t for t in terminals if t.id == session["terminal_id"]), None)
        if remembered is not None and (not title or title in macos.title_variants(remembered)):
            return remembered
    same_folder = [t for t in terminals if macos.same_dir(t.working_directory, session["cwd"])]
    return same_folder[0] if len(same_folder) == 1 else None


def go(conn: sqlite3.Connection, session_token: str) -> str:
    """Bring a live session's tab forward, or resume an ended session in a new tab."""
    session = resolve_session(conn, session_token)
    terminals = macos.all_terminals() or []
    terminal = find_terminal(session, terminals)
    live = session["id"] in procs.alive([session]) or (not session["pid"] and terminal is not None)
    if live:
        if terminal is not None and macos.focus(terminal.id):
            conn.execute("UPDATE sessions SET terminal_id = ? WHERE id = ?", (terminal.id, session["id"]))
            return "focused"
        macos.notify("That session is still running, but its tab could not be found.")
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
    title = current_title(session)
    if title and title not in macos.title_variants(terminal):
        return False  # the focused tab belongs to another session in the same folder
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

