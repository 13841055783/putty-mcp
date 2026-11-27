"""通过“全部复制到剪贴板”读取已打开 PuTTY 窗口中的文本。

使用 Windows API 查找 PuTTY 窗口，发送携带 IDM_COPYALL（0x0170）的
WM_SYSCOMMAND 消息，再读取剪贴板。依赖 Windows 环境中的 pywin32。
"""

from __future__ import annotations

import sys
import time
from typing import Any

from putty_lib.clipboard_access import clipboard_lock
from putty_lib.window_history import window_history

if sys.platform != "win32":
    def list_putty_windows() -> list[dict[str, Any]]:
        return []

    def resolve_putty_window(
        host: str | None = None,
        title_substring: str | None = None,
        process_id: int | None = None,
    ) -> dict[str, Any]:
        return {"success": False, "error": "Windows only.", "windows": []}

    def read_putty_window(
        host: str | None = None,
        title_substring: str | None = None,
        process_id: int | None = None,
        cursor: str | None = None,
        tail_lines: int | None = None,
        max_chars: int | None = None,
    ) -> dict[str, Any]:
        return {
            "success": False,
            "error": "Reading PuTTY window is supported only on Windows.",
            "content": None,
        }
else:
    try:
        import win32clipboard
        import win32con
        import win32gui
        import win32process
    except ImportError:
        def list_putty_windows() -> list[dict[str, Any]]:
            return []

        def resolve_putty_window(
            host: str | None = None,
            title_substring: str | None = None,
            process_id: int | None = None,
        ) -> dict[str, Any]:
            return {"success": False, "error": "pywin32 required.", "windows": []}

        def read_putty_window(
            host: str | None = None,
            title_substring: str | None = None,
            process_id: int | None = None,
            cursor: str | None = None,
            tail_lines: int | None = None,
            max_chars: int | None = None,
        ) -> dict[str, Any]:
            return {
                "success": False,
                "error": "pywin32 is required. Install with: pip install pywin32",
                "content": None,
            }
    else:
        # PuTTY 系统菜单中的“全部复制到剪贴板”对应 IDM_COPYALL（0x0170）。
        IDM_COPYALL = 0x0170
        WM_SYSCOMMAND = 0x0112

        def _is_putty_window(hwnd: int) -> bool:
            if not win32gui.IsWindowVisible(hwnd):
                return False
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            try:
                import ctypes
                from ctypes import wintypes
                kernel32 = ctypes.windll.kernel32
                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not h:
                    return False
                try:
                    size = wintypes.DWORD(260)
                    buf = (wintypes.WCHAR * 260)()
                    if not kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        return False
                    name = buf.value.replace("\\", "/").split("/")[-1].lower()
                    return name == "putty.exe"
                finally:
                    kernel32.CloseHandle(h)
            except Exception:
                return False

        def list_putty_windows() -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []

            def enum_cb(hwnd: int, _: None) -> None:
                if _is_putty_window(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    _, pid = win32process.GetWindowThreadProcessId(hwnd)
                    result.append({"hwnd": hwnd, "title": title, "pid": pid})

            win32gui.EnumWindows(enum_cb, None)
            return result

        def resolve_putty_window(
            host: str | None = None,
            title_substring: str | None = None,
            process_id: int | None = None,
        ) -> dict[str, Any]:
            """按全部显式条件选择唯一窗口，不回退到不匹配的会话。"""
            candidates = list_putty_windows()
            available = [{"title": w["title"], "pid": w["pid"]} for w in candidates]
            matches = candidates
            if process_id is not None:
                matches = [w for w in matches if w["pid"] == process_id]
            for needle in (host, title_substring):
                if needle is not None:
                    matches = [w for w in matches if needle.lower() in w["title"].lower()]
            if len(matches) != 1:
                error = "No matching PuTTY window." if not matches else "Multiple matching PuTTY windows; specify process_id."
                return {"success": False, "error": error, "windows": available}
            window = matches[0]
            return {"success": True, "hwnd": window["hwnd"], "pid": window["pid"], "title": window["title"]}

        _COPY_TIMEOUT_S = 1.0
        _COPY_POLL_S = 0.02

        def _close_clipboard() -> None:
            try:
                win32clipboard.CloseClipboard()
            except Exception as exc:
                # 部分调用中剪贴板已被关闭；仅忽略“线程没有打开的剪贴板”。
                if not exc.args or exc.args[0] != 1418:
                    raise

        def _clipboard_text() -> str | None:
            deadline = time.monotonic() + _COPY_TIMEOUT_S
            while True:
                opened = False
                try:
                    win32clipboard.OpenClipboard()
                    opened = True
                    try:
                        return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                    except (TypeError, OSError) as exc:
                        if exc.args and exc.args[0] in (5, 1418):
                            raise
                        return None
                except Exception as exc:
                    if not exc.args or exc.args[0] not in (5, 1418) or time.monotonic() >= deadline:
                        raise
                finally:
                    if opened:
                        _close_clipboard()
                time.sleep(_COPY_POLL_S)

        def _copy_window_text(hwnd: int) -> str:
            """确认目标窗口更新了剪贴板后才接受文本，拒绝旧内容和外部覆盖。"""
            old = _clipboard_text()
            sequence = win32clipboard.GetClipboardSequenceNumber()
            copied_sequence = None
            try:
                win32gui.SendMessageTimeout(
                    hwnd, WM_SYSCOMMAND, IDM_COPYALL, 0,
                    win32con.SMTO_ABORTIFHUNG, int(_COPY_TIMEOUT_S * 1000),
                )
                deadline = time.monotonic() + _COPY_TIMEOUT_S
                while time.monotonic() < deadline:
                    if win32clipboard.GetClipboardSequenceNumber() != sequence:
                        try:
                            win32clipboard.OpenClipboard()
                        except Exception:
                            time.sleep(_COPY_POLL_S)
                            continue
                        try:
                            if win32clipboard.GetClipboardOwner() != hwnd:
                                raise RuntimeError("Clipboard was changed by another window during Copy All.")
                            content = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                            copied_sequence = win32clipboard.GetClipboardSequenceNumber()
                            return content
                        except Exception as exc:
                            # Copy All 返回后，首次读取仍可能遇到剪贴板尚未就绪；
                            # 重新打开并完整校验，不能将这次失败当成有效快照。
                            if not exc.args or exc.args[0] != 1418:
                                raise
                        finally:
                            _close_clipboard()
                    time.sleep(_COPY_POLL_S)
                raise TimeoutError("PuTTY did not update the clipboard after Copy All.")
            finally:
                # 不覆盖读取期间其他程序新复制的内容；仍只恢复 Unicode 文本。
                if old is not None and copied_sequence is not None:
                    try:
                        win32clipboard.OpenClipboard()
                        try:
                            if win32clipboard.GetClipboardSequenceNumber() == copied_sequence:
                                win32clipboard.EmptyClipboard()
                                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, old)
                        finally:
                            _close_clipboard()
                    except Exception:
                        pass

        def read_putty_window(
            host: str | None = None,
            title_substring: str | None = None,
            process_id: int | None = None,
            cursor: str | None = None,
            tail_lines: int | None = None,
            max_chars: int | None = None,
        ) -> dict[str, Any]:
            for name, value in (("tail_lines", tail_lines), ("max_chars", max_chars)):
                if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
                    return {"success": False, "error": f"{name} must be a positive integer.", "content": None}
            resolved = resolve_putty_window(host=host, title_substring=title_substring, process_id=process_id)
            if not resolved["success"]:
                return {**resolved, "content": None}
            with clipboard_lock:
                try:
                    text = _copy_window_text(resolved["hwnd"])
                except Exception as exc:
                    return {"success": False, "error": f"Failed to read PuTTY window: {exc}", "content": None}
                result = window_history.read(
                    text, (resolved["hwnd"], resolved["pid"]),
                    cursor=cursor, tail_lines=tail_lines, max_chars=max_chars,
                )
            return {**result, "window_title": resolved["title"]}
