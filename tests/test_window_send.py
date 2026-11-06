"""验证默认输入方式、回车边界及上传兼容性，不操作真实窗口。"""

import asyncio
from contextlib import ExitStack
import sys
import unittest
from unittest.mock import call, patch

from putty_lib import window_send, window_upload


@unittest.skipUnless(sys.platform == "win32", "窗口发送测试需要 Windows 和 pywin32")
class WindowSendTests(unittest.TestCase):
    def setUp(self):
        self.contexts = ExitStack()
        self.addCleanup(self.contexts.close)
        self.resolve = self.contexts.enter_context(patch.object(
            window_send.window_reader,
            "resolve_putty_window",
            return_value={"success": True, "hwnd": 123, "title": "测试窗口"},
        ))
        self.contexts.enter_context(patch.object(window_send.win32gui, "GetForegroundWindow", return_value=0))
        self.contexts.enter_context(patch.object(window_send.time, "sleep"))

    def test_default_input_never_uses_clipboard(self):
        with patch.object(window_send.win32gui, "SendMessage") as send, \
                patch.object(window_send, "_send_with_paste") as paste:
            result = window_send.send_putty_command("ls", process_id=42, append_newline=False)
        self.assertTrue(result["success"])
        self.assertEqual(result["delivery"], "wm_char")
        self.assertEqual(result["command_sent"], "ls")
        self.assertEqual(send.call_args_list, [
            call(123, window_send.WM_CHAR, ord("l"), 0),
            call(123, window_send.WM_CHAR, ord("s"), 0),
        ])
        paste.assert_not_called()
        self.resolve.assert_called_once_with(host=None, title_substring=None, process_id=42)

    def test_default_appends_one_enter(self):
        with patch.object(window_send.win32gui, "SendMessage") as send:
            result = window_send.send_putty_command("pwd")
        self.assertEqual([c.args[2] for c in send.call_args_list], [112, 119, 100, 13])
        self.assertEqual(result["command_sent"], "pwd\n")

    def test_empty_input_can_send_only_enter(self):
        with patch.object(window_send.win32gui, "SendMessage") as send:
            window_send.send_putty_command("")
        send.assert_called_once_with(123, window_send.WM_CHAR, 13, 0)

    def test_unicode_uses_utf16_surrogate_pairs(self):
        with patch.object(window_send.win32gui, "SendMessage") as send:
            window_send.send_putty_command("中😀", append_newline=False)
        self.assertEqual([c.args[2] for c in send.call_args_list], [0x4E2D, 0xD83D, 0xDE00])

    def test_windows_newlines_do_not_insert_extra_enters(self):
        with patch.object(window_send.win32gui, "SendMessage") as send:
            window_send.send_putty_command("cat <<EOF\r\na\r\nEOF", append_newline=False)
        sent_text = "".join(chr(c.args[2]) for c in send.call_args_list)
        self.assertEqual(sent_text, "cat <<EOF\ra\rEOF")

    def test_explicit_paste_is_preserved(self):
        with patch.object(window_send, "_send_with_paste", return_value="paste") as paste, \
                patch.object(window_send, "_send_with_wm_char") as typed:
            result = window_send.send_putty_command("pwd", delivery="paste")
        self.assertEqual(result["delivery"], "paste")
        paste.assert_called_once_with(123, "pwd", True)
        typed.assert_not_called()

    def test_control_characters_override_paste(self):
        with patch.object(window_send, "_send_with_paste") as paste, \
                patch.object(window_send, "_send_with_wm_char") as typed:
            result = window_send.send_putty_command("\x03", delivery="paste", append_newline=False)
        self.assertEqual(result["delivery"], "wm_char")
        typed.assert_called_once_with(123, "\x03", False)
        paste.assert_not_called()

    def test_invalid_delivery_does_not_select_or_send(self):
        result = window_send.send_putty_command("ls", delivery="invalid")
        self.assertFalse(result["success"])
        self.resolve.assert_not_called()

    def test_send_failure_is_not_retried_via_paste(self):
        with patch.object(window_send, "_send_with_wm_char", side_effect=RuntimeError("模拟失败")), \
                patch.object(window_send, "_send_with_paste") as paste:
            result = window_send.send_putty_command("ls")
        self.assertFalse(result["success"])
        paste.assert_not_called()

    def test_paste_failure_is_not_retried_via_wm_char(self):
        with patch.object(window_send, "_send_with_paste", side_effect=RuntimeError("模拟失败")), \
                patch.object(window_send, "_send_with_wm_char") as typed:
            result = window_send.send_putty_command("ls", delivery="paste")
        self.assertFalse(result["success"])
        typed.assert_not_called()

    def test_upload_keeps_paste_for_both_encodings_and_verification(self):
        for encoding in ("shell", "hex"):
            with self.subTest(encoding=encoding), \
                    patch.object(window_send, "send_putty_command", return_value={"success": True}) as send, \
                    patch.object(window_upload.window_reader, "read_putty_window", return_value={
                        "success": True, "content": "3\nUP3\n",
                    }) as read:
                result = window_upload.upload_putty_text(
                    "abc", "/tmp/test", process_id=42, encoding=encoding, chunk_size=2,
                )
                self.assertTrue(result["success"])
                self.assertEqual(result["remote_bytes"], 3)
                self.assertEqual(send.call_count, 4)
                for invocation in send.call_args_list:
                    self.assertEqual(invocation.kwargs["delivery"], "paste")
                read.assert_called_once_with(host=None, title_substring=None, process_id=42)

    def test_mcp_schema_and_parameter_forwarding(self):
        import putty_mcp

        tools = asyncio.run(putty_mcp.mcp.list_tools())
        tool = next(t for t in tools if t.name == "putty_send_command")
        delivery = tool.inputSchema["properties"]["delivery"]
        self.assertEqual(delivery["default"], "wm_char")
        self.assertEqual(delivery["enum"], ["wm_char", "paste"])
        with patch.object(window_send, "send_putty_command", return_value={"success": True}) as send:
            putty_mcp.putty_send_command("ls", append_newline=False)
        self.assertEqual(send.call_args.kwargs["delivery"], "wm_char")
        self.assertFalse(send.call_args.kwargs["append_newline"])


if __name__ == "__main__":
    unittest.main()
