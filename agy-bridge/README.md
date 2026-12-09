中文 | [English](README.en.md)

# agy-bridge

[← 返回首页](../README.md)

Antigravity 桌面控制与后台进程监听插件：包含 `app-bridge` Sidecar、基于 [`monitor-core`](../monitor-core/README.md) 的 6 个 `monitor*` MCP 工具、非唤醒收件箱钩子与 [`agy-use`](skills/agy-use/SKILL.md) 技能。

## 组成

- **Sidecar（`sidecars/app-bridge/bridge.py`）**：暴露本地 Unix socket 给 `agy-use` 与 `monitor*` 工具，托管长跑进程并将事件通过 `steer`/`inject`/`followup` 投递回对话。
- **MCP 服务（`mcp_config.json` 中的 `mcpServers.bridge`）**：暴露 `monitor`、`monitor_output`、`monitor_kill`、`monitor_list`、`monitor_control`、`monitor_config`。
- **钩子（`hooks.json`）**：在 `SessionStart`/`PreInvocation` 排干收件箱通知，在 `PreToolUse`/`PostToolUse` 绑定会话与工作区，在 `Stop`（`fullyIdle=true`）停止非持久监听。
- **技能（[`skills/agy-use`](skills/agy-use/SKILL.md)）**：桌面会话控制、`doctor`、`restart` 与 `agy-use monitor` 控制面。

## 运行测试

```sh
uv run --frozen --python 3.14 python -m unittest discover -s tests -v
uv run --frozen --python 3.14 python -m unittest discover -s skills/agy-use/tests -v
```
