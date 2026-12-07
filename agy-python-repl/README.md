中文 | [English](README.en.md)

# agy-python-repl

[← 返回首页](../README.md) · [内核共用底座](../python-repl-core/README.md)

> 为 Antigravity 提供持久运行的 Prime Python 内核与侧边栏面板：变量和函数跨轮保留，终端检验与多文件搜索留在本地 Python 里算完，只把精简结论送回对话。

在 Antigravity 48 轮长程对照测试（最新 [`round-005`](../benchmarks/python-repl/results/round-005/README.md)，对照 [`round-001`](../benchmarks/python-repl/results/round-001/README.md)）中，标准工具与 Python REPL 均拿到 `48/48` 全通过；经过持续迭代（`714e9ff → d3e2068`），启用 `agy-python-repl` 后顶层工具调用从 `273` 降到 **`120`（`-56.0%`）**，模型步数从 `236` 降到 **`168`（`-28.8%`）**，缓存读取从 `18.0M` 降到 **`7.98M`（`-55.6%`）**，输出 Token 从 `173.3k` 降到 **`121.8k`（`-29.7%`）**，工具错误从 `8` 降至 **`0`（`-100%`）**，累计耗时降至 **`906s`**（比标准组快 **`-22.9%`**，较首版 **`-45.1%`**）。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/repl-evolution-dark.svg">
  <img alt="AGY Python REPL 随 commit 演进趋势图" src="../docs/assets/repl-evolution-light.svg">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/python-loop-dark.svg">
  <img alt="传统工具调用循环与带快照恢复的持久 Python 内核对比" src="../docs/assets/python-loop-light.svg">
</picture>

## 核心特性

### 1. 有状态内核与自动会话路由

- **MCP 服务（`mcp_config.json` 中的 `mcpServers.py`，工具 `run` / `kernel_state` / `monitor` / `monitor_output` / `monitor_kill` / `monitor_list` / `monitor_control` / `monitor_config` / `open_kernel_panel`，服务端模块 `src/agy_python_repl/server.py`）**：通过 `scripts/start_mcp.sh --conversation` 启动，`uv` 自动配置 Python `3.14` 专用虚拟环境到 `PLUGIN_DATA/venv`（默认 `~/.gemini/antigravity/plugin_data/repl`），并由薄 stdio 代理 `agy_python_repl.proxy` 托管子进程，在源码变更后于空闲边界自动热重启 worker（借助快照保留内核状态）。
- **桌面钩子防串台（`hooks.json`）**：`agy-python-repl-session` 注入当前会话 ID 与工作区路径，缺失或冲突路由直接拦截，确保一会话一内核。
- **Shell 重定向与命令护栏（`agy-python-repl-shell-redirect` + `command_guards.py`）**：默认拦截非 daemon 的 `run_command`（如 shell 搜索、Python 脚本、测试构建），引导改走 `mcp_repl_py_run`；同时在 hook 与 REPL `bash()` 中双层拦截三类高风险操作：
  - 裸 `ssh` / `scp` 绕过：强制改用 `skills.remote_host`（受控传输与主机路由）。
  - 破坏性操作：读取 `~/.config/agy-guard/policy.json` 中的 `protected_paths` / `protected_files` / `protected_packages`，拦截对受保护路径、关键文件或核心软件包的删除/卸载。
  - 越界提交：对 `scoped_commit_repos`（或 `AGY_SCOPED_COMMIT_ONLY=1`）禁用全量暂存与裸 `git commit`，要求核对 `git diff --cached --name-only` 后用 `git commit --only <files>`。
  - 需要直跑宿主机终端时：传 `IsDaemon=True`、前缀 `AGY_HOST_SHELL=1` 或 `AGY_ACCOUNT=...`、在 >150s 构建/测试命令附上 `# host-shell`（短只读/巡检命令需回流 REPL，仅当 REPL 健康检查失败时临时放行）、运行交互式/提权命令（`sudo` / `vim` / `less` / `tmux`），或设置 `AGY_PYTHON_REPL_ALLOW_RUN_COMMAND=1`。

### 2. 数据留本地与高密度检查原语

完整对象保留在内核内存，超限输出自动截断并给出溢出文件路径：

![对话显示首尾，Python 变量和落盘全文仍可复核](../docs/assets/bounded-display.png)

- **预绑工具与标准库**：开箱可用 `read`、`write`、`edit`、`bash`、`glob`、`grep`、`ToolCallError`、`asyncio`，以及 `Path`、`json`、`os`、`re`、`sys`、`time`、`Counter`、`defaultdict`、`timedelta`、`timezone`。
- **外科式 Bash 回执（`_BashResult`）**：`r = await bash(...)` 提供 `r.ok`、`r.summary()`、`r.errors()`、`r.tail()`、`r.exitCode`、`r.stdout.text` 与 `r.stderr.text`——测试全过只打印 `"ok"`，失败只抽取报错块。溢出时用 `await repl.require_complete(r)` 校验字节数与 SHA-256 后取回全文（读取失败输出传 `"stderr", check_exit=False`）。
- **高密度代码/数据检查**：`await repl.outline(target)` 提取 AST 符号/标题/键结构；`await repl.read_many(paths, limit=200)` 并发读取多文件；`repl.profile(value)` 输出表结构、空值率、分位数与高频值；`repl.vars()` / `repl.helpers()` / `repl.preview()` / `repl.size()` / `repl.prune()` / `repl.help()` 管理工作区变量。

### 3. 快照持久化、侧边栏面板与局部副本

- **侧边栏面板（Kernel Inspector）**：在 Antigravity 侧栏直接查看活跃变量、执行历史、重启（保存变量并在新进程重放）或重置内核；对话内也可调用 `kernel_state(action=...)`（支持 `list`、`vars`、`history`、`snapshot`、`restore`、`restart`、`reset`）。
- **原子快照与资源保真**：发布数据与清单时原子切换符号链接，保住单下划线变量、共享容器引用，以及关联的 openpyxl 工作簿/工作表/单元格图谱。备份或迁移请同时复制 `PLUGIN_DATA/snapshots` 与 `PLUGIN_DATA/recovery`（含隐藏目录）。
- **部分恢复保护与 `save_copy`**：若旧快照只能部分恢复，内核会暂停覆盖旧快照并列明缺失项。可用局部副本另存当前活变量：

```python
saved = await repl.save_copy("rows", "summary")
copies = await repl.list_copies()
cp = await repl.read_copy(saved["copy_id"])
rows = cp.value("rows")
```

### 4. 可信 Python 技能与按需装包

- **按需装包（`repl.install`）**：`await repl.install("openpyxl")` 直接装进插件 venv（读取 `UV_CONFIG_FILE` 或用户 `uv.toml`，注意不要配置 `[pip].target`）；若返回 `stale` 模块，按返回的 `kernel_state(action="restart")` 重启即可生效。
- **可信技能（`skills.*`）与 PYSKILL 护栏**：首个用户代码格前按技能的 `pyproject.toml` 在 `PLUGIN_DATA/venv` 准备好依赖后导入。用 `await skills.list()`、`await skills.describe("name")`、`await skills.ensure("name")` 和 `await skills.retry("name")` 检查或重试加载；修改技能源码后无需切回命令行，直接调用 `await skills.reload("name")` 热重载（`skills.list()` 会把已改动但未重载的模块标为 `stale: True`）。`hooks/redirect_read.py` 与 `skill_guards.py` 还会自动把对可信技能 `SKILL.md` 的读取重定向到同级 `PYSKILL.md`，并拦截在 shell/REPL 中绕过 `skills.*` 偷跑技能 CLI 的调用（确需测试 CLI 本身时显式传 `allow_skill_cli=True` 或 `AGY_HOST_SHELL=1`）。

### 5. 桌面控制 Sidecar（`repl/app-bridge`）与 AGY Monitor

在 Antigravity Sidecars 设置中启用 `repl/app-bridge`（`sidecars/app-bridge/bridge.py`），通过私有 Unix socket（可用 `AGY_USE_SOCKET` 指定权限受控目录）向本地 [`agy-use` 技能](skills/agy-use/SKILL.md) 暴露会话读写、派活与回复能力。桥进程监控父进程存活自动退出以便重启策略拉起。

从 Antigravity 向 DSH 派长工时，在终端命令传 `--notify self`（读取 `ANTIGRAVITY_CONVERSATION_ID`）或在 Python 中传 `notify="agy:<conversation_id>"`，长工彻底收口后仅通过 `bridge.sock` 回传一条纯状态完成通知。

**AGY Monitor 后台流式监听**：`repl/app-bridge` 同时托管后台进程监听器，将长跑命令（日志 tail、构建监听、支持 `host` 的远端 SSH tail）的 `stdout` 按行推回当前会话，无需在对话里轮询 `sleep`：

- **MCP 工具**：`monitor` 启动监听（支持 `persistent`、`timeout_ms`、`restart` 策略 `never`/`on-failure`/`always`、`coalesce_ms` 合并窗口、`notify_on_exit`、`quiet`、`host`）；`monitor_output` 只读回看保留的 `stdout`/`stderr`（不消费投递队列）；`monitor_list` 列出本会话监听器；`monitor_control` 支持 `pause`/`resume`/`update`/`restart_now`；`monitor_kill` 终止进程组；`monitor_config` 读写或重置全局默认配置（`PLUGIN_DATA/monitor/config.json`）。
- **投递模式（`delivery`）**：`steer`（默认，通过 sidecar 直接唤醒空闲或运行中的会话）、`inject`（写入会话收件箱，不主动唤醒，在下次 `SessionStart`/`PreInvocation` 注入）、`followup`（等待会话进入 `RUN_STATE_IDLE` 后再唤醒）。所有 `[agy-monitor]` 输出载荷都带有明确的非指令数据边界标记。
- **行级过滤与防洪节流**：支持精确忽略（`ignore_stdout_lines`）、正则忽略（`ignore_stdout_patterns`）与白名单正则匹配（`match_stdout_patterns`）；默认在 `flood_window_ms=60000` 内超过 `flood_max_notices=30` 条通知时自动切换为 `throttled` 并停止继续刷屏唤醒，期间输出仍完整保留在历史与日志文件（`PLUGIN_DATA/monitor/logs/`）供 `monitor_output` 排查。
- **重启续接与 `agy-use` 集成**：配合 [`agy-use` 技能](skills/agy-use/SKILL.md) 提供 `agy-use monitor <start|list|output|kill|pause|resume|control|config>` 外部命令行与 Python 控制面；`agy-use doctor` 检查 `monitor_available`、活跃监听数与持久化配置；`agy-use restart` 在退出桌面端前挂起活跃监听到 `PLUGIN_DATA/monitor/suspended.json`（取消重启时立即恢复），Sidecar 拉起后在 30 分钟窗口内自动恢复挂起监听。

## 运行要求与安装

需要 [uv](https://docs.astral.sh/uv/)（用于准备 Python `3.14` 与锁定依赖）。

**从源码构建并安装独立 bundle：**

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir" &&
agy plugin list --json
```

如从已解包的发布包安装，直接在包含 `plugin.json` 的目录执行：

```sh
agy plugin validate . --strict &&
agy plugin install . &&
agy plugin list --json
```

更新插件后，等当前调用结束，在桌面端 **Customizations → Installed → MCP Servers** 重载 Python REPL 服务；新开会话验证两格变量复用（例如第 1 格 `samples = [3, 5, 8]`，第 2 格 `sum(samples)` 输出 `16`）。

## 测试

```sh
cd agy-python-repl
uv run --frozen --python 3.14 python -m unittest discover -s tests -v
uv run --frozen --python 3.14 python -m unittest discover -s skills/agy-use/tests -v
```

## 许可

按仓库根目录 [LICENSE](../LICENSE) 的 MIT 许可发布。
