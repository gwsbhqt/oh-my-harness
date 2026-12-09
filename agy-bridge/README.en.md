[中文](README.md) | English

# agy-bridge

[← Back to Home](../README.en.md)

Antigravity desktop bridge and background process monitor plugin: includes the `app-bridge` sidecar, 6 `monitor*` MCP tools backed by [`monitor-core`](../monitor-core/README.en.md), inbox hooks, and the [`agy-use`](skills/agy-use/SKILL.md) skill.

## Components

- **Sidecar (`sidecars/app-bridge/bridge.py`)**: local Unix socket bridge for `agy-use` and supervised background process monitors (`steer`, `inject`, `followup`).
- **MCP server (`mcpServers.bridge` in `mcp_config.json`)**: exposes `monitor`, `monitor_output`, `monitor_kill`, `monitor_list`, `monitor_control`, and `monitor_config`.
- **Hooks (`hooks.json`)**: drains inbox notices on `SessionStart`/`PreInvocation`, binds conversation routing on `PreToolUse`/`PostToolUse`, and stops non-persistent monitors on `Stop` (`fullyIdle=true`).
- **Skill ([`skills/agy-use`](skills/agy-use/SKILL.md))**: desktop session management, `doctor`, `restart`, and `agy-use monitor` control plane.

## Run tests

```sh
uv run --frozen --python 3.14 python -m unittest discover -s tests -v
uv run --frozen --python 3.14 python -m unittest discover -s skills/agy-use/tests -v
```
