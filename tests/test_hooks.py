import json
import tempfile
import unittest
from pathlib import Path

from workboard import db, procs
from workboard.hooks import last_assistant_text

from tests.helpers import StoreTestCase


class RecorderTest(StoreTestCase):
    def session(self, key: str = "claude:s1"):
        return db.get_session(self.conn, key)

    def test_prompt_and_stop_record_a_turn_and_states(self):
        self.event("claude", "SessionStart", "s1", source="startup")
        self.assertEqual(self.session()["state"], db.STATE_IDLE)

        self.clock.advance(5)
        self.event("claude", "UserPromptSubmit", "s1", prompt="fix the chip parser")
        session = self.session()
        self.assertEqual(session["state"], db.STATE_WORKING)
        self.assertEqual(session["prompt_count"], 1)
        self.assertEqual(session["pid"], 4242)
        self.assertEqual(session["pid_comm"], "claude")

        self.clock.advance(30)
        self.event("claude", "Stop", "s1", last_assistant_message="Fixed it.")
        self.assertEqual(self.session()["state"], db.STATE_IDLE)
        turn = self.conn.execute("SELECT * FROM turns").fetchone()
        self.assertEqual(turn["prompt"], "fix the chip parser")
        self.assertEqual(turn["last_assistant_message"], "Fixed it.")
        self.assertEqual(turn["ended_at"], self.clock())

    def test_classification_runs_at_first_and_third_prompt_only(self):
        for index in range(4):
            self.event("codex", "UserPromptSubmit", "c1", prompt=f"p{index}", turn_id=str(index))
        kinds = [kind for kind, _ in self.spawned]
        self.assertEqual(kinds, ["classify", "classify"])

    def test_sorted_session_is_not_classified_again(self):
        self.event("codex", "UserPromptSubmit", "c1", prompt="p1")
        ws_id = db.create_workstream(self.conn, "Chip parser")
        db.assign_session(self.conn, "codex:c1", ws_id, db.ASSIGN_AUTO)
        self.spawned.clear()
        self.event("codex", "UserPromptSubmit", "c1", prompt="p2")
        self.event("codex", "UserPromptSubmit", "c1", prompt="p3")
        self.assertEqual(self.spawned, [])

    def test_prompt_touches_the_assigned_workstream(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="hello")
        ws_id = db.create_workstream(self.conn, "Chip parser", at=self.clock())
        db.assign_session(self.conn, "claude:s1", ws_id, db.ASSIGN_AUTO)
        self.clock.advance(600)
        self.git_info = self.git_info.__class__(repo="/src/app", worktree="/src/app", branch="fix/chips")
        self.event("claude", "UserPromptSubmit", "s1", prompt="again")
        ws = db.get_workstream(self.conn, ws_id)
        self.assertEqual(ws["last_activity_at"], self.clock())
        self.assertEqual(ws["branch"], "fix/chips")

    def test_terminal_lookup_is_spawned_when_enabled(self):
        self.recorder(terminal_lookup=True).handle(
            "claude", {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "x", "cwd": "/src/app"}
        )
        self.assertIn(("terminal", "claude:s1"), self.spawned)

    def test_non_interactive_runs_are_ignored(self):
        self.agent = procs.AgentProcess(pid=7, comm="codex", args="codex exec --json do something")
        self.event("codex", "UserPromptSubmit", "c9", prompt="automated")
        self.assertEqual(self.session("codex:c9")["ignored"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0], 0)
        self.assertEqual(self.spawned, [])

    def test_subagent_prompts_are_ignored(self):
        self.event("codex", "UserPromptSubmit", "c1", prompt="sub task", agent_id="a1", agent_type="worker")
        self.assertIsNone(self.session("codex:c1"))

    def test_permission_prompt_marks_needs_input_until_stop(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="deploy")
        self.event("claude", "Notification", "s1", message="Claude needs your permission to use Bash")
        self.assertEqual(self.session()["state"], db.STATE_NEEDS_INPUT)
        self.event("claude", "Notification", "s1", message="Claude is waiting for your input")
        self.assertEqual(self.session()["state"], db.STATE_NEEDS_INPUT)
        self.event("claude", "Stop", "s1")
        self.assertEqual(self.session()["state"], db.STATE_IDLE)

    def test_notification_type_wins_over_message_text(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="x")
        self.event("claude", "Notification", "s1", notification_type="idle_prompt", message="permission maybe")
        self.assertEqual(self.session()["state"], db.STATE_WORKING)
        self.event("claude", "Notification", "s1", notification_type="permission_prompt", message="Needs approval")
        self.assertEqual(self.session()["state"], db.STATE_NEEDS_INPUT)

    def test_codex_permission_request_marks_needs_input(self):
        self.event("codex", "UserPromptSubmit", "c1", prompt="run")
        self.event("codex", "PermissionRequest", "c1", tool_name="Bash", tool_input={})
        self.assertEqual(self.session("codex:c1")["state"], db.STATE_NEEDS_INPUT)

    def test_session_end_and_resume(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="work")
        self.event("claude", "SessionEnd", "s1", reason="clear")
        session = self.session()
        self.assertEqual(session["state"], db.STATE_ENDED)
        self.assertIsNotNone(session["ended_at"])
        open_turns = self.conn.execute("SELECT COUNT(*) FROM turns WHERE ended_at IS NULL").fetchone()[0]
        self.assertEqual(open_turns, 0)

        self.agent = procs.AgentProcess(pid=5555, comm="claude", args="claude --resume s1")
        self.event("claude", "SessionStart", "s1", source="resume")
        session = self.session()
        self.assertEqual(session["state"], db.STATE_IDLE)
        self.assertIsNone(session["ended_at"])
        self.assertEqual(session["pid"], 5555)

    def test_late_stop_still_records_the_reply(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="work")
        self.event("claude", "SessionEnd", "s1", reason="other")
        self.event("claude", "Stop", "s1", last_assistant_message="Done late.")
        reply = self.conn.execute("SELECT last_assistant_message FROM turns").fetchone()[0]
        self.assertEqual(reply, "Done late.")

    def test_session_end_backfills_the_reply_from_the_transcript(self):
        entry = {"type": "assistant", "message": {"content": [{"type": "text", "text": "From transcript"}]}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text(json.dumps(entry) + "\n")
            self.event("claude", "UserPromptSubmit", "s1", prompt="work")
            self.event("claude", "SessionEnd", "s1", reason="other", transcript_path=str(path))
        reply = self.conn.execute("SELECT last_assistant_message FROM turns").fetchone()[0]
        self.assertEqual(reply, "From transcript")

    def test_unknown_events_are_ignored(self):
        self.event("claude", "PreCompact", "s1")
        self.assertIsNone(self.session())


class TranscriptTest(unittest.TestCase):
    def test_reads_the_newest_assistant_text(self):
        entries = [
            {"type": "user", "message": {"role": "user", "content": "hi"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "First answer"}]}},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Final answer"}]}},
            {"type": "system", "subtype": "stop"},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "t.jsonl"
            path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")
            self.assertEqual(last_assistant_text(str(path)), "Final answer")

    def test_missing_file_returns_none(self):
        self.assertIsNone(last_assistant_text("/nonexistent/t.jsonl"))


class AgentProcessTest(unittest.TestCase):
    def test_interactive_detection(self):
        cases = [
            ("claude", "claude", True),
            ("claude", "claude --resume abc", True),
            ("claude", "claude -p summarize", False),
            ("codex", "codex", True),
            ("codex", "codex resume 123", True),
            ("codex", "codex exec do it", False),
            ("codex", "codex -m gpt review", False),
        ]
        for comm, args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(procs.AgentProcess(1, comm, args).interactive, expected)


if __name__ == "__main__":
    unittest.main()
