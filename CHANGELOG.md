中文 | [English](CHANGELOG.en.md)

# 更新记录

## 未发布

- 重构文档体系与视觉资产：首页改为展示核心问题、双宿主架构、48 轮实测数据及三路快速上手；将冗余的 `docs/` 组件说明收敛回各自部件 `README`，并统一配备适配亮/暗主题的 SVG 架构与评测图表。
- 新增 `python-repl-core` 共享内核层，将 Prime 内核客户端、有界展示预算、快照恢复与技能运行时统一供应给 `dsh-python-repl` 和 `agy-python-repl`。
- 从 Antigravity 桌面对话交给 DSH 的任务支持通过 `--notify agy:<会话>` 回传待答、完成或中止状态通知；工作台内置的 `agy-use` 支持 `--wait-receipt` 返回含步号回执。
- `browser-use` 统一 Cra（原生 MCP）与 Chrome（DevTools MCP）网页操作和调试接口；旧版实现与录像留存在 [archive/browser-use-before-mcp](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/browser-use.md)。
- `shot-sheet` 支持截图拼图、前后对比、编号红框标注与 GIF/视频抽帧（可通过 `--label-position below` 将标题放到图下）。
- 新增零依赖公开内容校验 `pnpm run check:public`（检查文档链接、锚点、MIT 许可与敏感模式），并在 CI 中自动发现 DSH 插件与区分 macOS/Linux 边界。
- 修正 Bash 后台输出完整性判断与 `dsh-use` 发布包清单检查，排除 Python 缓存并明确保留共享日志路径。

## 0.1.0

### 新增

- `dsh-python-repl`：为 DeepSeek Harness 提供基于 Prime Agent 内核的持久 Python 运行环境，支持跨轮变量、命名空间快照、`tools` 桥接与可信 Python 技能。
- `dsh-use`：通过本机 Unix socket、CLI、Python 与 MCP 控制运行中的 DSH，提供回执派发、落定等待、`dsh-supervise` 监督技能与跨端通知。
- `browser-use`、`computer-use` 与 `remote-host`：通过显式标签 ID、macOS 窗口句柄与 SSH 选机完成定向设备操作。
- `dsh-monitor` 与 `dsh-guard`：提供事件源实时唤醒，以及复读、空白、超长参数与假完成输出流的检测拦截。
- 上下文与运行维护插件：`dsh-compaction-bound`、`dsh-message-tidy`、`dsh-image-cap`、`dsh-history-cap`、`dsh-session-link`、`dsh-grep-scope`、`dsh-prompt-prefix`、`dsh-runtime`、`dsh-doctor`、`dsh-settings`、`dsh-session-tidy`、`dsh-session-ui`。
- 7 篇设计文章、可复现离线基准脚本（`benchmarks/results.json`）及社区协作文档。
