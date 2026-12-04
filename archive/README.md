# DSH 归档

> Git 归档标签：[`archive/dsh-plugins-2026-12`](../README.md)（归档前最后完整快照）。

本目录保留已停用归档的 DSH（DeepSeek Harness）插件与共享构建工具源码，仅作只读历史参考，不再参与日常构建、发布或 CI 检查。

## 归档内容

- **DSH 插件（16 个）**：
  - 核心与运行时：`dsh-python-repl`、`dsh-use`、`dsh-monitor`、`dsh-runtime`、`dsh-doctor`、`dsh-settings`
  - 压缩与裁剪：`dsh-compaction-bound`、`dsh-history-cap`、`dsh-image-cap`、`dsh-message-tidy`、`dsh-session-tidy`
  - 护栏、作用域与界面：`dsh-guard`、`dsh-grep-scope`、`dsh-prompt-prefix`、`dsh-session-link`、`dsh-session-ui`
- **DSH 插件共享工具**：[tooling/](tooling/)（Cordis 插件脚手架、构建清单、tsdown 配置、`doctor`、`rebuild`、`cli.mjs` 及测试）

## 仍在活跃维护的组件

- [agy-python-repl](../agy-python-repl/README.md)：Antigravity Python REPL 插件与 `agy-use` 技能
- [python-repl-core](../python-repl-core/README.md)：共享 Python REPL 内核与第三方参考源码（`vendor/`）
- [agy-memory](../agy-memory/)：Antigravity 记忆工具集成
- [skills/](../skills/)：独立自动化与运维工具技能（`browser-use`、`computer-use`、`remote-host`、`shot-sheet`、`_shared`）
