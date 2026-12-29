"""仅提供 PuTTY 窗口交互工具的 MCP 服务。"""

from __future__ import annotations

from typing import Literal

from mcp.server.fastmcp import FastMCP

from putty_lib import window_reader
from putty_lib import window_send
from putty_lib import window_upload

mcp = FastMCP("putty-mcp", json_response=True)


@mcp.tool()
def putty_list_windows() -> dict:
    """列出所有可见 PuTTY 窗口的标题和 PID。仅支持 Windows，依赖 pywin32。"""
    windows = window_reader.list_putty_windows()
    return {
        "success": True,
        "windows": [{"title": w["title"], "pid": w["pid"]} for w in windows],
        "count": len(windows),
    }


@mcp.tool()
def putty_read_window(
    host: str | None = None,
    title_substring: str | None = None,
    process_id: int | None = None,
    cursor: str | None = None,
    tail_lines: int | None = None,
    max_chars: int | None = None,
) -> dict:
    """读取指定 PuTTY 窗口文本，默认返回屏幕及全部滚动历史。
    传入上次返回的 cursor 可读取新增内容；tail_lines、max_chars 可限制返回量。
    history_reset=true 表示游标失效或历史无法衔接，此次返回当前快照而非纯新增内容。
    仅支持 Windows，依赖 pywin32；读取后尝试恢复原剪贴板文本。"""
    return window_reader.read_putty_window(
        host=host,
        title_substring=title_substring,
        process_id=process_id,
        cursor=cursor,
        tail_lines=tail_lines,
        max_chars=max_chars,
    )


@mcp.tool()
def putty_send_command(
    command: str,
    host: str | None = None,
    title_substring: str | None = None,
    process_id: int | None = None,
    append_newline: bool = True,
    delivery: Literal["wm_char", "paste"] = "wm_char",
) -> dict:
    """向指定 PuTTY 窗口输入文本，可选择是否追加回车。
    默认使用 wm_char；delivery='paste' 使用剪贴板粘贴。
    粘贴无效时不要反复重试，核对当前输入后改用 wm_char。
    成功响应不代表远程执行成功，请读取窗口确认。
    """
    return window_send.send_putty_command(
        command=command,
        host=host,
        title_substring=title_substring,
        process_id=process_id,
        append_newline=append_newline,
        delivery=delivery,
    )


@mcp.tool()
def putty_clear_window(
    host: str | None = None,
    title_substring: str | None = None,
    process_id: int | None = None,
) -> dict:
    """清空所选 PuTTY 窗口的滚动历史。
    可在读取窗口内容前调用，以减少旧历史对上下文的干扰。"""
    return window_send.clear_putty_window(
        host=host,
        title_substring=title_substring,
        process_id=process_id,
    )


@mcp.tool()
def putty_upload_text(
    content: str,
    remote_path: str,
    host: str | None = None,
    title_substring: str | None = None,
    process_id: int | None = None,
    encoding: Literal["shell", "hex"] = "shell",
    chunk_size: int | None = None,
    verify: bool = True,
) -> dict:
    """通过多条短 printf 命令，将文本或数据分块写入远程文件。

    适用于超过约 400 个字符的内容，以避开远程终端的行长度限制。
    encoding='shell' 适合快速传输 UTF-8 文本；encoding='hex' 可安全传输二进制数据，
    无需远程主机提供 base64 命令。
    存在多个窗口时，通过 host、title_substring 或 process_id 选择目标窗口。
    仅支持 Windows，依赖 pywin32。"""
    return window_upload.upload_putty_text(
        content=content,
        remote_path=remote_path,
        host=host,
        title_substring=title_substring,
        process_id=process_id,
        encoding=encoding,
        chunk_size=chunk_size,
        verify=verify,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
