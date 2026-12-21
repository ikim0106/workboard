# workboard

A menu bar board for terminal coding-agent sessions (Claude Code and Codex CLI), grouped into workstreams.

Running several agent sessions at once makes it hard to remember what each tab was for and what is finished. Workboard records every session through the agents' own hooks, picks up sessions that were already running, sorts them into workstreams (one piece of work that can span several sessions and both tools), and shows them in a native menu bar panel. You set each workstream's status yourself; at the end of the day, one click writes a fixed-format digest.

## How it works

- **Already-running sessions** are picked up from Claude Code's session registry and from Ghostty tabs whose title matches a Codex thread name, with their earlier prompts read from the agents' own logs.
- **Hooks** in Claude Code and Codex record each session's folder, branch, prompts and last reply in a local SQLite file (`~/.workboard/workboard.db`). They print nothing and always exit 0, so they never interrupt an agent. Non-interactive runs (`claude -p`, `codex exec`) and subagents are left out.
- **Sorting**: after a session's first prompt (and again after the third if it was unclear), a model compares it with your open workstreams and your past corrections. A clear answer is applied; an unclear one puts the session under **Unsorted** with a suggestion. Without a model, sessions on the same feature branch are grouped and the rest wait under Unsorted.
- **Statuses are yours**: Active, Waiting, Blocked, Done, Dropped. The model never sets them.
- **Session state** comes from the hooks and Claude Code's registry: Working, Needs you (a permission prompt), Idle, Closed.
- **Go to session** finds the session's Ghostty tab by the title the agent gives it and brings it forward, or reopens a closed session with `claude --resume` / `codex resume` in a new tab.
- **Today's digest** writes `~/.workboard/daily/YYYY-MM-DD.md` from a fixed template. Code fills every field from the board, git and `gh`; the model writes only the one-sentence outcome and progress lines, through a strict schema. Anything that fails validation is shown as `—`.

## Setup

Requirements: macOS 14+, Python 3.11+, Xcode or its command line tools (to build the menu bar app), Ghostty (for tab switching), `git`, and `gh` (for PR counts).

```sh
mkdir -p ~/.config/workboard
cp config.example.toml ~/.config/workboard/config.toml   # then edit it
bin/wb install      # hooks for Claude Code and Codex, plus the menu bar app
bin/wb doctor
```

`wb install` backs up `~/.claude/settings.json` and `~/.codex/hooks.json` to `~/.workboard/backups/` before changing them, and only adds or removes its own entries. It builds `Workboard.app` into `~/Applications` and starts it now and at login (`~/Library/LaunchAgents/local.workboard.bar.plist`). Codex runs new hooks only after you approve them in Codex's `/hooks` screen. The first time, macOS asks whether Workboard may control Ghostty; allow it so tabs can be found.

`bin/wb uninstall` removes the hooks and the app and keeps your data.

## Menu bar app

`macos/WorkboardBar` is a SwiftUI `MenuBarExtra` that reads `wb json` every few seconds while open and runs `wb` for every action, so all logic stays in the Python package. To check a design change without a screen, render the panel to an image:

```sh
swift build -c release --package-path macos/WorkboardBar
bin/wb json > /tmp/board.json
macos/WorkboardBar/.build/release/WorkboardBar --snapshot /tmp/panel.png --json /tmp/board.json --dark
```

## Command line

```sh
wb ls [--all]                 # workstreams and their sessions
wb status <workstream> done   # id, id prefix or title prefix
wb attach <session> <workstream>
wb new <session> [title]
wb rename <workstream> [title]
wb go <session>               # focus its tab, or resume it
wb today [--print] [--no-open]
wb json                       # the board, as the app reads it
wb doctor
```

## Tests

```sh
python3 -m unittest discover -s tests -t .
```
