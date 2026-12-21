import unittest
from datetime import datetime

from workboard import db, digest, llm
from workboard.config import Config

from tests.helpers import StoreTestCase, llm_config

NOW = datetime(2026, 12, 21, 18, 0).astimezone()
TODAY_10 = NOW.replace(hour=10).timestamp()
DAYS = 86400


class DigestTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = llm_config()
        c = self.conn
        # Finished today, with work today.
        self.done = db.create_workstream(c, "Fix chip parsing", "/src/app", "fix/chips", at=TODAY_10 - 2 * DAYS)
        self.work("s-done", self.done, "make the drawer chip test pass", "Fixed the drawer case.")
        db.set_status(c, self.done, "done", at=TODAY_10 + 600)
        # Active and worked on today.
        self.active = db.create_workstream(c, "Release 26.12 rollout", "/src/app", "main", at=TODAY_10 - DAYS)
        self.work("s-active", self.active, "move rollout to 50%", "Rollout is at 50%.")
        # Waiting since yesterday.
        self.waiting = db.create_workstream(c, "Backend schema review", "/src/backend", None, at=TODAY_10 - 3 * DAYS)
        db.set_status(c, self.waiting, "waiting", at=TODAY_10 - DAYS)
        # Active but untouched for two days.
        self.idle = db.create_workstream(c, "Data delivery skill", "/src/backend", None, at=TODAY_10 - 2 * DAYS)
        # Dropped: never listed.
        dropped = db.create_workstream(c, "Old idea", None, None, at=TODAY_10 - 5 * DAYS)
        db.set_status(c, dropped, "dropped", at=TODAY_10)

    def work(self, native: str, ws_id: str, prompt: str, answer: str) -> None:
        self.clock.value = TODAY_10
        self.event("claude", "UserPromptSubmit", native, prompt=prompt)
        db.assign_session(self.conn, f"claude:{native}", ws_id, db.ASSIGN_MANUAL)
        self.clock.advance(300)
        self.event("claude", "Stop", native, last_assistant_message=answer)

    def build(self, call=None, cfg=None):
        return digest.build(self.conn, cfg or self.cfg, now=NOW, with_git=False, call=call or self.good_model)

    def good_model(self, cfg, model, system, user, name, schema):
        self.assertIn("make the drawer chip test pass", user)
        self.assertEqual(sorted(schema["properties"]["items"]["items"]["properties"]["workstream_id"]["enum"]),
                         sorted([self.done, self.active]))
        return {"items": [
            {"workstream_id": self.done, "text": "Fixed the drawer chip case and merged the parser fix"},
            {"workstream_id": self.active, "text": "Moved the 26.12 rollout to 50%."},
        ]}

    def test_renders_the_fixed_template(self):
        idle_date = datetime.fromtimestamp(TODAY_10 - 2 * DAYS).strftime("%Y-%m-%d")
        waiting_date = datetime.fromtimestamp(TODAY_10 - DAYS).strftime("%Y-%m-%d")
        expected = f"""# Workboard · Mon 2026-12-21

## Done today (1)
- Fix chip parsing · fix/chips · —
  Fixed the drawer chip case and merged the parser fix.

## Active (1)
- Release 26.12 rollout · Active · main · —
  Today: Moved the 26.12 rollout to 50%.

## Waiting / Blocked (1)
- Backend schema review · Waiting since {waiting_date}

## Not touched today (1)
- Data delivery skill · Active · last touched {idle_date}

## Totals
sessions 2 (claude 2 · codex 0) · commits — · PRs opened — · merged —
"""
        self.assertEqual(self.build(), expected)

    def test_invalid_sentences_become_a_dash_after_one_retry(self):
        calls = []

        def model(cfg, model, system, user, name, schema):
            calls.append(1)
            return {"items": [
                {"workstream_id": self.done, "text": "x" * 200},
                {"workstream_id": self.active, "text": "- **Moved** the rollout"},
            ]}

        text = self.build(call=model)
        self.assertEqual(len(calls), 2)
        self.assertIn("- Fix chip parsing · fix/chips · —\n  —\n", text)
        self.assertIn("  Today: —\n", text)

    def test_valid_items_survive_a_partial_failure(self):
        responses = [
            {"items": [{"workstream_id": self.done, "text": "Fixed the drawer chip case."}]},
            llm.LLMError("timeout"),
        ]

        def model(*args):
            response = responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        text = self.build(call=model)
        self.assertIn("  Fixed the drawer chip case.\n", text)
        self.assertIn("  Today: —\n", text)

    def test_without_a_model_every_sentence_is_a_dash(self):
        text = self.build(cfg=Config(llm=None))
        self.assertIn("  Today: —\n", text)

    def test_empty_board_keeps_every_section(self):
        self.conn.execute("DELETE FROM turns")
        self.conn.execute("DELETE FROM sessions")
        self.conn.execute("DELETE FROM workstreams")
        text = self.build()
        for header in ("## Done today (0)", "## Active (0)", "## Waiting / Blocked (0)", "## Not touched today (0)", "## Totals"):
            self.assertIn(header, text)


class SentenceTest(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(digest.normalize_sentence("  Fixed   it "), "Fixed it.")
        self.assertEqual(digest.normalize_sentence("Done!"), "Done!")
        self.assertIsNone(digest.normalize_sentence(""))
        self.assertIsNone(digest.normalize_sentence("`code` here"))
        self.assertIsNone(digest.normalize_sentence("# heading"))
        self.assertIsNone(digest.normalize_sentence("a" * 120))
        self.assertIsNone(digest.normalize_sentence(None))


if __name__ == "__main__":
    unittest.main()
