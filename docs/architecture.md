中文 | [English](architecture.en.md)

# 架构与源码地图

[← 文档导航](README.md) · [部件目录](components.md)

DeepSeek Harness 与 Antigravity 各自负责会话循环、模型连接、工具策略和宿主生命周期。`oh-my-harness` 在两个宿主之上叠入共享的持久 Python 执行内核，并在 DSH 侧补全多会话编排、有界上下文治理与运行稳定性扩展，外加一套可独立运行的设备操作技能。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.svg">
  <img src="assets/architecture-light.svg" alt="oh-my-harness 分层架构：DSH 与 Antigravity 宿主、python-repl-core、多会话编排、上下文治理与设备技能">
</picture>

## 分层职责

| 层次 | 宿主 / 上游提供 | 本仓库负责 |
| --- | --- | --- |
| **会话与模型宿主** | DSH / Antigravity 的对话循环、模型连接、目标管理与审批策略 | 通过插件或 MCP 接入扩展能力，保持原有调用归属与工具策略 |
| **持久 Python 内核** | [Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent) 的 `rlm/repl.py` 与状态快照核心 | `python-repl-core` 共享客户端、有界展示、技能依赖准备，以及 `dsh-python-repl` / `agy-python-repl` 宿主适配 |
| **多会话与事件唤醒** | DSH 会话管理、子代理与后台任务服务；Antigravity Sidecar 桥接 | `dsh-use` 派单回执与落定等待、`dsh-monitor` 事件流唤醒、`dsh-session-link` 轻量引用 |
| **上下文与运行维护** | 宿主消息列表、内置压缩入口与本地配置 | 有界压缩、输出流防呆、图片/历史预算、前缀缓存排序、启动诊断与界面增强 |
| **设备与媒体操作** | Cra / Chrome 官方 MCP、macOS 辅助功能、OpenSSH、FFmpeg | 跨浏览器统一页操作 API、窗口句柄绑定、SSH 选机传输校验与本地拼图抽帧 |

## 跟踪一次典型执行

1. **取回并保留在内核**：Agent 写一段 Python 调用宿主工具（`read` / `glob` / `grep` / `bash`）或可信技能，将全量数据存入内核变量。
2. **只把结论与证据放回对话**：展示预算（`output_budget`）截断超长输出，同时将完整文本落盘并保留路径；下一轮追问直接操作内存中的同一变量。
3. **跨会话分工与等待**：主控会话通过 `dsh-use` 派发任务并记录回执后立即停下，由后台监听在目标会话落定时唤醒主控验收，而不是让模型空转轮询。
4. **重启后按清单恢复**：Python 内核自动发布命名空间快照；宿主或内核重启后恢复可序列化变量，明确列出因文件句柄或连接无法恢复的对象。

## 仓库目录结构

```text
oh-my-harness/
├── python-repl-core/    # 跨宿主共享的 Prime 客户端、有界预览、快照恢复与技能运行时
├── dsh-python-repl/     # DeepSeek Harness 持久 Python 插件及 vendor/prime 源码
├── agy-python-repl/     # Antigravity MCP 工作台、Kernel Inspector、hooks 与 agy-use
├── dsh-*/               # 其余 15 个独立 DSH 插件（各自独立的 package.json、源码与测试）
├── skills/              # 独立 CLI 与 Python 技能（browser-use / computer-use / remote-host / shot-sheet）
│   └── _shared/         # 共享 SSH 传输、选机与 CLI 适配器
├── tooling/             # 插件构建清单（SHA-256）、脚手架、启动诊断与公开仓库校验
├── docs/                # 使用指南、7 篇设计文章（design/）与图文素材（assets/）
└── benchmarks/          # 离线确定性测量（results.json）与 48 轮双端长程评测档案（python-repl/）
```

每个 `dsh-*` 目录都是独立包而非整体单体应用，便于按需 `link:` 进自己的 DSH profile。`tooling/` 通过相对路径发现插件并计算源码哈希清单，因此保留根目录布局即可同时兼容本地开发与外部软链接。

## 源码阅读入口

| 关注模块 | 建议先看 |
| --- | --- |
| 共享内核客户端、输出预算与快照存储 | [kernel_client.py](../python-repl-core/src/python_repl_core/kernel_client.py) · [output_budget.py](../python-repl-core/src/python_repl_core/output_budget.py) · [snapshot_store.py](../python-repl-core/src/python_repl_core/snapshot_store.py) |
| DSH 内核生命周期、每格授权与后台工具 | [session.ts](../archive/dsh-python-repl/src/session.ts) · [lease.ts](../archive/dsh-python-repl/src/lease.ts) · [background-tools.ts](../archive/dsh-python-repl/src/background-tools.ts) |
| Antigravity MCP 服务与会话路由 | [server.py](../agy-python-repl/src/agy_python_repl/server.py) · [session_routing.py](../agy-python-repl/src/agy_python_repl/session_routing.py) |
| 多会话派单、落定监听与跨端通知 | [service.ts](../archive/dsh-use/src/service.ts) · [done-watch.ts](../archive/dsh-use/src/done-watch.ts) · [agy-notify.ts](../archive/dsh-use/src/agy-notify.ts) |
| 有界压缩保留与用户原话附录 | [summary.ts](../archive/dsh-compaction-bound/src/summary.ts) · [retain.ts](../archive/dsh-compaction-bound/src/retain.ts) |
| 浏览器统一页操作与原生 macOS 执行器 | [browser_use/__init__.py](../skills/browser-use/src/browser_use/__init__.py) · [computer-use.swift](../skills/computer-use/bin/computer-use.swift) |
| 共享 SSH 选机与传输 | [target.py](../skills/_shared/agentkit/remote/target.py) · [ssh.py](../skills/_shared/agentkit/remote/ssh.py) |
| 上游 Prime 内核来源与哈希校验 | [PROVENANCE.md](../python-repl-core/vendor/PROVENANCE.md) |

继续阅读：[按场景导航](README.md#按场景阅读) · [与 dotfiles 配合](dotfiles.md) · [维护指南](maintenance.md)。
