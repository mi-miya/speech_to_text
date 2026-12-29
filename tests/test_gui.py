"""タスクバーのボタンのメニューの確認。"""
import unittest

from app.gui import build_commands


class BuildCommandsTests(unittest.TestCase):
    def label(self, enabled):
        return dict(c for c in build_commands(enabled) if c)["keep_mic_open"]

    def test_keep_mic_open_is_marked_only_when_enabled(self):
        self.assertTrue(self.label(True).startswith("✓ "))
        self.assertFalse(self.label(False).startswith("✓"))


if __name__ == "__main__":
    unittest.main()
