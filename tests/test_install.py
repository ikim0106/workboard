import json
import unittest

from workboard import install, paths


class MergeHooksTest(unittest.TestCase):
    def setUp(self):
        self.command = install.hook_command("claude")
        self.other = {"hooks": [{"type": "command", "command": "afplay done.aiff"}]}
        self.settings = {"model": "x", "hooks": {"Stop": [self.other]}}

    def test_adds_one_handler_per_event_and_keeps_others(self):
        merged = install.merged_hooks(self.settings, install.CLAUDE_EVENTS, self.command)
        self.assertEqual(merged["model"], "x")
        self.assertEqual(set(merged["hooks"]), set(install.CLAUDE_EVENTS))
        self.assertEqual(merged["hooks"]["Stop"][0], self.other)
        for event in install.CLAUDE_EVENTS:
            ours = [h for g in merged["hooks"][event] for h in g["hooks"] if install.is_ours(h)]
            self.assertEqual(len(ours), 1)
            self.assertEqual(ours[0]["timeout"], install.HOOK_TIMEOUT_SECONDS)

    def test_async_only_where_asked(self):
        merged = install.merged_hooks({}, install.CLAUDE_EVENTS, self.command, install.CLAUDE_ASYNC_EVENTS)
        for event in install.CLAUDE_EVENTS:
            handler = merged["hooks"][event][0]["hooks"][0]
            self.assertEqual(handler.get("async", False), event in install.CLAUDE_ASYNC_EVENTS)

    def test_install_is_idempotent(self):
        once = install.merged_hooks(self.settings, install.CLAUDE_EVENTS, self.command)
        twice = install.merged_hooks(once, install.CLAUDE_EVENTS, self.command)
        self.assertEqual(once, twice)

    def test_uninstall_removes_only_ours(self):
        merged = install.merged_hooks(self.settings, install.CLAUDE_EVENTS, self.command)
        removed = install.merged_hooks(merged, install.CLAUDE_EVENTS, None)
        self.assertEqual(removed, self.settings)

    def test_uninstall_drops_an_empty_hooks_key(self):
        merged = install.merged_hooks({}, install.CODEX_EVENTS, self.command)
        self.assertEqual(install.merged_hooks(merged, install.CODEX_EVENTS, None), {})

    def test_hook_command_points_at_this_checkout(self):
        self.assertIn(str(paths.WB_SCRIPT), self.command)
        self.assertTrue(self.command.endswith(" hook claude"))
        json.dumps(install.merged_hooks({}, install.CLAUDE_EVENTS, self.command))


if __name__ == "__main__":
    unittest.main()
