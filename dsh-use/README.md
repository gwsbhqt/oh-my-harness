中文 | [English](README.en.md)

# dsh-use

[← 返回首页](../README.md) · [设计取舍：主控与长工](../docs/design/controller-worker.md)

> 把正在运行的 DeepSeek Harness（DSH）桌面实例通过私有 Unix socket 开放给外部 Agent：查会话、派活、按真实完成条件等待、答复提问、带失败恢复凭证续跑，或跨 SSH 调度另一台机器上的 DSH。

DSH 自带的网页端口只认启动时注入浏览器的一次性令牌，而 `dsh` 命令行会另起新进程——外部 Agent（如 Hermes、Claude Code、Codex、Antigravity）没有办法直接操作**此刻正在跑的那一个实例**。`dsh-use` 挂在 DSH 进程内部，把受控能力包装成 CLI、异步 Python API（`skills.dsh_use`）与 stdio MCP 服务。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/controller-worker-dark.svg">
  <img alt="主控派单、保存发送回执、长工执行、无阻塞唤醒与独立验收的闭环" src="../docs/assets/controller-worker-light.svg">
</picture>

![主控派单、长工执行、主控验收的真实会话节选](../docs/assets/controller-worker.gif)

## 安装

**仅支持 macOS**（打开应用、重启、系统通知与主机名识别依赖 macOS 能力；跨 SSH 启动桌面端要求目标机已登录图形桌面）。需要 Node.js `^22.19.0 || >=24.0.0`、pnpm、Python 3 和 DSH 桌面应用。

保留仓库并列的 `tooling/` 目录，在插件目录构建与自检：

```sh
cd dsh-use
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合入链接依赖与 bundle，并将 `dsh-use/bin` 加入 `PATH`：

```json
{
  "dependencies": {
    "dsh-use": "link:../../path/to/oh-my-harness/dsh-use"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-use"]
    }
  }
}
```

用 DSH 所配的 pnpm 安装 profile 依赖。重启 DSH 前先运行 `dsh-use doctor --json` 做离线与隔离试启动校验；改动插件代码必须重启 DSH 才会清掉 Node 模块缓存。

给外部 Agent 使用时，将 `skills/dsh-use`（以及可选的 `skills/dsh-supervise`）暴露到 Agent 的技能目录。`skills/dsh-use` 同时包含 `SKILL.md`（CLI）、`PYSKILL.md`（Python）与 `src/dsh_use`（加载为 `skills.dsh_use`），保留完整目录即可。

## 本机使用：先查再派，保存回执

常用工作流：先做只读查询确认目标会话，再带着明确范围、必跑检查与结束通知派活，保存返回的 `sessionId` 和 `since` 序号，用 `wait --settled` 等待真正收口：

```sh
dsh-use health --json
dsh-use sessions --limit 3 --json
dsh-use pick fast --json
dsh-use new example-workspace --tier fast --json
dsh-use send WORKER_SESSION 'Revise the guide within scope and report checks run.' --notify LEAD_SESSION --json
dsh-use wait WORKER_SESSION --since RECEIPT_SEQ --settled --json
```

在支持 Python 技能的 REPL 中调用同一套命令（返回结构化 JSON、`exit_code`、`stdout` 与 `stderr`，非零退出不会伪装成功）：

```python
await skills.dsh_use.health()
await skills.dsh_use.sessions(limit=3)
await skills.dsh_use.pick("fast")
```

关键语义与退出码：

- **等待收口（`--settled`）**：不止等当前这一轮停下，而是要求同时满足：本轮已结束、不在运行、无排队消息、名下（含子代理）没有运行中的后台任务、子代理未在工作、持续目标不会自动续跑，且状态连续保持 3 秒。
- **消息插队与中断**：`send` 默认排到下一轮；`--now` 插进当前这一轮（旧名 `--steer`）；`--interrupt` 先停下当前步再发。
- **跨宿主完成回执**：在 Antigravity 会话中传 `--notify self`（读取 `ANTIGRAVITY_CONVERSATION_ID`）或显式 `notify="agy:<conversation_id>"`，长工真做完后会通过本机 `bridge.sock` 给发起会话送去一条纯状态完成通知。
- **稳定退出码**：`0` 成功完成；`1` 任务失败/中止或宿主报错；`2` 用法错误、会话歧义或被规则拦截；`10` 会话停下来等你回答（`wait`/`chat`/`status`）；`11` 会话空闲且起点后无新内容；`69` DSH 未运行或插件未加载；`124` 等待超时。

### `new` / `send` / `chat` 失败时的回执核对

发送回执只证明请求被接收，不证明任务完成。遇到请求失败或回包不完整时，先按返回字段查清，**不要直接重跑 `new` 或重发任务**：

| 情况 | 返回中的恢复字段 | 下一步动作 |
|---|---|---|
| 已尝试发送首条消息，投递状态未知 | `send-unconfirmed` 在 `error.details`；发送抛异常在顶层 `data`；均带 `sessionId`、`since`、`requestId`、`sent: null` | 用两个完整 ID 查 `dsh-use receipt <sessionId> <requestId>`；确认收件后从 `since` 执行 `wait` |
| 已建会话，发送前准备失败 | 顶层 `data` 含 `created: true`、`sessionId`、`sent: false` | 用 `dsh-use status <sessionId>` 找回已有会话，首问尚未发出 |
| 未返回可用会话 ID | 顶层 `data` 含 `created: null`、`sent: false` | 在同主机运行 `dsh-use sessions --include-blank` 核对近期会话 |
| 已有会话 `send` / `chat` 回包前抛异常 | 顶层 `data` 含 `sessionId`、`since`、`requestId`、`sent: null`（无 `created`） | 先用 `receipt` 检查是否已入队或成为用户消息；`chat` 不会自动重发 |

## 常用命令速览

- **生命周期与检查**：`health`、`doctor`、`start`、`restart`（支持 `--before`、`--detach`、`--notify`、`--kill`、`--quit-via`、`--install-app`）、`upgrade`、`quit-check`、`restart-status`、`restart-watch`。
- **会话读取与写入**：`workspaces`、`sessions`、`status`、`read`、`last`、`receipt`、`new`、`send`、`chat`、`wait`、`wait-idle`、`answer`、`cancel`、`queue`、`cwd`、`goal`、`schedule`、`fork`、`archive`/`unarchive`、`rename`。
- **模型、额度与系统**：`models`、`pick`、`model`、`quota`、`plugins`、`plugin install|remove|enable|disable`、`config`、`notify`、`notice`、`monitor`、`kill-jobs`、`web-url`、`open`、`tunnel close`、`api list|describe|call`。

执行 `dsh-use help [命令]` 查看全部参数细节；所有命令均支持 `--json`（成功 `{ok:true,status,data}`，失败 `{ok:false,error:{code,message}}`）。

## 配置

在 profile 补丁的 `dsh-use` 条目下覆盖配置（`config` 会整块替换 bundle 默认块，提供机器布局时需同时保留 `machines` 和 `services`）：

```yaml
- id: dsh-use
  config:
    machines: []
    services: []
    tiers:
      normal: [provider/main-model]
      fast: [provider/fast-model]
    quotaFromModelPrefix: []
    readOnly: false
```

| 选项 | 默认值 | 作用 |
|---|---|---|
| `readOnly` | `false` | 拒绝一切写命令（发消息、改会话、装插件、改配置等）。 |
| `denyNamespaces` | `[credentials, terminal, dynamicCordisRunner, account]` | 禁止访问的内部命名空间，通用 `api call` 同样受限。 |
| `waitSliceMs` | `30000` | 服务端单次等待切片上限（`1000–120000` ms）；CLI 自动分段续等。 |
| `questionGraceMs` | `600000` | 所有 UI 窗口关闭后仍等待 `dsh-use answer` 回答提问的宽限时长（`0` 不延长，最大 `86400000` ms）。 |
| `tiers.normal` / `tiers.fast` | `[]` / `[]` | 按优先级排列的 `provider/model` 列表；未安装外部档位服务时使用。 |
| `quotaFromModelPrefix` | `[]` | 模型 ID 首段代表额度来源的服务商列表（如配了 `relay`，`relay/vendor/model` 归入 `vendor`）。 |
| `machines` | `[]` | 设置「远程机器」页签的机器清单（`id`、`label`、`hostname`、`slot` `0–9`、可选 `secondary`）。 |
| `services` | `[]` | 清单机器可开隧道的服务（`id`、`label`、`port` `1–55526`，可选 `on`、`check`、`open`、`actions`）。 |

服务命令参数支持 `{base}`、`{port}`、`{localPort}`、`{machine}` 占位符，固定本地隧道端口为 `port + 10000 + slot`；远程命令引号兼容 bash、zsh 与 fish。未配置外部额度服务时，`quota` 返回 `quota-unavailable`，`pick` 使用本地配置列表与默认 10% 预留。

## 跨机器控制

远程执行要求 OpenSSH 别名、免密密钥认证、两端兼容的 `dsh-use` 以及相邻目录 `skills/_shared` 中的 `agentkit/remote` 包（可用 `DSH_USE_SHARED_ROOT` 覆盖位置）。

```sh
dsh-use -H alpha health --json
dsh-use hosts --json
dsh-use use alpha --json
dsh-use --local health --json
dsh-use use local --json
```

缺少共享远程支持时，远端命令会直接返回结构化错误提示而不会回退到本机执行。跨机器 `send --notify self` 会记录远端发送回执并在发起机监听完成；跨机器 `chat --notify self` 会在发送前拒绝。

## MCP 服务（`dsh-use mcp`）

在 MCP 客户端配置使用 `bin/dsh-use` 的绝对路径并传参 `mcp`（纯本机 stdio 传输，不继承已记住的远端机器）。为 Raycast 等客户端提供窄作用域工具集（不开放全局重启、插件管理或任意内部 API 写入）：

- 会话发现与只读：`dsh_list_workspaces`、`dsh_list_sessions`、`dsh_read_session`、`dsh_attach_session`
- 幂等任务编排（需传 `request_key`）：`dsh_create_task`、`dsh_read_task`、`dsh_continue_task`、`dsh_answer_task`、`dsh_cancel_task`

详见 [MCP 客户端指引](skills/dsh-use/references/raycast.md)。

## 监督分工（`dsh-supervise`）

随附的 [dsh-supervise 技能](skills/dsh-supervise/SKILL.md)把任务拆给「主控会话 + 长工会话」：主控写明目标、范围、检查清单与可独立达成的终点后暂停等待；长工执行并回报；`watchdog.py` 在完成通知外补充停滞、断连、恢复与检查器异常告警（监管跨机长工时在看守命令内加 `--host alpha`）：

```sh
dsh-use monitor LEAD_SESSION --cwd /path/to/project --label 'worker watchdog' --quiet \
  --command 'python3 -I /path/to/oh-my-harness/dsh-use/skills/dsh-supervise/scripts/watchdog.py --lead LEAD_SESSION --worker WORKER_SESSION'
```

监督结束时停止返回的监控器；验收时对照任务书独立核验产物，不把汇报或回执本身当作通过证明。

## 安全与边界

- 控制服务端监听 `$DSH_HOME/dsh-use/dsh.sock`（目录 `0700`，socket `0600`），不监听 TCP 端口，信任同一操作系统账号下的进程。`DSH_HOME`、`DSH_USE_SOCKET` 与 `DSH_APP` 仅在本机选择状态目录与目标应用。
- 设置页远程隧道仅绑定回环地址；打开 `web-url` 不会把登录令牌暴露给设置页。
- 运行日志记录命令名、耗时与结果，不落盘消息正文；发消息、取消、改配置等写操作仍遵循用户授权边界。

## 开发与验证

```sh
pnpm run check
python3 -I skills/dsh-supervise/scripts/test_watchdog.py
```

覆盖 TypeScript 类型检查、构建、Node 测试、Python API 测试、bash/zsh/fish 引号测试以及 watchdog 测试。协议约束见 [AGENTS.md](AGENTS.md)，按 [MIT](LICENSE) 许可发布。
