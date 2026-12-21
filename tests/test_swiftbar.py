import unittest

from workboard import db, swiftbar

from tests.helpers import StoreTestCase


class MenuTest(StoreTestCase):
    def render(self, live=None):
        menu = swiftbar.Menu(self.conn, python="/py", script="/wb", now=self.clock() + 120, live=live or set())
        return menu.render()

    def test_groups_workstreams_by_status_with_actions(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="fix | the chips")
        ws_id = db.create_workstream(self.conn, "Fix chip parsing", "/src/app", "fix/chips", at=self.clock())
        db.assign_session(self.conn, "claude:s1", ws_id, db.ASSIGN_AUTO)
        blocked = db.create_workstream(self.conn, "Backend review", "/src/backend", None, at=self.clock())
        db.set_status(self.conn, blocked, "blocked")

        out = self.render(live={"claude:s1"})
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("2 | sfimage=rectangle.stack"))
        self.assertIn("Active (1)", out)
        self.assertIn("Blocked (1)", out)
        self.assertIn("◐ Fix chip parsing  ·  app/fix/chips  ·  2m", out)
        self.assertIn(f"param2=status param3={ws_id} param4=done", out)
        self.assertIn("--Status: Active", out)
        self.assertIn(f"param2=status param3={ws_id} param4=active terminal=false refresh=true checked=true", out)
        self.assertIn("----◐ claude · fix ¦ the chips · 2m", out)
        self.assertIn("param2=go param3=claude:s1", out)

    def test_unsorted_sessions_offer_the_suggestion(self):
        self.event("codex", "UserPromptSubmit", "c1", prompt="look at the staging deploy")
        ws_id = db.create_workstream(self.conn, "Staging deploy", at=self.clock())
        self.conn.execute(
            "UPDATE sessions SET assignment = ?, suggested_workstream_id = ? WHERE id = ?",
            (db.ASSIGN_UNSORTED, ws_id, "codex:c1"),
        )
        out = self.render()
        self.assertIn("1 ?1 |", out.splitlines()[0])
        self.assertIn("Unsorted (1)", out)
        self.assertIn(f"--Add to “Staging deploy” | emojize=false symbolize=false ansi=false bash=/py param1=/wb param2=attach param3=codex:c1 param4={ws_id}", out)
        self.assertIn("param2=dismiss param3=codex:c1", out)

    def test_needs_input_shows_in_the_title(self):
        self.event("claude", "UserPromptSubmit", "s1", prompt="deploy")
        ws_id = db.create_workstream(self.conn, "Deploy", at=self.clock())
        db.assign_session(self.conn, "claude:s1", ws_id, db.ASSIGN_AUTO)
        self.event("claude", "Notification", "s1", message="Claude needs your permission to use Bash")
        out = self.render(live={"claude:s1"})
        self.assertTrue(out.splitlines()[0].startswith("1 ●1 |"))
        self.assertIn("● Deploy", out)

    def test_done_today_can_be_reopened(self):
        ws_id = db.create_workstream(self.conn, "Shipped thing", at=self.clock())
        db.set_status(self.conn, ws_id, "done", at=self.clock())
        out = self.render()
        self.assertIn("Done today (1)", out)
        self.assertIn(f"param2=status param3={ws_id} param4=active", out)

    def test_text_is_sanitized(self):
        self.assertEqual(swiftbar.text("--a | b\nc"), "a ¦ b c")
        self.assertEqual(swiftbar.text("x" * 70, 10), "xxxxxxxxx…")


if __name__ == "__main__":
    unittest.main()
