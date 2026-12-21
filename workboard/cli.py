"""Command line entry point: `wb`.

Modules are imported inside each command so the hook path stays fast.
"""

from __future__ import annotations

import argparse
import os
import sys

EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")


def ensure_path() -> None:
    """Menu bar apps start commands with a minimal PATH; git, gh and ps must still resolve."""
    current = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(current + [p for p in EXTRA_PATH if p not in current])


def log_error(context: str) -> None:
    from workboard import logs

    logs.write(context, with_traceback=True)


def cmd_hook(args: argparse.Namespace) -> int:
    from workboard import hooks

    try:
        hooks.run_hook(args.tool, sys.stdin.read())
    except Exception:
        log_error(f"hook {args.tool}")
    return 0  # never interrupt the agent


def cmd_background(args: argparse.Namespace) -> int:
    from workboard import actions, classify, config, db

    conn = db.connect()
    try:
        if args.kind == "classify":
            classify.run(conn, args.session, config.load())
        elif args.kind == "classify-pending":
            from workboard import adopt

            adopt.classify_pending(conn, config.load())
        elif args.kind == "terminal":
            actions.capture_terminal(conn, args.session)
    except Exception:
        log_error(f"background {args.kind} {args.session}")
    finally:
        conn.close()
    return 0


def cmd_ls(args: argparse.Namespace) -> int:
    from workboard import actions, db, gitinfo

    conn = db.connect()
    live = actions.mark_dead_sessions_ended(conn)
    statuses = None if args.all else db.OPEN_STATUSES
    for ws in db.list_workstreams(conn, statuses):
        branch = f" @ {ws['branch']}" if ws["branch"] else ""
        print(f"{ws['id']}  [{db.STATUS_LABELS[ws['status']]}]  {ws['title']}  ({gitinfo.repo_name(ws['repo'])}{branch})")
        for session in db.sessions_for_workstream(conn, ws["id"]):
            state = session["state"] if session["id"] in live or not session["pid"] else "ended"
            label = session["terminal_title"] or ""
            print(f"    {session['tool']:<6} {session['native_id'][:8]}  {state:<11} {label}")
    unsorted = conn.execute(
        "SELECT * FROM sessions WHERE ignored = 0 AND prompt_count > 0 AND assignment IN (?, ?)",
        (db.ASSIGN_PENDING, db.ASSIGN_UNSORTED),
    ).fetchall()
    if unsorted:
        print("Unsorted:")
        for session in unsorted:
            hint = session["suggested_title"] or session["suggested_workstream_id"] or "-"
            print(f"    {session['tool']:<6} {session['native_id'][:8]}  {session['assignment']:<9} suggestion: {hint}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    from workboard import actions, db

    conn = db.connect()
    ws = actions.set_status(conn, args.workstream, args.status)
    print(f"{ws['title']}: {db.STATUS_LABELS[ws['status']]}")
    return 0


def cmd_attach(args: argparse.Namespace) -> int:
    from workboard import actions, db

    actions.attach(db.connect(), args.session, args.workstream)
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    from workboard import actions, db

    conn = db.connect()
    title = " ".join(args.title).strip() or None
    if args.use_suggested and not title:
        title = actions.resolve_session(conn, args.session)["suggested_title"]
    ws_id = actions.new_workstream(conn, args.session, title)
    if ws_id:
        print(ws_id)
    return 0


def cmd_dismiss(args: argparse.Namespace) -> int:
    from workboard import actions, db

    actions.dismiss(db.connect(), args.session)
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    from workboard import actions, db

    actions.rename(db.connect(), args.workstream, " ".join(args.title).strip() or None)
    return 0


def cmd_go(args: argparse.Namespace) -> int:
    from workboard import actions, db

    print(actions.go(db.connect(), args.session))
    return 0


def cmd_go_workstream(args: argparse.Namespace) -> int:
    from workboard import actions, db

    print(actions.go_workstream(db.connect(), args.workstream))
    return 0


def cmd_today(args: argparse.Namespace) -> int:
    import subprocess

    from workboard import config, db, digest

    cfg = config.load()
    conn = db.connect()
    day = digest.midnight()
    text = digest.build(conn, cfg)
    path = digest.write(text, day)
    if args.print:
        print(text, end="")
    else:
        print(path)
    if not args.no_open:
        subprocess.run([*cfg.digest_open_command, str(path)], check=False)
    return 0


def cmd_json(args: argparse.Namespace) -> int:
    import json

    from workboard import db, snapshot

    try:
        data = snapshot.build(db.connect())
    except Exception:
        log_error("json")
        data = {"error": "Workboard could not read the board. See ~/.workboard/log/workboard.log."}
    print(json.dumps(data, ensure_ascii=False))
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    from workboard import install

    for line in install.install(dry_run=args.dry_run):
        print(line)
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    from workboard import install

    for line in install.uninstall(dry_run=args.dry_run):
        print(line)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from workboard import install

    ok = True
    for good, line in install.doctor():
        ok = ok and good
        print(("ok    " if good else "FAIL  ") + line)
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    from workboard.db import STATUSES

    parser = argparse.ArgumentParser(prog="wb", description="A board for terminal coding-agent sessions.")
    sub = parser.add_subparsers(dest="command", required=True)

    hook = sub.add_parser("hook", help="record a hook event read from stdin")
    hook.add_argument("tool", choices=["claude", "codex"])
    hook.set_defaults(func=cmd_hook)

    background = sub.add_parser("_bg", help=argparse.SUPPRESS)
    background.add_argument("kind", choices=["classify", "classify-pending", "terminal"])
    background.add_argument("session")
    background.set_defaults(func=cmd_background)

    ls = sub.add_parser("ls", help="list workstreams and their sessions")
    ls.add_argument("--all", action="store_true", help="include done and dropped workstreams")
    ls.set_defaults(func=cmd_ls)

    status = sub.add_parser("status", help="set a workstream's status")
    status.add_argument("workstream", help="id, id prefix or title prefix")
    status.add_argument("status", choices=STATUSES)
    status.set_defaults(func=cmd_status)

    attach = sub.add_parser("attach", help="move a session into a workstream")
    attach.add_argument("session")
    attach.add_argument("workstream")
    attach.set_defaults(func=cmd_attach)

    new = sub.add_parser("new", help="start a new workstream from a session")
    new.add_argument("session")
    new.add_argument("title", nargs="*")
    new.add_argument("--use-suggested", action="store_true")
    new.set_defaults(func=cmd_new)

    dismiss = sub.add_parser("dismiss", help="leave a session out of the board")
    dismiss.add_argument("session")
    dismiss.set_defaults(func=cmd_dismiss)

    rename = sub.add_parser("rename", help="rename a workstream")
    rename.add_argument("workstream")
    rename.add_argument("title", nargs="*")
    rename.set_defaults(func=cmd_rename)

    go = sub.add_parser("go", help="bring a session's tab forward, or resume it")
    go.add_argument("session")
    go.set_defaults(func=cmd_go)

    go_ws = sub.add_parser("go-ws", help="go to a workstream's latest session")
    go_ws.add_argument("workstream")
    go_ws.set_defaults(func=cmd_go_workstream)

    today = sub.add_parser("today", help="write today's digest")
    today.add_argument("--no-open", action="store_true")
    today.add_argument("--print", action="store_true")
    today.set_defaults(func=cmd_today)

    board_json = sub.add_parser("json", help="print the board as JSON for the menu bar app")
    board_json.set_defaults(func=cmd_json)

    install = sub.add_parser("install", help="add hooks for Claude Code and Codex, and build the menu bar app")
    install.add_argument("--dry-run", action="store_true")
    install.set_defaults(func=cmd_install)

    uninstall = sub.add_parser("uninstall", help="remove the hooks and the menu bar app")
    uninstall.add_argument("--dry-run", action="store_true")
    uninstall.set_defaults(func=cmd_uninstall)

    doctor = sub.add_parser("doctor", help="check the setup")
    doctor.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    ensure_path()
    args = build_parser().parse_args(argv)
    if args.func in (cmd_hook, cmd_background, cmd_json):
        return args.func(args)
    from workboard.actions import ActionError

    try:
        return args.func(args)
    except (ActionError, ValueError) as error:
        print(f"wb: {error}", file=sys.stderr)
        if not sys.stdin.isatty():
            from workboard import macos

            macos.notify(str(error))
        return 1
