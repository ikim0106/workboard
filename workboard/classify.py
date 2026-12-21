"""Sort a session into a workstream.

A model decides from the session's repository, branch, terminal title and
first prompts, compared against the open workstreams and the user's past
corrections. A clear answer is applied; an unclear one leaves the session
under Unsorted with a suggestion for the user to confirm.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from workboard import db, gitinfo, llm
from workboard.config import Config

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "workstream_id", "new_title", "confidence"],
    "properties": {
        "action": {"type": "string", "enum": ["attach", "new"]},
        "workstream_id": {"type": ["string", "null"]},
        "new_title": {"type": ["string", "null"]},
        "confidence": {"type": "string", "enum": ["high", "low"]},
    },
}

SYSTEM = """You sort a developer's terminal coding-agent sessions (Claude Code or Codex CLI) into workstreams.
A workstream is one piece of work that can span several sessions and both tools: a bug fix, a feature, a release rollout, an investigation, a data pull, a review.

Decide whether the new session continues one of the open workstreams (action "attach" with its workstream_id) or starts a new one (action "new" with new_title).

Rules:
- The same repository and the same feature branch is strong evidence for attach, but check that the prompts agree.
- Sessions on main or master are often releases, investigations, reviews or data work. Match them by topic, not by branch.
- A different repository can still be the same workstream when the topic clearly matches (for example a backend change and the app change it supports).
- The user's past corrections show how they like work grouped. Follow their pattern.
- new_title: 2 to 6 words, specific, sentence case, no trailing period.
- confidence "high" only when a careful person would agree without asking. Vague prompts such as "continue" or "check again" with no other evidence are "low".
- For attach, set new_title to null. For new, set workstream_id to null."""

PROMPT_CHARS = 800
SAMPLE_CHARS = 200
MAX_OPEN = 30


@dataclass(frozen=True)
class Decision:
    action: str
    workstream_id: str | None
    new_title: str | None
    confidence: str


def one_line(text: str | None, limit: int) -> str:
    collapsed = " ".join((text or "").split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"


def age(seconds: float) -> str:
    if seconds < 3600:
        return f"{int(seconds // 60)}m ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h ago"
    return f"{int(seconds // 86400)}d ago"


def open_workstreams(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.list_workstreams(conn, db.OPEN_STATUSES)[:MAX_OPEN]


def session_summary(conn: sqlite3.Connection, session: sqlite3.Row) -> str:
    prompts = db.first_prompts(conn, session["id"], 1)
    first = one_line(prompts[0] if prompts else "", SAMPLE_CHARS)
    where = gitinfo.repo_name(session["repo"])
    if session["branch"]:
        where += f" @ {session['branch']}"
    return f"{session['tool']} in {where}: \"{first}\""


def build_user_message(conn: sqlite3.Connection, session: sqlite3.Row, workstreams: list[sqlite3.Row]) -> str:
    now = db.now()
    lines = ["Open workstreams:"]
    if not workstreams:
        lines.append("(none)")
    for ws in workstreams:
        lines.append(
            f"[{ws['id']}] {ws['title']} | status {ws['status']} | repo {gitinfo.repo_name(ws['repo'])}"
            f" | branch {ws['branch'] or '-'} | last activity {age(now - ws['last_activity_at'])}"
        )
        for other in db.sessions_for_workstream(conn, ws["id"])[:3]:
            prompts = db.first_prompts(conn, other["id"], 1)
            title = f" (tab: {one_line(other['terminal_title'], 80)})" if other["terminal_title"] else ""
            if prompts:
                lines.append(f"    - {other['tool']}{title}: \"{one_line(prompts[0], SAMPLE_CHARS)}\"")

    corrections = db.recent_corrections(conn)
    if corrections:
        lines.append("")
        lines.append("The user's past corrections (session -> workstream they chose):")
        for item in corrections:
            lines.append(f"- {item['session_summary']} -> \"{item['chosen_title']}\"")

    lines.append("")
    lines.append("New session:")
    lines.append(f"- tool: {session['tool']}")
    lines.append(f"- repository: {gitinfo.repo_name(session['repo'])}")
    if session["worktree"] and session["worktree"] != session["repo"]:
        lines.append(f"- worktree: {gitinfo.repo_name(session['worktree'])}")
    lines.append(f"- branch: {session['branch'] or '-'}")
    if session["terminal_title"]:
        lines.append(f"- terminal tab title: {one_line(session['terminal_title'], 120)}")
    for index, prompt in enumerate(db.first_prompts(conn, session["id"], 3), start=1):
        lines.append(f"- prompt {index}: \"{one_line(prompt, PROMPT_CHARS)}\"")
    return "\n".join(lines)


def validator(valid_ids: set[str]):
    def validate(result: dict) -> str | None:
        action = result.get("action")
        if action == "attach":
            if result.get("workstream_id") not in valid_ids:
                return "unknown workstream_id"
            return None
        if action == "new":
            title = result.get("new_title")
            if not isinstance(title, str) or not (2 <= len(title.strip()) <= 60) or "\n" in title:
                return "bad new_title"
            return None
        return "bad action"

    return validate


def heuristic(conn: sqlite3.Connection, session: sqlite3.Row, workstreams: list[sqlite3.Row]) -> Decision:
    branch = session["branch"]
    if branch and not db.is_default_branch(branch):
        for ws in workstreams:
            if ws["repo"] == session["repo"] and ws["branch"] == branch:
                return Decision("attach", ws["id"], None, "high")
    prompts = db.first_prompts(conn, session["id"], 1)
    title = one_line(prompts[0] if prompts else session["terminal_title"] or "Untitled work", 50)
    return Decision("new", None, title, "low")


def decide(conn: sqlite3.Connection, session: sqlite3.Row, cfg: Config, call=llm.structured) -> Decision:
    workstreams = open_workstreams(conn)
    if cfg.llm is not None:
        result = llm.structured_validated(
            cfg.llm,
            cfg.llm.classify_model,
            SYSTEM,
            build_user_message(conn, session, workstreams),
            "workstream_assignment",
            SCHEMA,
            validator({ws["id"] for ws in workstreams}),
            call=call,
        )
        if result is not None:
            return Decision(
                action=result["action"],
                workstream_id=result.get("workstream_id"),
                new_title=(result.get("new_title") or "").strip() or None,
                confidence=result["confidence"],
            )
    return heuristic(conn, session, workstreams)


def apply(conn: sqlite3.Connection, session_id: str, decision: Decision) -> None:
    session = db.get_session(conn, session_id)
    if session is None or session["assignment"] not in (db.ASSIGN_PENDING, db.ASSIGN_UNSORTED):
        return  # the user, or an earlier run, already decided
    if decision.confidence == "high":
        if decision.action == "attach" and decision.workstream_id:
            db.assign_session(conn, session_id, decision.workstream_id, db.ASSIGN_AUTO)
            return
        if decision.action == "new" and decision.new_title:
            ws_id = db.create_workstream(
                conn, decision.new_title, session["repo"], session["branch"], at=session["last_event_at"]
            )
            db.assign_session(conn, session_id, ws_id, db.ASSIGN_AUTO)
            return
    conn.execute(
        "UPDATE sessions SET assignment = ?, suggested_workstream_id = ?, suggested_title = ? WHERE id = ?",
        (
            db.ASSIGN_UNSORTED,
            decision.workstream_id if decision.action == "attach" else None,
            decision.new_title if decision.action == "new" else None,
            session_id,
        ),
    )


def run(conn: sqlite3.Connection, session_id: str, cfg: Config, call=llm.structured, wait_for_title: float = 1.5) -> None:
    session = db.get_session(conn, session_id)
    if session is None or session["assignment"] not in (db.ASSIGN_PENDING, db.ASSIGN_UNSORTED):
        return
    if wait_for_title and not session["terminal_title"]:
        time.sleep(wait_for_title)  # give the terminal lookup a moment to record the tab title
        session = db.get_session(conn, session_id)
    decision = decide(conn, session, cfg, call=call)
    conn.execute("BEGIN IMMEDIATE")
    try:
        apply(conn, session_id, decision)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
