"""Render the board as a SwiftBar menu."""

from __future__ import annotations

import shlex
import sqlite3
import sys
from datetime import datetime

from workboard import actions, db, gitinfo, paths

GLYPHS = {
    db.STATE_NEEDS_INPUT: "●",
    db.STATE_WORKING: "◐",
    db.STATE_IDLE: "○",
    db.STATE_ENDED: "·",
}
GLYPH_ORDER = (db.STATE_NEEDS_INPUT, db.STATE_WORKING, db.STATE_IDLE)
PLAIN = "emojize=false symbolize=false ansi=false"
HEADER = "size=11 color=#8E8E93,#8E8E93"
SESSIONS_PER_WORKSTREAM = 8


def text(value: str | None, limit: int = 60) -> str:
    cleaned = " ".join((value or "").split()).replace("|", "¦").lstrip("-").strip()
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def start_of_day(timestamp: float) -> float:
    moment = datetime.fromtimestamp(timestamp).astimezone()
    return moment.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def age(seconds: float) -> str:
    if seconds < 60:
        return "now"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"


class Menu:
    def __init__(
        self,
        conn: sqlite3.Connection,
        python: str | None = None,
        script: str | None = None,
        now: float | None = None,
        live: set[str] | None = None,
    ) -> None:
        self.conn = conn
        self.python = python or sys.executable
        self.script = script or str(paths.WB_SCRIPT)
        self.now = now or db.now()
        self.fixed_live = live
        self.lines: list[str] = []

    def action(self, *args: str, refresh: bool = True) -> str:
        params = [f"bash={shlex.quote(self.python)}", f"param1={shlex.quote(self.script)}"]
        params += [f"param{index}={shlex.quote(arg)}" for index, arg in enumerate(args, start=2)]
        params.append("terminal=false")
        if refresh:
            params.append("refresh=true")
        return " ".join(params)

    def add(self, depth: int, label: str, options: str = "") -> None:
        prefix = "--" * depth
        suffix = f" | {PLAIN} {options}".rstrip()
        self.lines.append(f"{prefix}{label}{suffix}")

    def session_label(self, session: sqlite3.Row) -> str:
        if session["terminal_title"]:
            return text(session["terminal_title"], 48)
        prompts = db.first_prompts(self.conn, session["id"], 1)
        return text(prompts[0] if prompts else "(no prompt yet)", 48)

    def where(self, repo: str | None, branch: str | None) -> str:
        place = gitinfo.repo_name(repo)
        if branch and not db.is_default_branch(branch):
            place += f"/{branch}"
        return text(place, 48)

    def move_menu(self, depth: int, session: sqlite3.Row, workstreams: list[sqlite3.Row]) -> None:
        self.add(depth, "Move to")
        for ws in workstreams:
            if ws["id"] != session["workstream_id"]:
                self.add(depth + 1, text(ws["title"], 50), self.action("attach", session["id"], ws["id"]))
        self.add(depth + 1, "New workstream…", self.action("new", session["id"]))

    def render(self) -> str:
        live = self.fixed_live if self.fixed_live is not None else actions.mark_dead_sessions_ended(self.conn)
        open_ws = db.list_workstreams(self.conn, db.OPEN_STATUSES)
        unsorted = self.conn.execute(
            "SELECT * FROM sessions WHERE ignored = 0 AND prompt_count > 0 AND assignment IN (?, ?)"
            " ORDER BY last_event_at DESC",
            (db.ASSIGN_PENDING, db.ASSIGN_UNSORTED),
        ).fetchall()
        sessions_by_ws = {ws["id"]: db.sessions_for_workstream(self.conn, ws["id"]) for ws in open_ws}
        needs_input = sum(
            1
            for sessions in sessions_by_ws.values()
            for s in sessions
            if s["state"] == db.STATE_NEEDS_INPUT and s["id"] in live
        )

        title = str(len(open_ws))
        if unsorted:
            title += f" ?{len(unsorted)}"
        if needs_input:
            title += f" ●{needs_input}"
        self.lines.append(f"{title} | sfimage=rectangle.stack {PLAIN}")
        self.lines.append("---")

        if unsorted:
            self.add(0, f"Unsorted ({len(unsorted)})", HEADER)
            for session in unsorted:
                self.unsorted_item(session, open_ws, live)
            self.lines.append("---")

        for status in db.OPEN_STATUSES:
            group = [ws for ws in open_ws if ws["status"] == status]
            if not group:
                continue
            self.add(0, f"{db.STATUS_LABELS[status]} ({len(group)})", HEADER)
            for ws in group:
                self.workstream_item(ws, sessions_by_ws[ws["id"]], open_ws, live)
        if not open_ws and not unsorted:
            self.add(0, "No open workstreams yet", HEADER)

        midnight = start_of_day(self.now)
        done_today = [
            ws for ws in db.list_workstreams(self.conn, ("done",)) if ws["status_changed_at"] >= midnight
        ]
        self.lines.append("---")
        if done_today:
            self.add(0, f"Done today ({len(done_today)})")
            for ws in done_today:
                self.add(1, text(ws["title"], 50))
                self.add(2, "Reopen as Active", self.action("status", ws["id"], "active"))
        self.add(0, "Today's digest", self.action("today", refresh=False))
        self.add(0, "Open board folder", f"bash=/usr/bin/open param1={shlex.quote(str(paths.home()))} terminal=false")
        self.add(0, "Refresh", "refresh=true")
        return "\n".join(self.lines) + "\n"

    def glyph(self, session: sqlite3.Row, live: set[str]) -> str:
        if session["id"] not in live and session["pid"]:
            return GLYPHS[db.STATE_ENDED]
        return GLYPHS.get(session["state"], GLYPHS[db.STATE_IDLE])

    def unsorted_item(self, session: sqlite3.Row, open_ws: list[sqlite3.Row], live: set[str]) -> None:
        label = self.session_label(session)
        if session["assignment"] == db.ASSIGN_PENDING:
            label = f"Sorting… {label}"
        where = self.where(session["repo"], session["branch"])
        self.add(0, f"{self.glyph(session, live)} {label}  ·  {where}  ·  {session['tool']}")
        suggested = db.get_workstream(self.conn, session["suggested_workstream_id"]) if session["suggested_workstream_id"] else None
        if suggested is not None:
            self.add(1, f"Add to “{text(suggested['title'], 44)}”", self.action("attach", session["id"], suggested["id"]))
        elif session["suggested_title"]:
            self.add(1, f"New workstream “{text(session['suggested_title'], 44)}”", self.action("new", session["id"], "--use-suggested"))
        self.move_menu(1, session, open_ws)
        self.add(1, "Go to session", self.action("go", session["id"], refresh=False))
        self.add(1, "Dismiss", self.action("dismiss", session["id"]))

    def workstream_item(
        self, ws: sqlite3.Row, sessions: list[sqlite3.Row], open_ws: list[sqlite3.Row], live: set[str]
    ) -> None:
        live_states = [s["state"] for s in sessions if s["id"] in live or not s["pid"]]
        glyph = next((GLYPHS[state] for state in GLYPH_ORDER if state in live_states), "–")
        where = self.where(ws["repo"], ws["branch"])
        self.add(0, f"{glyph} {text(ws['title'], 50)}  ·  {where}  ·  {age(self.now - ws['last_activity_at'])}")
        if sessions:
            self.add(1, "Go to latest session", self.action("go-ws", ws["id"], refresh=False))
        self.add(1, f"Status: {db.STATUS_LABELS[ws['status']]}")
        for status in db.STATUSES:
            checked = " checked=true" if status == ws["status"] else ""
            self.add(2, db.STATUS_LABELS[status], self.action("status", ws["id"], status) + checked)
        self.add(1, f"Sessions ({len(sessions)})")
        for session in sessions[:SESSIONS_PER_WORKSTREAM]:
            label = f"{self.glyph(session, live)} {session['tool']} · {self.session_label(session)} · {age(self.now - session['last_event_at'])}"
            self.add(2, label)
            self.add(3, "Go to session", self.action("go", session["id"], refresh=False))
            self.move_menu(3, session, open_ws)
        self.add(1, "Rename…", self.action("rename", ws["id"]))


def render(conn: sqlite3.Connection) -> str:
    return Menu(conn).render()
