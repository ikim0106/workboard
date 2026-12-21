"""The Today digest: a fixed template filled from facts, plus two model-written fields.

Code renders every line. The model only writes the `outcome` and `progress`
sentences, through a strict schema; anything that fails validation becomes "—".
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from workboard import db, llm, logs, paths
from workboard.config import Config

DASH = "—"
SENTENCE_LIMIT = 120
MATERIAL_CHARS = 6000

SYSTEM = """You write one line per workstream for a developer's end-of-day work log.
Each item has a kind:
- "outcome": the workstream was finished today. Say what it achieved.
- "progress": the workstream is still open. Say what moved forward today.

Rules for every text:
- Exactly one sentence, at most 120 characters, plain text.
- Past tense, starting with a verb (for example "Fixed", "Shipped", "Traced", "Drafted").
- No markdown, no quotes, no line breaks, no mention of AI agents or assistants.
- Use only what the material says. Do not guess at results it does not state."""


@dataclass
class Facts:
    day: datetime
    done: list[sqlite3.Row] = field(default_factory=list)
    active: list[sqlite3.Row] = field(default_factory=list)
    waiting_blocked: list[sqlite3.Row] = field(default_factory=list)
    untouched: list[sqlite3.Row] = field(default_factory=list)
    texts: dict[str, str] = field(default_factory=dict)
    prs: dict[str, str] = field(default_factory=dict)
    sessions_claude: int = 0
    sessions_codex: int = 0
    commits: str = DASH
    prs_opened: str = DASH
    prs_merged: str = DASH


def midnight(now: datetime | None = None) -> datetime:
    now = now or datetime.now().astimezone()
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def touched_at(ws: sqlite3.Row) -> float:
    return max(ws["last_activity_at"], ws["status_changed_at"])


def date_of(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%Y-%m-%d")


def gather(conn: sqlite3.Connection, day: datetime) -> Facts:
    start = day.timestamp()
    facts = Facts(day=day)
    for ws in db.list_workstreams(conn):
        status = ws["status"]
        if status == "done" and ws["status_changed_at"] >= start:
            facts.done.append(ws)
        elif status == "active" and touched_at(ws) >= start:
            facts.active.append(ws)
        elif status in ("waiting", "blocked"):
            facts.waiting_blocked.append(ws)
        elif status == "active":
            facts.untouched.append(ws)
    facts.done.sort(key=lambda ws: ws["status_changed_at"])
    facts.waiting_blocked.sort(key=lambda ws: (ws["status"] != "blocked", ws["status_changed_at"]))

    rows = conn.execute(
        "SELECT s.tool, COUNT(DISTINCT s.id) AS n FROM sessions s JOIN turns t ON t.session_id = s.id"
        " WHERE s.ignored = 0 AND t.started_at >= ? GROUP BY s.tool",
        (start,),
    ).fetchall()
    counts = {row["tool"]: row["n"] for row in rows}
    facts.sessions_claude = counts.get("claude", 0)
    facts.sessions_codex = counts.get("codex", 0)
    return facts


def material(conn: sqlite3.Connection, ws_id: str, start: float) -> str:
    turns = conn.execute(
        "SELECT t.prompt, t.last_assistant_message FROM turns t JOIN sessions s ON s.id = t.session_id"
        " WHERE s.workstream_id = ? AND t.started_at >= ? ORDER BY t.started_at",
        (ws_id, start),
    ).fetchall()
    chunks = []
    for turn in turns:
        if turn["prompt"]:
            chunks.append("User: " + " ".join(turn["prompt"].split())[:500])
        if turn["last_assistant_message"]:
            chunks.append("Agent: " + " ".join(turn["last_assistant_message"].split())[:700])
    text = "\n".join(chunks)
    return text[-MATERIAL_CHARS:]


def normalize_sentence(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    sentence = " ".join(text.split())
    if not sentence or sentence[0] in "-*#>`" or "**" in sentence or "`" in sentence:
        return None
    if sentence[-1] not in ".!?":
        sentence += "."
    if len(sentence) > SENTENCE_LIMIT:
        return None
    return sentence


def schema_for(ids: list[str]) -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["workstream_id", "text"],
                    "properties": {
                        "workstream_id": {"type": "string", "enum": ids},
                        "text": {"type": "string"},
                    },
                },
            }
        },
    }


def write_texts(conn: sqlite3.Connection, facts: Facts, cfg: Config, call=llm.structured, attempts: int = 2) -> None:
    start = facts.day.timestamp()
    wanted: dict[str, tuple[str, sqlite3.Row, str]] = {}
    for kind, group in (("outcome", facts.done), ("progress", facts.active)):
        for ws in group:
            text = material(conn, ws["id"], start)
            if text:
                wanted[ws["id"]] = (kind, ws, text)
    if not wanted or cfg.llm is None:
        return

    blocks = []
    for ws_id, (kind, ws, text) in wanted.items():
        blocks.append(f"### workstream_id: {ws_id}\nkind: {kind}\ntitle: {ws['title']}\nmaterial:\n{text}")
    user = "Write one text for each workstream below.\n\n" + "\n\n".join(blocks)
    ids = list(wanted)

    for _ in range(attempts):
        try:
            result = call(cfg.llm, cfg.llm.digest_model, SYSTEM, user, "digest_lines", schema_for(ids))
        except llm.LLMError as error:
            logs.write(f"model call for digest_lines failed: {error}")
            continue
        seen: dict[str, int] = {}
        for item in result.get("items", []) if isinstance(result, dict) else []:
            ws_id = item.get("workstream_id") if isinstance(item, dict) else None
            if ws_id in wanted:
                seen[ws_id] = seen.get(ws_id, 0) + 1
        for item in result.get("items", []) if isinstance(result, dict) else []:
            ws_id = item.get("workstream_id") if isinstance(item, dict) else None
            if ws_id not in wanted or seen.get(ws_id) != 1 or ws_id in facts.texts:
                continue
            sentence = normalize_sentence(item.get("text"))
            if sentence:
                facts.texts[ws_id] = sentence
        if all(ws_id in facts.texts for ws_id in ids):
            return


# Git and GitHub facts


def run(command: list[str], cwd: str | None = None, timeout: float = 20) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def has_github_remote(repo: str) -> bool:
    result = run(["git", "-C", repo, "remote", "-v"])
    return bool(result and result.returncode == 0 and "github.com" in result.stdout)


def gh_count(repo: str, state: str, query: str) -> int | None:
    result = run(
        ["gh", "pr", "list", "--state", state, "--author", "@me", "--search", query, "--json", "number", "--limit", "200"],
        cwd=repo,
    )
    if result is None or result.returncode != 0:
        return None
    try:
        return len(json.loads(result.stdout or "[]"))
    except ValueError:
        return None


def pr_for_branch(repo: str, branch: str) -> str:
    result = run(["gh", "pr", "list", "--head", branch, "--state", "all", "--json", "number", "--limit", "1"], cwd=repo)
    if result is None or result.returncode != 0:
        return DASH
    try:
        found = json.loads(result.stdout or "[]")
    except ValueError:
        return DASH
    return f"#{found[0]['number']}" if found else DASH


def commits_today(repo: str, since_iso: str) -> set[str] | None:
    email = run(["git", "-C", repo, "config", "user.email"])
    if email is None or email.returncode != 0 or not email.stdout.strip():
        return None
    result = run(
        ["git", "-C", repo, "log", "--all", "--no-merges", f"--since={since_iso}",
         f"--author={email.stdout.strip()}", "--format=%H"]
    )
    if result is None or result.returncode != 0:
        return None
    return set(result.stdout.split())


def gather_git(conn: sqlite3.Connection, facts: Facts) -> None:
    start = facts.day.timestamp()
    since_iso = facts.day.isoformat(timespec="seconds")
    repos = sorted({
        row["repo"]
        for row in conn.execute(
            "SELECT DISTINCT s.repo FROM sessions s JOIN turns t ON t.session_id = s.id"
            " WHERE s.ignored = 0 AND s.repo IS NOT NULL AND t.started_at >= ?",
            (start,),
        ).fetchall()
    })
    branch_targets = [
        ws for ws in facts.done + facts.active
        if ws["repo"] and ws["branch"] and not db.is_default_branch(ws["branch"])
    ]

    with ThreadPoolExecutor(max_workers=8) as pool:
        commit_jobs = [pool.submit(commits_today, repo, since_iso) for repo in repos]
        github_repos = [repo for repo, ok in zip(repos, pool.map(has_github_remote, repos)) if ok]
        opened_jobs = [pool.submit(gh_count, repo, "all", f"created:>={since_iso}") for repo in github_repos]
        merged_jobs = [pool.submit(gh_count, repo, "merged", f"merged:>={since_iso}") for repo in github_repos]
        pr_jobs = {ws["id"]: pool.submit(pr_for_branch, ws["repo"], ws["branch"]) for ws in branch_targets}

        hashes: set[str] = set()
        commits_ok = True
        for job in commit_jobs:
            found = job.result()
            if found is None:
                commits_ok = False
            else:
                hashes |= found
        facts.commits = str(len(hashes)) if commits_ok else DASH

        opened = [job.result() for job in opened_jobs]
        merged = [job.result() for job in merged_jobs]
        facts.prs_opened = DASH if None in opened else str(sum(opened))
        facts.prs_merged = DASH if None in merged else str(sum(merged))
        facts.prs = {ws_id: job.result() for ws_id, job in pr_jobs.items()}


# Rendering


def render(facts: Facts) -> str:
    def branch(ws: sqlite3.Row) -> str:
        return ws["branch"] or DASH

    def pr(ws: sqlite3.Row) -> str:
        return facts.prs.get(ws["id"], DASH)

    def status(ws: sqlite3.Row) -> str:
        return db.STATUS_LABELS[ws["status"]]

    lines = [f"# Workboard · {facts.day.strftime('%a %Y-%m-%d')}", ""]

    lines.append(f"## Done today ({len(facts.done)})")
    for ws in facts.done:
        lines.append(f"- {ws['title']} · {branch(ws)} · {pr(ws)}")
        lines.append(f"  {facts.texts.get(ws['id'], DASH)}")
    lines.append("")

    lines.append(f"## Active ({len(facts.active)})")
    for ws in facts.active:
        lines.append(f"- {ws['title']} · {status(ws)} · {branch(ws)} · {pr(ws)}")
        lines.append(f"  Today: {facts.texts.get(ws['id'], DASH)}")
    lines.append("")

    lines.append(f"## Waiting / Blocked ({len(facts.waiting_blocked)})")
    for ws in facts.waiting_blocked:
        lines.append(f"- {ws['title']} · {status(ws)} since {date_of(ws['status_changed_at'])}")
    lines.append("")

    lines.append(f"## Not touched today ({len(facts.untouched)})")
    for ws in facts.untouched:
        lines.append(f"- {ws['title']} · {status(ws)} · last touched {date_of(touched_at(ws))}")
    lines.append("")

    lines.append("## Totals")
    total = facts.sessions_claude + facts.sessions_codex
    lines.append(
        f"sessions {total} (claude {facts.sessions_claude} · codex {facts.sessions_codex})"
        f" · commits {facts.commits} · PRs opened {facts.prs_opened} · merged {facts.prs_merged}"
    )
    return "\n".join(lines) + "\n"


def build(conn: sqlite3.Connection, cfg: Config, now: datetime | None = None, with_git: bool = True, call=llm.structured) -> str:
    facts = gather(conn, midnight(now))
    write_texts(conn, facts, cfg, call=call)
    if with_git:
        gather_git(conn, facts)
    return render(facts)


def write(text: str, day: datetime) -> Path:
    out_dir = paths.daily_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{day.strftime('%Y-%m-%d')}.md"
    path.write_text(text, encoding="utf-8")
    return path
