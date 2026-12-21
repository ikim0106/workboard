# workboard

A menu bar board for terminal coding-agent sessions (Claude Code and Codex CLI), grouped into workstreams.

Running several agent sessions at once makes it hard to remember what each tab was for and what is finished. Workboard records every session through the agents' own hooks, sorts sessions into workstreams (one piece of work that can span several sessions and both tools), and shows them in the macOS menu bar. You set each workstream's status yourself; at the end of the day, one click writes a fixed-format digest.

## How it works

- **Hooks** in Claude Code and Codex record each session's folder, branch, prompts and last reply in a local SQLite file (`~/.workboard/workboard.db`). They print nothing and always exit 0, so they never interrupt an agent. Non-interactive runs (`claude -p`, `codex exec`) and subagents are left out.
- **Sorting**: after a session's first prompt (and again after the third if it was unclear), a model compares it with your open workstreams and your past corrections. A clear answer is applied; an unclear one puts the session under **Unsorted** with a suggestion. Without a model, sessions on the same feature branch are grouped and the rest wait under Unsorted.
- **Statuses are yours**: Active, Waiting, Blocked, Done, Dropped. The model never sets them.
- **Session facts** come from hooks: ◐ working, ● waiting on a permission prompt, ○ idle, · ended.
- **Go to session** brings a live session's Ghostty tab forward (the tab is linked when you type a prompt in it), or reopens an ended session with `claude --resume` / `codex resume` in a new tab.
- **Today's digest** writes `~/.workboard/daily/YYYY-MM-DD.md` from a fixed template. Code fills every field from the board, git and `gh`; the model writes only the one-sentence outcome and progress lines, through a strict schema. Anything that fails validation is shown as `—`.

## Setup

Requirements: macOS, Python 3.11+, [SwiftBar](https://github.com/swiftbar/SwiftBar), Ghostty (for tab switching), `git`, and `gh` (for PR counts).

```sh
brew install --cask swiftbar
mkdir -p ~/.config/workboard
cp config.example.toml ~/.config/workboard/config.toml   # then edit it
bin/wb install      # hooks for Claude Code and Codex, plus the menu bar plugin
bin/wb doctor
```

`wb install` backs up `~/.claude/settings.json` and `~/.codex/hooks.json` to `~/.workboard/backups/` before changing them, and only adds or removes its own entries. Codex runs new hooks only after you approve them in Codex's `/hooks` screen. Claude Code sessions that are already open keep their old hooks.

`bin/wb uninstall` removes the hooks and the plugin and keeps your data.

## Command line

```sh
wb ls [--all]                 # workstreams and their sessions
wb status <workstream> done   # id, id prefix or title prefix
wb attach <session> <workstream>
wb new <session> [title]
wb rename <workstream> [title]
wb go <session>               # focus its tab, or resume it
wb today [--print] [--no-open]
```

## Tests

```sh
python3 -m unittest discover -s tests -t .
```
