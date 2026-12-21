import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from workboard import adopt, db, macos, snapshot, sources
from workboard.macos import Terminal

from tests.helpers import StoreTestCase


class AgentHomes(StoreTestCase):
    """Fake ~/.claude and ~/.codex folders next to the temporary store."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        self.claude = root / "claude"
        self.codex = root / "codex"
        (self.claude / "sessions").mkdir(parents=True)
        (self.claude / "projects" / "-src-app").mkdir(parents=True)
        (self.codex / "sessions" / "2026" / "12" / "21").mkdir(parents=True)
        patcher = mock.patch.dict(os.environ, {"WORKBOARD_CLAUDE_HOME": str(self.claude), "WORKBOARD_CODEX_HOME": str(self.codex)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git_patch = mock.patch("workboard.gitinfo.info", return_value=self.git_info)
        self.git_patch.start()
        self.addCleanup(self.git_patch.stop)

    def write_jsonl(self, path: Path, entries: list[dict]) -> None:
        path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")

    def claude_session(self, session_id="c1", pid=None, name="Fix chips", status="idle", kind="interactive"):
        pid = pid or os.getpid()  # a live pid
        (self.claude / "sessions" / f"{pid}.json").write_text(json.dumps(
            {"pid": pid, "sessionId": session_id, "cwd": "/src/app", "kind": kind, "name": name, "status": status}
        ))
        self.write_jsonl(self.claude / "projects" / "-src-app" / f"{session_id}.jsonl", [
            {"type": "user", "message": {"content": "<command-name>/clear</command-name>"}, "timestamp": "2026-12-21T01:00:00Z"},
            {"type": "user", "message": {"content": "fix the chip parser"}, "timestamp": "2026-12-21T01:00:05Z"},
            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}, "timestamp": "2026-12-21T01:00:09Z"},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done"}]}},
            {"type": "ai-title", "title": name},
            {"type": "user", "message": {"content": [{"type": "text", "text": "now add a test"}]}, "timestamp": "2026-12-21T01:05:00Z"},
        ])

    def codex_thread(self, thread_id="t1", name="Audit trip validation run", originator="codex-tui"):
        with (self.codex / "session_index.jsonl").open("a") as handle:
            handle.write(json.dumps({"id": thread_id, "thread_name": name, "updated_at": "2026-12-21T02:00:00Z"}) + "\n")
        self.write_jsonl(self.codex / "sessions" / "2026" / "12" / "21" / f"rollout-2026-12-21T02-00-00-{thread_id}.jsonl", [
            {"type": "session_meta", "payload": {"id": thread_id, "cwd": "/src/app", "originator": originator}},
            {"type": "response_item", "timestamp": "2026-12-21T02:00:01Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "# AGENTS.md instructions"}]}},
            {"type": "response_item", "timestamp": "2026-12-21T02:00:02Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "audit the trip validation run"}]}},
        ])


class SourcesTest(AgentHomes):
    def test_claude_registry_and_transcript(self):
        self.claude_session()
        self.claude_session(session_id="dead", pid=999_999_9)
        self.claude_session(session_id="print", pid=os.getppid(), kind="print")
        running = sources.running_claude()
        self.assertEqual([r.session_id for r in running], ["c1"])
        path = sources.claude_transcript("c1")
        self.assertEqual([text for _, text in sources.claude_prompts(path)], ["fix the chip parser", "now add a test"])
        self.assertEqual(sources.claude_title(path), "Fix chips")

    def test_codex_index_and_rollout(self):
        self.codex_thread()
        self.assertEqual(sources.codex_thread_names()["t1"][0], "Audit trip validation run")
        rollout = sources.codex_rollout("t1")
        self.assertEqual([text for _, text in sources.codex_prompts(rollout)], ["audit the trip validation run"])
        self.assertTrue(sources.codex_is_interactive(sources.codex_meta(rollout)))
        self.assertFalse(sources.codex_is_interactive({"originator": "codex_exec"}))


class AdoptTest(AgentHomes):
    def test_running_sessions_are_picked_up_once(self):
        self.claude_session(status="busy")
        self.codex_thread()
        terminals = [
            Terminal("T1", "⠙ Audit trip validation run | app", "/src/app"),
            Terminal("T2", "~/src/app", "/src/app"),
        ]
        added = adopt.adopt(self.conn, sources.running_claude(), terminals)
        self.assertEqual(added, 2)
        self.assertEqual(adopt.adopt(self.conn, sources.running_claude(), terminals), 0)

        claude = db.get_session(self.conn, "claude:c1")
        self.assertEqual(claude["terminal_title"], "Fix chips")
        self.assertEqual(claude["state"], db.STATE_WORKING)
        self.assertEqual(claude["prompt_count"], 2)
        codex = db.get_session(self.conn, "codex:t1")
        self.assertEqual(codex["terminal_id"], "T1")
        self.assertIsNone(codex["pid"])
        self.assertEqual(db.first_prompts(self.conn, "codex:t1"), ["audit the trip validation run"])

    def test_headless_codex_threads_are_skipped(self):
        self.codex_thread(originator="codex_exec")
        added = adopt.adopt(self.conn, [], [Terminal("T1", "Audit trip validation run", "/src/app")])
        self.assertEqual(added, 0)

    def test_pending_sessions_are_sorted_one_by_one(self):
        self.claude_session()
        adopt.adopt(self.conn, sources.running_claude(), None)
        calls = []
        with mock.patch("workboard.classify.run", side_effect=lambda conn, sid, cfg, wait_for_title: calls.append(sid)):
            adopt.classify_pending(self.conn, cfg=None)
        self.assertEqual(calls, ["claude:c1"])
        # A run that decided nothing must not loop forever.
        self.assertEqual(db.get_session(self.conn, "claude:c1")["assignment"], db.ASSIGN_UNSORTED)


class SnapshotTest(AgentHomes):
    def build(self, terminals):
        with mock.patch.object(macos, "all_terminals", return_value=terminals), \
             mock.patch("workboard.adopt.kick_classifier"), \
             mock.patch("workboard.procs.process_table", return_value={os.getpid(): (1, "claude")}):
            return snapshot.build(self.conn)

    def test_board_json_groups_and_states(self):
        self.claude_session(status="busy")
        self.codex_thread()
        terminals = [Terminal("T1", "Audit trip validation run | app", "/src/app")]
        self.build(terminals)
        a = db.create_workstream(self.conn, "Chips", repo="/src/app", branch="fix/shared")
        b = db.create_workstream(self.conn, "Audit", repo="/src/app", branch="fix/shared")
        c = db.create_workstream(self.conn, "Own branch", repo="/src/app", branch="feat/own")
        db.assign_session(self.conn, "claude:c1", a, db.ASSIGN_AUTO)
        db.assign_session(self.conn, "codex:t1", b, db.ASSIGN_AUTO)

        board = self.build(terminals)
        by_title = {w["title"]: w for w in board["workstreams"]}
        self.assertIsNone(by_title["Chips"]["branch"])  # shared checkout branch is hidden
        self.assertEqual(by_title["Own branch"]["branch"], "feat/own")
        self.assertEqual(by_title["Chips"]["sessions"][0]["state"], db.STATE_WORKING)
        self.assertEqual(by_title["Chips"]["sessions"][0]["title"], "Fix chips")
        self.assertTrue(by_title["Audit"]["sessions"][0]["live"])
        self.assertEqual(board["workstreams"][0]["title"], "Chips")  # working first
        self.assertEqual(board["counts"]["working"], 1)
        self.assertEqual(c, by_title["Own branch"]["id"])

        # The Codex tab closes: its session ends.
        board = self.build([])
        audit = next(w for w in board["workstreams"] if w["title"] == "Audit")
        self.assertEqual(audit["sessions"][0]["state"], db.STATE_ENDED)

    def test_unreachable_ghostty_leaves_tab_sessions_alone(self):
        self.codex_thread()
        self.build([Terminal("T1", "Audit trip validation run", "/src/app")])
        self.build(None)
        self.assertNotEqual(db.get_session(self.conn, "codex:t1")["state"], db.STATE_ENDED)


class CodexStateTest(AgentHomes):
    def rollout(self):
        return sources.codex_rollout("t1")

    def append(self, *kinds):
        with self.rollout().open("a") as handle:
            for kind in kinds:
                handle.write(json.dumps({"type": "event_msg", "payload": {"type": kind}}) + "\n")
                handle.write(json.dumps({"type": "response_item", "payload": {"type": "message", "text": "x" * 300}}) + "\n")

    def test_turn_markers_read_from_the_end(self):
        self.codex_thread()
        self.assertIsNone(sources.codex_turn_open(self.rollout()))
        self.append("task_started")
        self.assertTrue(sources.codex_turn_open(self.rollout(), chunk=64))  # markers split across chunks
        self.append("task_complete")
        self.assertFalse(sources.codex_turn_open(self.rollout(), chunk=64))
        self.append("task_started", "turn_aborted")
        self.assertFalse(sources.codex_turn_open(self.rollout(), chunk=64))

    def test_spinner_only_counts_braille_prefix(self):
        self.assertTrue(macos.has_spinner("⠹ Investigate watchdog | backend"))
        self.assertFalse(macos.has_spinner("Investigate watchdog | backend"))
        self.assertFalse(macos.has_spinner("✳ Claude task"))
        self.assertFalse(macos.has_spinner(None))

    def board_state(self, title):
        with mock.patch.object(macos, "all_terminals", return_value=[Terminal("T1", title, "/src/app")]), \
             mock.patch("workboard.adopt.kick_classifier"), \
             mock.patch("workboard.procs.process_table", return_value={}):
            snapshot.build(self.conn)
        return db.get_session(self.conn, "codex:t1")["state"]

    def test_codex_state_follows_log_and_tab_without_hooks(self):
        self.codex_thread()
        self.assertEqual(self.board_state("Audit trip validation run | app"), db.STATE_IDLE)
        self.append("task_started")
        self.assertEqual(self.board_state("Audit trip validation run | app"), db.STATE_WORKING)
        self.append("task_complete")
        self.assertEqual(self.board_state("Audit trip validation run | app"), db.STATE_IDLE)
        self.assertEqual(self.board_state("⠙ Audit trip validation run | app"), db.STATE_WORKING)

    def test_permission_prompt_holds_until_the_log_moves(self):
        self.codex_thread()
        self.append("task_started")
        self.board_state("Audit trip validation run | app")
        later = self.rollout().stat().st_mtime + 5
        self.conn.execute(
            "UPDATE sessions SET state = ?, last_event_at = ? WHERE id = 'codex:t1'", (db.STATE_NEEDS_INPUT, later)
        )
        self.assertEqual(self.board_state("Audit trip validation run | app"), db.STATE_NEEDS_INPUT)
        os.utime(self.rollout(), (later + 5, later + 5))
        self.assertEqual(self.board_state("Audit trip validation run | app"), db.STATE_WORKING)


class TitleVariantsTest(unittest.TestCase):
    def test_variants_cover_cut_off_folder_suffix(self):
        terminal = Terminal("x", "Explain missing 12-14 bucket update | weekly-data-delivery-...", "/src/weekly-data-delivery-skill")
        self.assertIn("Explain missing 12-14 bucket update", macos.title_variants(terminal))


if __name__ == "__main__":
    unittest.main()
