import unittest

from workboard import classify, db, llm
from workboard.config import Config

from tests.helpers import StoreTestCase, llm_config


def fake_model(*responses):
    calls = []
    queue = list(responses)

    def call(cfg, model, system, user, name, schema):
        calls.append(user)
        response = queue.pop(0) if queue else queue_default
        if isinstance(response, Exception):
            raise response
        return response

    queue_default = responses[-1] if responses else {}
    call.calls = calls
    return call


class ClassifyTest(StoreTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = llm_config()
        self.event("claude", "UserPromptSubmit", "s1", prompt="the chip test still fails on the drawer case")

    def run_classify(self, call, cfg=None):
        classify.run(self.conn, "claude:s1", cfg or self.cfg, call=call, wait_for_title=0)
        return db.get_session(self.conn, "claude:s1")

    def test_confident_attach_assigns_the_session(self):
        ws_id = db.create_workstream(self.conn, "Fix chip parsing", repo="/src/app", branch="fix/chips")
        call = fake_model({"action": "attach", "workstream_id": ws_id, "new_title": None, "confidence": "high"})
        session = self.run_classify(call)
        self.assertEqual(session["workstream_id"], ws_id)
        self.assertEqual(session["assignment"], db.ASSIGN_AUTO)
        self.assertIn(f"[{ws_id}] Fix chip parsing", call.calls[0])
        self.assertIn("the chip test still fails", call.calls[0])

    def test_confident_new_creates_a_workstream(self):
        call = fake_model({"action": "new", "workstream_id": None, "new_title": "Drawer chip test", "confidence": "high"})
        session = self.run_classify(call)
        ws = db.get_workstream(self.conn, session["workstream_id"])
        self.assertEqual(ws["title"], "Drawer chip test")
        self.assertEqual(ws["repo"], "/src/app")
        self.assertEqual(ws["status"], "active")

    def test_unclear_answer_leaves_a_suggestion(self):
        ws_id = db.create_workstream(self.conn, "Fix chip parsing")
        call = fake_model({"action": "attach", "workstream_id": ws_id, "new_title": None, "confidence": "low"})
        session = self.run_classify(call)
        self.assertIsNone(session["workstream_id"])
        self.assertEqual(session["assignment"], db.ASSIGN_UNSORTED)
        self.assertEqual(session["suggested_workstream_id"], ws_id)

    def test_invalid_answers_fall_back_to_the_branch_rule(self):
        self.git_info = self.git_info.__class__(repo="/src/app", worktree="/src/app", branch="fix/chips")
        self.event("claude", "UserPromptSubmit", "s1", prompt="again")
        ws_id = db.create_workstream(self.conn, "Fix chip parsing", repo="/src/app", branch="fix/chips")
        call = fake_model({"action": "attach", "workstream_id": "w-unknown", "new_title": None, "confidence": "high"})
        session = self.run_classify(call)
        self.assertEqual(len(call.calls), 2)  # one retry
        self.assertEqual(session["workstream_id"], ws_id)

    def test_model_errors_fall_back_to_unsorted(self):
        call = fake_model(llm.LLMError("down"))
        session = self.run_classify(call)
        self.assertEqual(session["assignment"], db.ASSIGN_UNSORTED)
        self.assertEqual(session["suggested_title"], "the chip test still fails on the drawer case")

    def test_without_a_model_the_branch_rule_is_used(self):
        session = self.run_classify(fake_model(), cfg=Config(llm=None))
        self.assertEqual(session["assignment"], db.ASSIGN_UNSORTED)

    def test_manual_choice_is_never_overwritten(self):
        ws_id = db.create_workstream(self.conn, "Mine")
        db.assign_session(self.conn, "claude:s1", ws_id, db.ASSIGN_MANUAL)
        call = fake_model({"action": "new", "workstream_id": None, "new_title": "Other", "confidence": "high"})
        session = self.run_classify(call)
        self.assertEqual(session["workstream_id"], ws_id)
        self.assertEqual(call.calls, [])

    def test_corrections_are_sent_as_examples(self):
        db.record_correction(self.conn, 'claude in app: "ship 26.12"', "Release 26.12 rollout")
        call = fake_model({"action": "new", "workstream_id": None, "new_title": "Drawer chip test", "confidence": "high"})
        self.run_classify(call)
        self.assertIn('-> "Release 26.12 rollout"', call.calls[0])


if __name__ == "__main__":
    unittest.main()
