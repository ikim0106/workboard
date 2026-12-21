"""Ghostty tabs, dialogs and notifications through AppleScript."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

# Leading spinner and status glyphs that agents put in tab titles.
TITLE_PREFIX = re.compile(r"^[^\w(\[]+", re.UNICODE)


@dataclass(frozen=True)
class Terminal:
    id: str
    title: str
    working_directory: str


def osascript(lines: list[str], args: list[str] | None = None, timeout: float = 5) -> str | None:
    command = ["osascript"]
    for line in lines:
        command += ["-e", line]
    command += args or []
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.rstrip("\n")


def clean_title(title: str | None, folder: str | None = None) -> str | None:
    """Drop spinner glyphs, and a trailing " | <folder>" that some agents append."""
    if not title:
        return None
    cleaned = TITLE_PREFIX.sub("", title).strip()
    if folder:
        suffix = " | " + os.path.basename(os.path.normpath(folder))
        if cleaned.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
    return cleaned or None


def has_spinner(title: str | None) -> bool:
    """Codex starts its tab title with a braille spinner while a turn runs."""
    return bool(title) and "\u2800" <= title.lstrip()[:1] <= "\u28ff"


def same_dir(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return os.path.realpath(a) == os.path.realpath(b)


def focused_terminal() -> Terminal | None:
    """The terminal the user is typing in, if Ghostty is the frontmost app."""
    if not ghostty_running():
        return None
    output = osascript([
        'tell application "Ghostty"',
        "if not frontmost then return \"\"",
        "set t to focused terminal of selected tab of front window",
        "return (id of t) & linefeed & (name of t) & linefeed & (working directory of t)",
        "end tell",
    ])
    if not output:
        return None
    parts = output.split("\n")
    if len(parts) < 3:
        return None
    return Terminal(id=parts[0], title=parts[1], working_directory=parts[2])


def ghostty_running() -> bool:
    # Asking "is running" never launches the app, unlike a `tell` block.
    return osascript(['return application "Ghostty" is running']) == "true"


def all_terminals() -> list[Terminal] | None:
    """Every Ghostty terminal, [] when Ghostty is not running, None when it cannot be asked."""
    if not ghostty_running():
        return []
    output = osascript([
        'tell application "Ghostty"',
        'set out to ""',
        "repeat with w in windows",
        "repeat with t in tabs of w",
        "repeat with s in terminals of t",
        # `tab` is a Ghostty class inside this block, so spell out the tab character.
        "set out to out & (id of s) & (character id 9) & (name of s) & (character id 9) & (working directory of s) & linefeed",
        "end repeat",
        "end repeat",
        "end repeat",
        "return out",
        "end tell",
    ])
    if output is None:
        return None
    terminals = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            terminals.append(Terminal(*parts))
    return terminals


def title_variants(terminal: Terminal) -> set[str]:
    """Names a tab title can stand for: cleaned, and without a trailing " | <folder>" (even a cut-off one)."""
    variants = set()
    cleaned = clean_title(terminal.title, terminal.working_directory)
    if cleaned:
        variants.add(cleaned)
        if " | " in cleaned:
            variants.add(cleaned.rsplit(" | ", 1)[0].strip())
    return variants


def focus(terminal_id: str) -> bool:
    output = osascript(
        [
            "on run argv",
            'tell application "Ghostty"',
            "repeat with w in windows",
            "repeat with t in tabs of w",
            "repeat with s in terminals of t",
            "if (id of s) is (item 1 of argv) then",
            "focus s",
            "activate",
            'return "ok"',
            "end if",
            "end repeat",
            "end repeat",
            "end repeat",
            'return "missing"',
            "end tell",
            "end run",
        ],
        [terminal_id],
    )
    return output == "ok"


def open_tab(working_directory: str, command: str) -> bool:
    """Open a new Ghostty tab in a folder and type a command into its shell."""
    output = osascript(
        [
            "on run argv",
            'tell application "Ghostty"',
            "set cfg to new surface configuration",
            "set initial working directory of cfg to (item 1 of argv)",
            "set initial input of cfg to (item 2 of argv) & linefeed",
            "if (count of windows) > 0 then",
            "new tab in front window with configuration cfg",
            "else",
            "new window with configuration cfg",
            "end if",
            "activate",
            'return "ok"',
            "end tell",
            "end run",
        ],
        [working_directory, command],
    )
    return output == "ok"


def ask_text(prompt: str, default: str = "") -> str | None:
    output = osascript(
        [
            "on run argv",
            "activate",
            "set reply to display dialog (item 1 of argv) default answer (item 2 of argv)"
            ' with title "Workboard" buttons {"Cancel", "OK"} default button "OK"',
            "return text returned of reply",
            "end run",
        ],
        [prompt, default],
        timeout=600,
    )
    if output is None:
        return None
    return output.strip() or None


def notify(message: str) -> None:
    osascript(
        ["on run argv", 'display notification (item 1 of argv) with title "Workboard"', "end run"],
        [message],
    )
