"""Add and remove the hooks and the menu bar plugin. Every file is backed up before it changes."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from workboard import config, db, paths

CLAUDE_EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "Notification", "SessionEnd")
CODEX_EVENTS = ("SessionStart", "UserPromptSubmit", "Stop", "PermissionRequest", "SessionEnd")
# Claude Code runs these in the background so a prompt never waits on workboard.
# Stop stays synchronous: it fires after the reply is shown, and a background
# Stop can be cut off when the process exits. Start and end keep their order.
CLAUDE_ASYNC_EVENTS = ("UserPromptSubmit", "Notification")
HOOK_TIMEOUT_SECONDS = 10
LEGACY_PLUGIN = "workboard.10s.sh"
SWIFTBAR_DOMAIN = "com.ameba.SwiftBar"
AGENT_LABEL = "local.workboard.bar"
BUILD_SCRIPT = paths.PACKAGE_DIR.parent / "macos" / "build-app.sh"


def claude_settings_path() -> Path:
    return Path(os.environ.get("WORKBOARD_CLAUDE_SETTINGS") or Path.home() / ".claude" / "settings.json")


def codex_hooks_path() -> Path:
    return Path(os.environ.get("WORKBOARD_CODEX_HOOKS") or Path.home() / ".codex" / "hooks.json")


def hook_command(tool: str) -> str:
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(paths.WB_SCRIPT))} hook {tool}"


def is_ours(handler: dict) -> bool:
    command = handler.get("command", "") if isinstance(handler, dict) else ""
    return str(paths.WB_SCRIPT) in command and " hook " in command


def read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if text.strip() else {}


def backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    target_dir = paths.backups_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = target_dir / f"{path.parent.name}-{path.name}.{stamp}"
    shutil.copy2(path, target)
    return target


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".workboard-tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


def without_ours(groups: list) -> list:
    cleaned = []
    for group in groups:
        if not isinstance(group, dict):
            cleaned.append(group)
            continue
        handlers = [h for h in group.get("hooks", []) if not is_ours(h)]
        if handlers:
            cleaned.append({**group, "hooks": handlers})
    return cleaned


def merged_hooks(
    data: dict, events: tuple[str, ...], command: str | None, async_events: tuple[str, ...] = ()
) -> dict:
    """Return data with our handler set on each event (or removed when command is None)."""
    data = dict(data)
    hooks = dict(data.get("hooks") or {})
    for event in set(events) | {e for e in hooks if isinstance(hooks.get(e), list)}:
        groups = without_ours(hooks.get(event) or [])
        if command is not None and event in events:
            handler = {"type": "command", "command": command, "timeout": HOOK_TIMEOUT_SECONDS}
            if event in async_events:
                handler["async"] = True
            groups.append({"hooks": [handler]})
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    return data


def update_hooks_file(
    path: Path, events: tuple[str, ...], command: str | None, dry_run: bool, async_events: tuple[str, ...] = ()
) -> str:
    current = read_json(path)
    updated = merged_hooks(current, events, command, async_events)
    if updated == current:
        return f"unchanged  {path}"
    if dry_run:
        return f"would update  {path}"
    saved = backup(path)
    write_json(path, updated)
    return f"updated  {path}" + (f"  (backup: {saved})" if saved else "")


def app_path() -> Path:
    return Path(os.environ.get("WORKBOARD_APP_DIR") or Path.home() / "Applications") / "Workboard.app"


def agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{AGENT_LABEL}.plist"


def agent_plist() -> str:
    executable = app_path() / "Contents" / "MacOS" / "Workboard"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        f"    <key>Label</key><string>{AGENT_LABEL}</string>\n"
        f"    <key>ProgramArguments</key><array><string>{executable}</string></array>\n"
        "    <key>RunAtLoad</key><true/>\n"
        "    <key>ProcessType</key><string>Interactive</string>\n"
        "</dict>\n</plist>\n"
    )


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install_app(dry_run: bool) -> list[str]:
    """Build Workboard.app, install it, and start it now and at every login."""
    if dry_run:
        return [f"would build and install  {app_path()}", f"would write  {agent_path()}"]
    if shutil.which("swift") is None:
        return ["skipped the menu bar app: the Swift toolchain (Xcode or its command line tools) is missing"]
    domain = f"gui/{os.getuid()}"
    launchctl("bootout", domain, str(agent_path()))
    subprocess.run(
        [str(BUILD_SCRIPT), sys.executable, str(app_path().parent)],
        check=True,
        capture_output=True,
        text=True,
    )
    agent_path().parent.mkdir(parents=True, exist_ok=True)
    agent_path().write_text(agent_plist(), encoding="utf-8")
    started = launchctl("bootstrap", domain, str(agent_path()))
    lines = [f"installed  {app_path()}", f"wrote  {agent_path()} (starts at login)"]
    lines.append("started the menu bar app" if started.returncode == 0 else f"could not start the app: {started.stderr.strip()}")
    return lines


def uninstall_app(dry_run: bool) -> list[str]:
    lines = []
    if agent_path().exists():
        if not dry_run:
            launchctl("bootout", f"gui/{os.getuid()}", str(agent_path()))
            agent_path().unlink()
        lines.append(("would remove  " if dry_run else "removed  ") + str(agent_path()))
    if app_path().exists():
        if not dry_run:
            shutil.rmtree(app_path())
        lines.append(("would remove  " if dry_run else "removed  ") + str(app_path()))
    return lines


def remove_legacy_plugin(dry_run: bool) -> list[str]:
    """Version 0.1 drew the board with a SwiftBar plugin; take it away."""
    plugin = paths.swiftbar_dir() / LEGACY_PLUGIN
    if not plugin.exists():
        return []
    if dry_run:
        return [f"would remove the old SwiftBar plugin  {plugin}"]
    plugin.unlink()
    result = subprocess.run(
        ["defaults", "read", SWIFTBAR_DOMAIN, "PluginDirectory"], capture_output=True, text=True
    )
    if os.path.expanduser(result.stdout.strip()) == str(paths.swiftbar_dir()):
        subprocess.run(["defaults", "delete", SWIFTBAR_DOMAIN, "PluginDirectory"], capture_output=True)
        subprocess.run(["osascript", "-e", 'quit app "SwiftBar"'], capture_output=True)
    return [f"removed the old SwiftBar plugin  {plugin}"]


def install(dry_run: bool = False) -> list[str]:
    lines = [
        update_hooks_file(claude_settings_path(), CLAUDE_EVENTS, hook_command("claude"), dry_run, CLAUDE_ASYNC_EVENTS),
        update_hooks_file(codex_hooks_path(), CODEX_EVENTS, hook_command("codex"), dry_run),
    ]
    if not dry_run:
        db.connect().close()
    lines += remove_legacy_plugin(dry_run)
    lines += install_app(dry_run)
    lines.append("")
    lines.append("Next steps:")
    lines.append("- Codex runs new hooks only after you approve them: open Codex and review them in /hooks.")
    lines.append("- Sessions that are already running are picked up from Claude Code's registry and Ghostty's tabs.")
    lines.append("- The first time, allow Workboard to control Ghostty so it can find and focus tabs.")
    if not paths.config_path().exists():
        lines.append(f"- Configure the model endpoint in {paths.config_path()} (see config.example.toml).")
    return lines


def uninstall(dry_run: bool = False) -> list[str]:
    lines = [
        update_hooks_file(claude_settings_path(), CLAUDE_EVENTS, None, dry_run),
        update_hooks_file(codex_hooks_path(), CODEX_EVENTS, None, dry_run),
    ]
    lines += remove_legacy_plugin(dry_run)
    lines += uninstall_app(dry_run)
    lines.append(f"Data is kept in {paths.home()}; delete it yourself if you want it gone.")
    return lines


def doctor() -> list[tuple[bool, str]]:
    checks: list[tuple[bool, str]] = []

    def hooks_present(path: Path, events: tuple[str, ...]) -> bool:
        try:
            data = read_json(path)
        except ValueError:
            return False
        hooks = data.get("hooks") or {}
        return all(
            any(is_ours(h) for group in hooks.get(event, []) for h in group.get("hooks", []))
            for event in events
        )

    checks.append((hooks_present(claude_settings_path(), CLAUDE_EVENTS), f"Claude Code hooks in {claude_settings_path()}"))
    checks.append((hooks_present(codex_hooks_path(), CODEX_EVENTS), f"Codex hooks in {codex_hooks_path()} (approve them in Codex /hooks)"))
    checks.append((app_path().exists(), f"menu bar app at {app_path()}"))
    checks.append((agent_path().exists(), "menu bar app starts at login"))
    running = launchctl("print", f"gui/{os.getuid()}/{AGENT_LABEL}")
    checks.append((running.returncode == 0 and "state = running" in running.stdout, "menu bar app running"))

    cfg = config.load()
    checks.append((cfg.llm is not None, f"model endpoint configured in {paths.config_path()}"))
    if cfg.llm is not None:
        try:
            key_ok = bool(cfg.llm.api_key())
        except (OSError, subprocess.SubprocessError):
            key_ok = False
        checks.append((key_ok, "API key resolves"))
    try:
        db.connect().close()
        checks.append((True, f"database at {paths.db_path()}"))
    except Exception as error:  # noqa: BLE001 - report any failure
        checks.append((False, f"database at {paths.db_path()}: {error}"))
    return checks
