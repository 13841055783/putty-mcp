"""验证增量读取、输出限制和历史变化报告，不依赖 Windows。"""

import unittest

from putty_lib.window_history import WindowHistory


class WindowHistoryTests(unittest.TestCase):
    def setUp(self):
        self.history = WindowHistory()
        self.window = (123, 42)

    def read(self, text, **kwargs):
        return self.history.read(text, self.window, **kwargs)

    def test_full_read_preserves_original_text(self):
        result = self.read("历史\r\n[root]#\r\n")
        self.assertEqual(result["content"], "历史\r\n[root]#\r\n")
        self.assertFalse(result["incremental"])
        self.assertFalse(result["history_reset"])

    def test_input_after_prompt_is_incremental(self):
        first = self.read("历史\r\n[root]#\r\n")
        result = self.read("历史\r\n[root]# pwd\r\n/root\r\n[root]#\r\n", cursor=first["cursor"])
        self.assertEqual(result["content"], " pwd\r\n/root\r\n[root]#")
        self.assertTrue(result["incremental"])
        self.assertFalse(result["history_reset"])

    def test_unchanged_snapshot_returns_empty_content(self):
        first = self.read("[root]#\r\n")
        result = self.read("[root]#\r\n", cursor=first["cursor"])
        self.assertEqual(result["content"], "")
        self.assertTrue(result["incremental"])

    def test_limits_apply_to_output_not_cursor_baseline(self):
        first = self.read("a\nb\nc\n", tail_lines=2, max_chars=2)
        self.assertEqual(first["content"], "c\n")
        self.assertTrue(first["truncated"])
        self.assertEqual(first["omitted_chars"], 4)
        result = self.read("a\nb\nc\nd\n", cursor=first["cursor"])
        self.assertEqual(result["content"], "\nd")

    def test_limits_also_apply_to_incremental_content(self):
        first = self.read("a\n")
        result = self.read("a\nb\nc\nd\n", cursor=first["cursor"], tail_lines=1, max_chars=1)
        self.assertEqual(result["content"], "d")
        self.assertTrue(result["incremental"])
        self.assertTrue(result["truncated"])

    def test_shortened_or_rewritten_history_reports_reset(self):
        for text in ("new\n", "different history\n"):
            with self.subTest(text=text):
                first = self.read("old history\n")
                result = self.read(text, cursor=first["cursor"])
                self.assertTrue(result["history_reset"])
                self.assertEqual(result["reset_reason"], "history_changed")
                self.assertFalse(result["incremental"])
                self.assertEqual(result["content"], text)

    def test_unknown_cursor_returns_labeled_full_snapshot(self):
        result = self.read("now\n", cursor="expired")
        self.assertEqual(result["reset_reason"], "cursor_expired")
        self.assertEqual(result["content"], "now\n")
        self.assertTrue(result["history_reset"])

    def test_cache_eviction_and_process_restart_expire_cursors(self):
        history = WindowHistory(capacity=1)
        first = history.read("a", self.window)
        history.read("b", self.window)
        result = history.read("c", self.window, cursor=first["cursor"])
        self.assertEqual(result["reset_reason"], "cursor_expired")
        result = WindowHistory().read("a", self.window, cursor=first["cursor"])
        self.assertEqual(result["reset_reason"], "cursor_expired")

    def test_cursor_cannot_be_used_for_another_window(self):
        first = self.read("a")
        for window in ((999, 42), (123, 999)):
            with self.subTest(window=window):
                result = self.history.read("a", window, cursor=first["cursor"])
                self.assertFalse(result["success"])
                self.assertIsNone(result["content"])

    def test_explicit_clear_invalidates_even_identical_text(self):
        first = self.read("[root]#\r\n")
        self.history.invalidate(self.window[0])
        result = self.read("[root]#\r\n", cursor=first["cursor"])
        self.assertEqual(result["reset_reason"], "history_clear_requested")
        self.assertTrue(result["history_reset"])

    def test_independent_consumers_do_not_advance_each_other(self):
        first = self.read("a")
        one = self.read("abc", cursor=first["cursor"])
        two = self.read("abcd", cursor=first["cursor"])
        self.assertEqual(one["content"], "bc")
        self.assertEqual(two["content"], "bcd")

    def test_unicode_and_empty_snapshots(self):
        first = self.read("")
        result = self.read("中文😀\r\n", cursor=first["cursor"])
        self.assertEqual(result["content"], "中文😀")
        self.assertTrue(result["incremental"])


if __name__ == "__main__":
    unittest.main()
