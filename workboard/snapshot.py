"""The board as JSON, for the menu bar app (`wb json`)."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from workboard import actions, adopt, db, gitinfo, macos, sources

SESSIONS_PER_WORKSTREAM = 6
TITLE_CHARS = 90


def one_line(text: str | None, limit: int = TITLE_CHARS) -> str:
    collapsed = " ".join((text or "").split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"


class Snapshot:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.now = db.now()
        self.terminals = macos.all_terminals()
        self.running = sources.running_claude()
        self.registry = {rc.session_id: rc for rc in self.running}

    def refresh(self) -> None:
        adopt.adopt(self.conn, self.running, self.terminals)
        adopt.kick_classifier(self.conn)
        self.live = self.update_liveness()
        self.sync_codex()

    def sync_codex(self) -> None:
        """Codex has no session registry and its hooks may not be approved yet, so read each live
        session's state from its own log and from the spinner in its tab title."""
        rows = self.conn.execute(
            "SELECT * FROM sessions WHERE tool = 'codex' AND ignored = 0 AND state != ?", (db.STATE_ENDED,)
        ).fetchall()
        for row in rows:
            if row["id"] not in self.live:
                continue
            rollout = sources.codex_rollout(row["native_id"])
            if rollout is None:
                continue
            try:
                written = rollout.stat().st_mtime
            except OSError:
                continue
            # Only the tab with this exact title: the same rule that decided the session is live.
            spinner = any(
                macos.has_spinner(t.title)
                for t in self.terminals or []
                if row["terminal_title"] in macos.title_variants(t)
            )
            working = sources.codex_turn_open(rollout) or spinner
            if row["state"] == db.STATE_NEEDS_INPUT and written <= row["last_event_at"]:
                state = db.STATE_NEEDS_INPUT  # a permission prompt; the log stays quiet until it is answered
            else:
                state = db.STATE_WORKING if working else db.STATE_IDLE
            last = max(row["last_event_at"] or 0, written)
            if state != row["state"] or last != row["last_event_at"]:
                self.conn.execute(
                    "UPDATE sessions SET state = ?, last_event_at = ? WHERE id = ?", (state, last, row["id"])
                )
            if row["workstream_id"]:
                self.conn.execute(
                    "UPDATE workstreams SET last_activity_at = MAX(last_activity_at, ?) WHERE id = ?",
                    (last, row["workstream_id"]),
                )

    def update_liveness(self) -> set[str]:
        live = actions.mark_dead_sessions_ended(self.conn)
        if self.terminals is None:
            return live  # Ghostty could not be asked; leave tab-only sessions as they were
        titles = set().union(*(macos.title_variants(t) for t in self.terminals)) if self.terminals else set()
        rows = self.conn.execute(
            "SELECT id, terminal_title, state FROM sessions WHERE ignored = 0 AND pid IS NULL"
        ).fetchall()
        for row in rows:
            if row["terminal_title"] and row["terminal_title"] in titles:
                live.add(row["id"])
            elif row["state"] != db.STATE_ENDED:
                self.conn.execute(
                    "UPDATE sessions SET state = ?, ended_at = ? WHERE id = ?",
                    (db.STATE_ENDED, self.now, row["id"]),
                )
        return live

    def state(self, session: sqlite3.Row) -> str:
        if session["id"] not in self.live:
            return db.STATE_ENDED
        if session["state"] == db.STATE_NEEDS_INPUT:
            return db.STATE_NEEDS_INPUT
        running = self.registry.get(session["native_id"]) if session["tool"] == "claude" else None
        if running is not None and running.status:
            return db.STATE_WORKING if running.status == "busy" else db.STATE_IDLE
        return session["state"] if session["state"] != db.STATE_ENDED else db.STATE_IDLE

    def session_json(self, session: sqlite3.Row) -> dict:
        running = self.registry.get(session["native_id"]) if session["tool"] == "claude" else None
        title = (running.name if running and running.name else None) or session["terminal_title"]
        if not title:
            prompts = db.first_prompts(self.conn, session["id"], 1)
            title = prompts[0] if prompts else "New session"
        return {
            "id": session["id"],
            "tool": session["tool"],
            "title": one_line(title),
            "state": self.state(session),
            "live": session["id"] in self.live,
            "last_event_at": session["last_event_at"],
            "repo": gitinfo.repo_name(session["repo"]) if session["repo"] else None,
            "branch": session["branch"],
            "prompt_count": session["prompt_count"],
        }

    def shared_branches(self, rows: list[sqlite3.Row]) -> set[tuple[str, str]]:
        """(repo, branch) pairs used by several workstreams: that's the checkout's branch, not theirs."""
        seen: dict[tuple[str, str], int] = {}
        for ws in rows:
            if ws["repo"] and ws["branch"]:
                key = (ws["repo"], ws["branch"])
                seen[key] = seen.get(key, 0) + 1
        return {key for key, count in seen.items() if count > 1}

    def workstream_json(self, ws: sqlite3.Row, shared: set[tuple[str, str]] = frozenset()) -> dict:
        sessions = [self.session_json(s) for s in db.sessions_for_workstream(self.conn, ws["id"])]
        sessions.sort(key=lambda s: (not s["live"], -s["last_event_at"]))
        states = {s["state"] for s in sessions}
        branch = ws["branch"]
        if (ws["repo"], branch) in shared:
            branch = None
        return {
            "id": ws["id"],
            "title": ws["title"],
            "status": ws["status"],
            "repo": gitinfo.repo_name(ws["repo"]) if ws["repo"] else None,
            "branch": None if db.is_default_branch(branch) else branch,
            "last_activity_at": ws["last_activity_at"],
            "status_changed_at": ws["status_changed_at"],
            "needs_you": db.STATE_NEEDS_INPUT in states,
            "working": db.STATE_WORKING in states,
            "live_sessions": sum(1 for s in sessions if s["live"]),
            "sessions": sessions[:SESSIONS_PER_WORKSTREAM],
            "session_total": len(sessions),
        }

    def build(self) -> dict:
        self.refresh()
        today = adopt.start_of_today()
        open_rows = db.list_workstreams(self.conn, db.OPEN_STATUSES)
        shared = self.shared_branches(open_rows)
        workstreams = [self.workstream_json(ws, shared) for ws in open_rows]
        workstreams.sort(key=lambda w: (not w["needs_you"], not w["working"], -w["last_activity_at"]))

        unsorted_rows = self.conn.execute(
            "SELECT * FROM sessions WHERE ignored = 0 AND prompt_count > 0 AND assignment IN (?, ?)"
            " ORDER BY last_event_at DESC",
            (db.ASSIGN_PENDING, db.ASSIGN_UNSORTED),
        ).fetchall()
        unsorted = []
        for row in unsorted_rows:
            item = self.session_json(row)
            suggested = db.get_workstream(self.conn, row["suggested_workstream_id"]) if row["suggested_workstream_id"] else None
            item["sorting"] = row["assignment"] == db.ASSIGN_PENDING
            item["suggested_workstream"] = {"id": suggested["id"], "title": suggested["title"]} if suggested else None
            item["suggested_title"] = row["suggested_title"]
            unsorted.append(item)

        done_today = [
            {"id": ws["id"], "title": ws["title"], "status_changed_at": ws["status_changed_at"]}
            for ws in db.list_workstreams(self.conn, ("done",))
            if ws["status_changed_at"] >= today
        ]
        all_sessions = [s for w in workstreams for s in w["sessions"]] + unsorted
        return {
            "generated_at": self.now,
            "date_label": datetime.now().strftime("%A %-d %B"),
            "ghostty_ok": self.terminals is not None,
            "counts": {
                "open": len(workstreams),
                "active": sum(1 for w in workstreams if w["status"] == "active"),
                "waiting": sum(1 for w in workstreams if w["status"] == "waiting"),
                "blocked": sum(1 for w in workstreams if w["status"] == "blocked"),
                "needs_you": sum(1 for s in all_sessions if s["state"] == db.STATE_NEEDS_INPUT),
                "working": sum(1 for s in all_sessions if s["state"] == db.STATE_WORKING),
                "unsorted": len(unsorted),
                "done_today": len(done_today),
            },
            "unsorted": unsorted,
            "workstreams": workstreams,
            "done_today": done_today,
        }


def build(conn: sqlite3.Connection) -> dict:
    return Snapshot(conn).build()

