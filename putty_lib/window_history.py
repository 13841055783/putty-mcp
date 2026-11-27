"""用有界游标记录终端快照摘要，识别追加输出与无法衔接的历史。"""

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from secrets import token_urlsafe
from threading import RLock


@dataclass
class _Snapshot:
    window: tuple[int, int]
    length: int
    digest: bytes
    invalidated: bool = False


class WindowHistory:
    def __init__(self, capacity: int = 64):
        self._capacity = capacity
        self._snapshots: OrderedDict[str, _Snapshot] = OrderedDict()
        self._lock = RLock()

    def invalidate(self, hwnd: int) -> None:
        """清空历史请求发出后，使该窗口的已有游标失效。"""
        with self._lock:
            for snapshot in self._snapshots.values():
                if snapshot.window[0] == hwnd:
                    snapshot.invalidated = True

    def read(
        self,
        text: str,
        window: tuple[int, int],
        cursor: str | None = None,
        tail_lines: int | None = None,
        max_chars: int | None = None,
    ) -> dict:
        # Copy All 会在最后一行补行结束符，去掉一个，避免提示符后输入被误判为历史重写。
        normalized = text.removesuffix("\r\n") if text.endswith("\r\n") else text.removesuffix("\n")
        with self._lock:
            previous = self._snapshots.get(cursor) if cursor is not None else None
            if previous is not None and previous.window != window:
                return {"success": False, "error": "Cursor belongs to a different PuTTY window.", "content": None}

            content = text
            reset_reason = None
            incremental = False
            if cursor is not None:
                if previous is None:
                    reset_reason = "cursor_expired"
                elif previous.invalidated:
                    reset_reason = "history_clear_requested"
                elif len(normalized) < previous.length:
                    reset_reason = "history_changed"
                elif sha256(normalized[: previous.length].encode("utf-8", errors="surrogatepass")).digest() != previous.digest:
                    reset_reason = "history_changed"
                else:
                    content = normalized[previous.length :]
                    incremental = True

            available_chars = len(content)
            if tail_lines is not None:
                content = "".join(content.splitlines(keepends=True)[-tail_lines:])
            if max_chars is not None:
                content = content[-max_chars:]

            next_cursor = token_urlsafe(18)
            self._snapshots[next_cursor] = _Snapshot(
                window=window,
                length=len(normalized),
                digest=sha256(normalized.encode("utf-8", errors="surrogatepass")).digest(),
            )
            while len(self._snapshots) > self._capacity:
                self._snapshots.popitem(last=False)

            return {
                "success": True,
                "content": content,
                "cursor": next_cursor,
                "incremental": incremental,
                "history_reset": reset_reason is not None,
                "reset_reason": reset_reason,
                "truncated": len(content) < available_chars,
                "omitted_chars": available_chars - len(content),
                "returned_chars": len(content),
                "total_chars": len(text),
            }


window_history = WindowHistory()
