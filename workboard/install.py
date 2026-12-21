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
PLUGIN_NAME = "workboard.10s.sh"
SWIFTBAR_DOMAIN = "com.ameba.SwiftBar"
SWIFTBAR_APP = Path("/Applications/SwiftBar.app")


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


def plugin_text() -> str:
    return (
        "#!/bin/sh\n"
        "# <swiftbar.title>Workboard</swiftbar.title>\n"
        "# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>\n"
        "# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>\n"
        "# <swiftbar.hideDisablePlugin>true</swiftbar.hideDisablePlugin>\n"
        f"exec {shlex.quote(sys.executable)} {shlex.quote(str(paths.WB_SCRIPT))} swiftbar\n"
    )


def swiftbar_plugin_dir() -> Path | None:
    result = subprocess.run(
        ["defaults", "read", SWIFTBAR_DOMAIN, "PluginDirectory"], capture_output=True, text=True
    )
    value = result.stdout.strip()
    return Path(os.path.expanduser(value)) if result.returncode == 0 and value else None


def install_plugin(dry_run: bool) -> list[str]:
    plugin_dir = paths.swiftbar_dir()
    plugin = plugin_dir / PLUGIN_NAME
    lines = []
    if dry_run:
        lines.append(f"would write  {plugin}")
    else:
        plugin_dir.mkdir(parents=True, exist_ok=True)
        plugin.write_text(plugin_text(), encoding="utf-8")
        plugin.chmod(0o755)
        lines.append(f"wrote  {plugin}")

    configured = swiftbar_plugin_dir()
    if configured is None:
        if dry_run:
            lines.append(f"would set SwiftBar plugin folder to {plugin_dir}")
        else:
            subprocess.run(["defaults", "write", SWIFTBAR_DOMAIN, "PluginDirectory", str(plugin_dir)], check=True)
            lines.append(f"set SwiftBar plugin folder to {plugin_dir}")
    elif configured.resolve() != plugin_dir.resolve():
        link = configured / PLUGIN_NAME
        if dry_run:
            lines.append(f"would link  {link} -> {plugin}")
        else:
            configured.mkdir(parents=True, exist_ok=True)
            if link.is_symlink() or link.exists():
                link.unlink()
            link.symlink_to(plugin)
            lines.append(f"linked  {link} -> {plugin}")
    return lines


def uninstall_plugin(dry_run: bool) -> list[str]:
    lines = []
    candidates = [paths.swiftbar_dir() / PLUGIN_NAME]
    configured = swiftbar_plugin_dir()
    if configured is not None:
        candidates.append(configured / PLUGIN_NAME)
    for candidate in dict.fromkeys(candidates):
        if candidate.is_symlink() or candidate.exists():
            if not dry_run:
                candidate.unlink()
            lines.append(("would remove  " if dry_run else "removed  ") + str(candidate))
    return lines


def install(dry_run: bool = False) -> list[str]:
    lines = [
        update_hooks_file(claude_settings_path(), CLAUDE_EVENTS, hook_command("claude"), dry_run, CLAUDE_ASYNC_EVENTS),
        update_hooks_file(codex_hooks_path(), CODEX_EVENTS, hook_command("codex"), dry_run),
    ]
    lines += install_plugin(dry_run)
    if not dry_run:
        db.connect().close()
    lines.append("")
    lines.append("Next steps:")
    lines.append("- Codex runs new hooks only after you approve them: open Codex and review them in /hooks.")
    lines.append("- Claude Code sessions that are already open keep their old hooks; new sessions pick these up.")
    if not SWIFTBAR_APP.exists():
        lines.append("- Install SwiftBar: brew install --cask swiftbar")
    if not paths.config_path().exists():
        lines.append(f"- Configure the model endpoint in {paths.config_path()} (see config.example.toml).")
    return lines


def uninstall(dry_run: bool = False) -> list[str]:
    lines = [
        update_hooks_file(claude_settings_path(), CLAUDE_EVENTS, None, dry_run),
        update_hooks_file(codex_hooks_path(), CODEX_EVENTS, None, dry_run),
    ]
    lines += uninstall_plugin(dry_run)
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
    checks.append((SWIFTBAR_APP.exists(), "SwiftBar installed"))
    checks.append(((paths.swiftbar_dir() / PLUGIN_NAME).exists(), "menu bar plugin written"))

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
