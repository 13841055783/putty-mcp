"""模拟窗口和剪贴板，验证读取新鲜度、窗口隔离及 MCP 参数。"""

import asyncio
from contextlib import ExitStack
import sys
import unittest
from unittest.mock import patch

from putty_lib import window_reader
from putty_lib.window_history import WindowHistory


@unittest.skipUnless(sys.platform == "win32", "窗口读取测试需要 Windows 和 pywin32")
class WindowReaderTests(unittest.TestCase):
    def setUp(self):
        self.contexts = ExitStack()
        self.addCleanup(self.contexts.close)
        self.windows = [{"hwnd": 123, "pid": 42, "title": "host-A"}]
        self.contexts.enter_context(patch.object(window_reader, "list_putty_windows", return_value=self.windows))
        self.contexts.enter_context(patch.object(window_reader, "window_history", WindowHistory()))

    def test_invalid_pid_never_falls_back_to_only_window(self):
        result = window_reader.resolve_putty_window(process_id=999)
        self.assertFalse(result["success"])

    def test_conflicting_selectors_are_rejected(self):
        self.windows.append({"hwnd": 456, "pid": 99, "title": "host-B"})
        result = window_reader.resolve_putty_window(process_id=42, host="host-B")
        self.assertFalse(result["success"])

    def test_ambiguous_title_is_rejected(self):
        self.windows.append({"hwnd": 456, "pid": 99, "title": "host-A"})
        result = window_reader.resolve_putty_window(host="host-A")
        self.assertFalse(result["success"])

    def test_valid_window_selection(self):
        result = window_reader.resolve_putty_window(host="HOST-a", process_id=42)
        self.assertTrue(result["success"])
        self.assertEqual(result["hwnd"], 123)

    def test_limits_are_validated_before_window_or_clipboard_access(self):
        with patch.object(window_reader, "_copy_window_text") as copy:
            for name in ("tail_lines", "max_chars"):
                for value in (0, -1, True, 1.5):
                    with self.subTest(name=name, value=value):
                        result = window_reader.read_putty_window(**{name: value})
                        self.assertFalse(result["success"])
            copy.assert_not_called()

    def test_full_tail_and_incremental_reads(self):
        with patch.object(window_reader, "_copy_window_text", side_effect=["a\nb\n", "a\nb\nc\n"]):
            first = window_reader.read_putty_window(process_id=42, tail_lines=1)
            second = window_reader.read_putty_window(process_id=42, cursor=first["cursor"])
        self.assertEqual(first["content"], "b\n")
        self.assertEqual(second["content"], "\nc")
        self.assertTrue(second["incremental"])
        self.assertEqual(second["window_title"], "host-A")

    def test_failed_copy_does_not_return_stale_text(self):
        with patch.object(window_reader, "_copy_window_text", side_effect=TimeoutError("未更新")):
            result = window_reader.read_putty_window()
        self.assertFalse(result["success"])
        self.assertIsNone(result["content"])

    def test_clear_tool_invalidates_existing_read_cursor(self):
        from putty_lib import window_send

        with patch.object(window_reader, "_copy_window_text", return_value="#\r\n"), \
                patch.object(window_send, "window_history", window_reader.window_history), \
                patch.object(window_send.win32gui, "PostMessage"), \
                patch.object(window_send.time, "sleep"):
            first = window_reader.read_putty_window(process_id=42)
            self.assertTrue(window_send.clear_putty_window(process_id=42)["success"])
            second = window_reader.read_putty_window(process_id=42, cursor=first["cursor"])
        self.assertEqual(second["reset_reason"], "history_clear_requested")

    def test_initial_clipboard_busy_is_retried(self):
        with patch.object(window_reader.win32clipboard, "OpenClipboard", side_effect=[OSError(5, "忙"), None]) as opened, \
                patch.object(window_reader.win32clipboard, "GetClipboardData", return_value="原文本"), \
                patch.object(window_reader.win32clipboard, "CloseClipboard"), \
                patch.object(window_reader.time, "sleep"):
            self.assertEqual(window_reader._clipboard_text(), "原文本")
        self.assertEqual(opened.call_count, 2)

    def test_initial_clipboard_busy_stops_at_deadline(self):
        with patch.object(window_reader.win32clipboard, "OpenClipboard", side_effect=OSError(5, "忙")), \
                patch.object(window_reader.time, "monotonic", side_effect=[0, 0.5, 2]), \
                patch.object(window_reader.time, "sleep"):
            with self.assertRaises(OSError):
                window_reader._clipboard_text()

    def test_initial_clipboard_read_not_ready_is_retried(self):
        for error_code in (5, 1418):
            with self.subTest(error_code=error_code), \
                    patch.object(window_reader.win32clipboard, "OpenClipboard") as opened, \
                    patch.object(window_reader.win32clipboard, "GetClipboardData", side_effect=[OSError(error_code, "未就绪"), "原文本"]), \
                    patch.object(window_reader.win32clipboard, "CloseClipboard"), \
                    patch.object(window_reader.time, "sleep"):
                self.assertEqual(window_reader._clipboard_text(), "原文本")
                self.assertEqual(opened.call_count, 2)

    def test_mcp_schema_and_forwarding(self):
        import putty_mcp

        tool = next(t for t in asyncio.run(putty_mcp.mcp.list_tools()) if t.name == "putty_read_window")
        self.assertTrue({"cursor", "tail_lines", "max_chars"}.issubset(tool.inputSchema["properties"]))
        with patch.object(window_reader, "read_putty_window", return_value={"success": True}) as read:
            putty_mcp.putty_read_window(process_id=42, cursor="token", tail_lines=5, max_chars=100)
        read.assert_called_once_with(
            host=None, title_substring=None, process_id=42, cursor="token", tail_lines=5, max_chars=100,
        )


@unittest.skipUnless(sys.platform == "win32", "剪贴板测试需要 Windows 和 pywin32")
class ClipboardFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.contexts = ExitStack()
        self.addCleanup(self.contexts.close)
        self.contexts.enter_context(patch.object(window_reader, "_clipboard_text", return_value="原剪贴板"))
        self.sequence = self.contexts.enter_context(patch.object(
            window_reader.win32clipboard, "GetClipboardSequenceNumber", side_effect=[10, 11, 11, 11],
        ))
        self.owner = self.contexts.enter_context(patch.object(
            window_reader.win32clipboard, "GetClipboardOwner", return_value=123,
        ))
        self.open = self.contexts.enter_context(patch.object(window_reader.win32clipboard, "OpenClipboard"))
        self.close = self.contexts.enter_context(patch.object(window_reader.win32clipboard, "CloseClipboard"))
        self.get = self.contexts.enter_context(patch.object(
            window_reader.win32clipboard, "GetClipboardData", return_value="终端文本",
        ))
        self.empty = self.contexts.enter_context(patch.object(window_reader.win32clipboard, "EmptyClipboard"))
        self.set = self.contexts.enter_context(patch.object(window_reader.win32clipboard, "SetClipboardData"))
        self.send = self.contexts.enter_context(patch.object(window_reader.win32gui, "SendMessageTimeout"))

    def test_accepts_fresh_target_copy_and_restores_text(self):
        self.assertEqual(window_reader._copy_window_text(123), "终端文本")
        self.set.assert_called_once_with(window_reader.win32con.CF_UNICODETEXT, "原剪贴板")

    def test_unchanged_sequence_never_reads_old_clipboard(self):
        self.sequence.side_effect = None
        self.sequence.return_value = 10
        with patch.object(window_reader.time, "monotonic", side_effect=[0, 0.5, 2]), \
                patch.object(window_reader.time, "sleep"):
            with self.assertRaises(TimeoutError):
                window_reader._copy_window_text(123)
        self.get.assert_not_called()
        self.set.assert_not_called()

    def test_other_window_copy_is_rejected(self):
        self.owner.return_value = 456
        with self.assertRaises(RuntimeError):
            window_reader._copy_window_text(123)
        self.get.assert_not_called()
        self.set.assert_not_called()

    def test_restore_does_not_overwrite_new_user_clipboard(self):
        self.sequence.side_effect = [10, 11, 11, 12]
        self.assertEqual(window_reader._copy_window_text(123), "终端文本")
        self.set.assert_not_called()
        self.empty.assert_not_called()

    def test_busy_clipboard_is_retried_within_deadline(self):
        self.open.side_effect = [RuntimeError("忙"), None, None]
        self.sequence.side_effect = [10, 11, 11, 11, 11]
        with patch.object(window_reader.time, "sleep"):
            self.assertEqual(window_reader._copy_window_text(123), "终端文本")

    def test_fresh_copy_read_not_ready_is_reopened_and_verified(self):
        self.get.side_effect = [OSError(1418, "未就绪"), "终端文本"]
        self.sequence.side_effect = [10, 11, 11, 11, 11]
        with patch.object(window_reader.time, "sleep"):
            self.assertEqual(window_reader._copy_window_text(123), "终端文本")
        self.assertEqual(self.get.call_count, 2)
        self.assertEqual(self.owner.call_count, 2)
        self.assertEqual(self.open.call_count, 3)

    def test_already_closed_clipboard_does_not_mask_valid_copy(self):
        self.close.side_effect = OSError(1418, "剪贴板已关闭")
        self.assertEqual(window_reader._copy_window_text(123), "终端文本")

    def test_other_clipboard_close_errors_are_not_ignored(self):
        self.close.side_effect = OSError(5, "拒绝访问")
        with self.assertRaises(OSError):
            window_reader._close_clipboard()


if __name__ == "__main__":
    unittest.main()
