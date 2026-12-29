# PuTTY MCP 服务

一个轻量的 [模型上下文协议（MCP）](https://modelcontextprotocol.io/) 服务，用于在 Windows 上操作已经打开的 PuTTY 窗口。

服务提供 5 个工具：枚举窗口、读取终端内容、发送命令、清空滚动历史，以及分块上传文本。

## 工具列表

| 工具 | 说明 |
|------|------|
| `putty_list_windows` | 列出可见 PuTTY 窗口的标题和进程 PID |
| `putty_read_window` | 读取所选 PuTTY 窗口文本，支持末尾裁剪和游标增量读取 |
| `putty_send_command` | 向所选 PuTTY 窗口发送文本，可选择是否追加回车 |
| `putty_clear_window` | 清空所选 PuTTY 窗口的滚动历史 |
| `putty_upload_text` | 通过多条短 `printf` 命令，将长文本或数据写入远程路径 |

### 选择目标窗口

存在多个 PuTTY 窗口时，调用读取、发送、清空历史或上传工具，应传入以下参数之一：

| 参数 | 说明 |
|------|------|
| `process_id` | `putty_list_windows` 返回的 PID，推荐优先使用 |
| `host` | 按窗口标题进行不区分大小写的子串匹配，并非校验远程主机地址 |
| `title_substring` | 与 `host` 一样，用于匹配窗口标题 |

只有一个 PuTTY 窗口时，可以省略选择参数。显式指定参数时必须匹配，不能回退到其他窗口；多个参数按交集匹配，最终必须唯一。

### 工具参数

**`putty_send_command`**

- `command`：必填，要发送的文本。
- `append_newline`：默认 `true`，是否在文本末尾追加回车。
- `delivery`：默认 `wm_char`，逐字符输入；可显式指定 `paste` 使用剪贴板粘贴。特殊控制字符始终使用 `wm_char`。

例如，仅输入 `ls` 而不执行：

```json
{
  "command": "ls",
  "process_id": 1234,
  "append_newline": false
}
```

**`putty_read_window`**

- 不传以下参数时，仍返回屏幕及全部滚动历史，兼容原有调用。
- `tail_lines`：可选的正整数，只返回末尾若干行。
- `max_chars`：可选的正整数，只返回末尾若干字符；与 `tail_lines` 同时使用时，先按行再按字符裁剪。
- `cursor`：上次成功读取返回的游标，传入后尝试只返回该快照之后追加的内容。没有变化时，`content` 为空字符串。

第一次读取并建立基线：

```json
{
  "process_id": 1234,
  "tail_lines": 20,
  "max_chars": 4000
}
```

后续将响应中的 `cursor` 原样带回：

```json
{
  "process_id": 1234,
  "cursor": "上次返回的游标",
  "max_chars": 4000
}
```

新增响应字段：

| 字段 | 说明 |
|------|------|
| `cursor` | 下一次增量读取可使用的基线游标 |
| `incremental` | 本次是否成功按旧游标返回新增内容 |
| `history_reset` | 旧游标不可继续使用，或历史无法衔接 |
| `reset_reason` | `cursor_expired` 表示游标过期或服务已重启；`history_changed` 表示历史缩短、重写或滚动截断；`history_clear_requested` 表示已通过本服务请求清空历史 |
| `truncated` | 本次待返回内容是否因输出限制被裁剪 |
| `omitted_chars` | 本次裁剪省略的字符数 |
| `returned_chars` | 本次实际返回的字符数 |
| `total_chars` | 当前完整快照的字符数 |

`history_reset=true` 时，`content` 返回当前快照（仍应用输出限制），不能将它当成纯新增内容。不同窗口的游标混用会返回失败。服务最多保存 64 个快照摘要；服务重启或缓存淘汰后，旧游标会失效。

游标始终指向本次完整快照的末尾，与裁剪无关。若 `truncated=true` 且需要补读被省略的内容，可携带原游标、提高输出上限后重读；首次读取则不传游标重读。

底层仍通过 Copy All 取得完整文本，然后比较摘要和裁剪，不能减少 PuTTY 内部的完整复制开销。增量比较忽略 Copy All 最后补的一个行结束符，因此增量响应不保证带结尾换行。两次快照无法重建已经滚出历史的内容，也不能准确区分人工清屏、历史截断和全屏应用重绘。

**`putty_upload_text`**

- `content`：必填，要写入远程文件的文本内容。
- `remote_path`：必填，远程目标文件路径。
- `encoding`：默认 `shell`，以 UTF-8 文本方式写入；也可使用 `hex`，通过十六进制转义写入字节，无需远程主机提供 `base64` 命令。
- `chunk_size`：可选，自定义分块大小。`shell` 模式按字符分块，`hex` 模式按字节分块；生成的每条命令长度不得超过 480 个字符。
- `verify`：默认 `true`，是否通过 `wc -c` 校验远程文件字节数。

**通用窗口选择参数**

`putty_read_window`、`putty_clear_window`、`putty_send_command` 和 `putty_upload_text` 均支持 `process_id`、`host`、`title_substring`，详见[选择目标窗口](#选择目标窗口)。

## 典型使用流程

1. 调用 `putty_list_windows`，获取当前窗口列表。
2. 优先使用 `process_id` 选择目标窗口，也可通过 `title_substring` 选择。
3. 如需减少旧内容干扰，可调用 `putty_clear_window` 清空滚动历史。
4. 调用 `putty_send_command` 发送命令。
5. 通常先等待 1～2 秒；耗时命令需要继续等待并读取。
6. 调用 `putty_read_window`，结合当前命令回显和结果判断执行情况。

AI 助手的窗口选择规则、诊断标记和上下文降噪建议见 [AGENTS.md](AGENTS.md)。

## 环境要求

- Windows 操作系统。
- Python 3.10 及以上版本。使用 `uvx` 时可由 uv 自动管理 Python 和依赖。
- 操作终端时需打开一个或多个 PuTTY 图形窗口，进程名为 `putty.exe`。
- 执行远程命令前，需要在 PuTTY 中完成连接和登录。

## 安装与连接

三种方式提供相同的 MCP 工具，选择一种即可。

| 方式 | 适用场景 | 启动入口 |
|------|----------|----------|
| uvx（推荐） | 自动安装并运行，无需下载源码 | `uvx putty-mcp` |
| pip 安装 | 在指定的 Python 环境中使用 PyPI 版本 | `python -m putty_mcp` |
| 源码运行 | 开发调试、修改工具或使用本地源码版本 | 源码目录中的 `putty_mcp.py` |

以下配置适用于 Cursor 等使用 `mcpServers` 格式的客户端。MCP 客户端会启动服务并通过标准输入输出（`stdio`）通信，无需手动常驻运行。

### 方式一：使用 uvx 直接启动（推荐）

从 1.0.1 起支持此方式。先[安装 uv](https://docs.astral.sh/uv/getting-started/installation/)，在 PowerShell 中执行 `uvx --version` 确认可用，然后在 MCP 客户端中配置：

```json
{
  "mcpServers": {
    "putty": {
      "command": "uvx",
      "args": ["putty-mcp"]
    }
  }
}
```

首次启动时，`uvx` 会从 PyPI 下载并安装服务和依赖，无需另行执行 `pip install`。如需固定版本，可将 `args` 改为 `["putty-mcp@1.0.1"]`。

如果客户端找不到 `uvx`，请重启客户端，或将 `command` 改为 PowerShell 执行 `(Get-Command uvx).Source` 得到的完整路径。JSON 路径中的反斜杠可替换为 `/`。

### 方式二：使用 pip 从 PyPI 安装

在 PowerShell 中安装：

```powershell
python -m pip install putty-mcp
python -c "import sys; print(sys.executable)"
```

在 MCP 客户端中配置模块启动：

```json
{
  "mcpServers": {
    "putty": {
      "command": "C:/path/to/python.exe",
      "args": ["-m", "putty_mcp"]
    }
  }
}
```

将 `command` 替换为上面第二条命令输出的 Python 解释器路径。如果客户端的 `python` 指向同一解释器，也可直接填写 `"command": "python"`。无需配置源码路径。

升级到新的已发布版本：

```powershell
python -m pip install --upgrade putty-mcp
```

升级后重启 MCP 服务。修改本地源码不会自动更新通过 PyPI 安装的版本。

### 方式三：下载源码并直接连接

在 PowerShell 中下载源码并安装依赖：

```powershell
git clone https://github.com/13841055783/putty-mcp.git
Set-Location putty-mcp
python -m pip install -r requirements.txt
```

也可以下载源码压缩包并解压，然后在包含 `requirements.txt` 的项目根目录安装依赖。

在 MCP 客户端中配置源码文件的绝对路径：

```json
{
  "mcpServers": {
    "putty": {
      "command": "C:/path/to/python.exe",
      "args": ["C:/path/to/putty-mcp/putty_mcp.py"]
    }
  }
}
```

将 `command` 替换为已安装上述依赖的 Python 解释器绝对路径，将 `args` 中的脚本路径替换为本机源码目录下 `putty_mcp.py` 的绝对路径。保留源码目录及其中的 `putty_lib`，服务运行时会直接加载这些文件。

修改源码后重启 MCP 服务即可加载新代码；如果依赖有变化，需要重新安装依赖。

### 验证连接

配置完成后，在 MCP 客户端中启用或重启该服务，调用 `putty_list_windows`。返回 `success: true` 表示连接成功。如果没有打开 PuTTY 窗口，返回的 `count` 为 0。

## 实现原理

- **窗口发现**：枚举可见窗口，查询所属进程的可执行文件名，筛选 `putty.exe`，再按 PID 或标题选择目标窗口。
- **读取内容**：通过带超时的窗口消息触发“全部复制到剪贴板”（`IDM_COPYALL`），确认剪贴板序号更新且属于目标窗口后读取。支持输出裁剪和基于摘要的增量判断，并尝试恢复之前保存的剪贴板文本。
- **发送命令**：默认通过 `WM_CHAR` 逐字符输入，不依赖剪贴板；显式指定 `delivery='paste'` 时使用剪贴板粘贴（`IDM_PASTE`）。包含 Ctrl+C 等特殊控制字符的内容始终逐字符发送。消息直接发送到窗口句柄，不主动恢复窗口、置顶或切换焦点。
- **分块上传**：针对可能超过远程终端行长度限制的内容，先清空目标文件，再用多条短 `printf` 命令分块追加。支持 `shell` 和 `hex` 编码，可选用 `wc -c` 校验字节数。
- **清空历史**：通过系统菜单命令 ID 触发 PuTTY 的“清空滚动历史”（`IDM_CLRSB`），不依赖界面语言。

## 返回格式

工具返回包含 `success` 字段的 JSON 对象。例如：

- `putty_list_windows` → `{ "success": true, "windows": [{ "title": "...", "pid": 1234 }], "count": 1 }`
- `putty_read_window` → `{ "success": true, "content": "...", "window_title": "..." }`
- `putty_send_command` → `{ "success": true, "window_title": "...", "command_sent": "...\n", "activated": false, "delivery": "wm_char" }`
- `putty_upload_text` → `{ "success": true, "remote_path": "/tmp/x", "bytes": 2500, "remote_bytes": 2500, "chunks_sent": 21, "encoding": "shell" }`
- `putty_clear_window` → `{ "success": true, "window_title": "...", "message": "PuTTY scrollback was cleared." }`

失败时通常返回 `success: false` 和 `error`；需要选择窗口时，还可能附带 `windows` 列表。

返回字段名、发送方式标识以及运行时提示文本保持接口原样，以上示例中的英文字符串不是文档遗漏。

## 使用注意事项

- `putty_send_command` 的成功响应仅表示本地发送流程未报告异常，不代表远程命令执行成功，也不包含命令标准输出。需要调用 `putty_read_window` 核对命令回显和执行结果。
- `append_newline=false` 仅禁止在末尾追加回车，不会移除 `command` 内已有的换行；仅输入时应确保文本本身不含换行。
- 工具不会在粘贴无回显时自动切换方式重发，以免重复输入或执行。确认当前输入状态后再决定如何处理。
- 对于超过约 400～500 个字符的待写入内容，建议使用 `putty_upload_text` 分块上传，避免单条长命令触及远程终端限制；具体限制取决于远程环境。
- 存在多个会话时，优先使用 `process_id` 选择窗口。
- `activated` 表示发送前目标窗口是否已处于前台，不表示工具主动激活了窗口。发送过程不主动改变窗口大小、层级或焦点。
- 排查前可清空滚动历史，或通过 `echo DIAG_START`、`echo DIAG_END` 标记本次输出，减少旧内容干扰。
- 上传会先截断目标文件；中途失败可能留下不完整内容。字节数校验不等同于内容一致性校验。

## 项目结构

```text
putty_mcp.py          # MCP 服务入口，使用 FastMCP 和 stdio 传输
putty_lib/
  window_reader.py    # 枚举 PuTTY 窗口、选择窗口及读取文本
  window_send.py      # 发送命令、清空滚动历史
  window_upload.py    # 通过 printf 命令分块上传内容
```

## 已知限制

- 仅支持 Windows，依赖 `pywin32`。
- 复用已有 PuTTY 图形窗口，不负责创建 SSH 会话或处理登录认证。
- 仅识别可执行文件名为 `putty.exe` 的窗口；KiTTY、PuTTYtel 等其他程序默认不在支持范围内。
- 读取依赖 PuTTY 响应“全部复制到剪贴板”；窗口未响应、剪贴板持续占用或被其他窗口覆盖时返回失败，不返回未经确认的旧文本。
- 剪贴板操作只保存和恢复 Unicode 文本，不完整保留图片、文件列表等其他格式；并发操作或用户同时使用剪贴板可能产生干扰。
- 在 PuTTY 0.83-cn1 的对照测试中，粘贴短文本可能返回成功却无回显，延长等待和同步触发也未稳定解决。具体内部原因尚未确定，因此普通输入默认使用 `WM_CHAR`；分块上传保留原有粘贴方式，上传时应保留字节数校验。
- 读取结果是屏幕及保留的滚动历史快照，没有命令完成检测或退出码。
- 当前进程内的读取和粘贴共享剪贴板锁；其他程序或独立启动的 MCP 进程仍可能争用系统剪贴板。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。
