"""串行化当前 MCP 进程内的剪贴板读取和粘贴，避免相互覆盖。"""

from threading import RLock

clipboard_lock = RLock()
