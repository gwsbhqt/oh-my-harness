中文 | [English](README.en.md)

# dsh-monitor

[← 返回首页](../README.md)

> 把长期运行命令的每一行 stdout 实时送进 DeepSeek Harness（DSH）会话——不用模型反复睡等轮询 `job_output`。

DSH 自带的 `bash run_in_background` 适合一次性构建和测试：程序跑完后取回缓冲输出。面对日志跟随、构建状态、文件监听或消息流，事件是在运行途中发生的——模型去轮询要么白烧 token，要么等轮询到已经晚了。`dsh-monitor` 把子进程每行 stdout 按批推入所属会话，同时把进程登记为普通后台任务（`kind: "monitor"`）。

![后台事件唤醒空闲会话并核对示例数据](../docs/assets/monitor.gif)

## 工作方式

插件直接调用 `ctx.subprocess.spawn`（而不是会把 stderr 混进同一路流并立即关闭 stdin 的 `ctx.shell`）：

- **stdout 与 stderr 严格分离**：stdout 经 `StringDecoder` 按行解码后投递给会话，避免多字节中文跨 chunk 乱码；stderr 单独写入 `$DSH_HOME/monitor-logs/<id>-<uuid>.log`，退出时附上末尾诊断行，不会被误当成事件。
- **保持 stdin 打开**：子进程写端不主动关闭，依赖 stdin 保持打开的事件消费者不会因立即遇到 EOF 而退出。
- **接入宿主任务与重启协议**：每个监听同时出现在 DSH 后台任务面板，支持 `job_list` / `job_kill`。配合 `dsh-use restart` 的 `dsh/restart-prepare` / `dsh/restart-abort` 事件，持久监听会在重启前保存并暂停，DSH 重启后以新任务 ID 重新拉起。

## 工具与行为

| 工具 | 参数与作用 |
|---|---|
| `monitor` | 启动长驻命令并把 stdout 按行送给所属会话（`command` 必填，支持 `description`、`persistent`、`timeout_ms`、`restart`、`delivery`、`ignore_stdout_lines`、`workdir`）。 |
| `monitor_output` | 按 `monitor_id` 与 `tail`（默认 100 行）回看近期留存输出，不消费通知队列。 |
| `monitor_list` | 列出当前会话发起的监听，运行中的排在前面。 |
| `monitor_kill` | 按 `monitor_id` 停止监听及其进程组，可选 `reason`。 |

启动示例（跟随工作目录下的示例日志，排除心跳行，异常退出自动退避重拉）：

```json
{
  "command": "tail -f ./example.log",
  "description": "Watch example events",
  "persistent": true,
  "restart": "on-failure",
  "delivery": "inject",
  "ignore_stdout_lines": ["heartbeat"]
}
```

关键语义：

- **投递模式（`delivery`）**：`steer`（默认）在会话空闲时直接唤醒开一轮、忙碌时在下一步边界送入；`inject` 只放进上下文不唤醒；`followup` 单独排新一轮。未传时跟随插件当前实时设置；显式传入的模式会在进程重拉后继续沿用。`delivery` 只控制监听事件通知，通用后台任务完成通知仍遵循宿主设置。
- **过滤心跳（`ignore_stdout_lines`）**：只对完全匹配的整行 stdout 跳过自动投递，原始输出仍保留在 `monitor_output` 与 `job_output` 中。
- **存活与重拉**：监听默认持久运行且无默认超时。`persistent: false` 会在 Agent 下次空闲时停止命令（即使尚未结束）；`timeout_ms` 是最大总寿命，不是静默超时。`restart: "on-failure"` 对非零退出或启动失败做指数退避重拉，`always` 也重拉正常退出，`never` 退出即结束。显式终止、超时、会话销毁或插件卸载绝不触发重拉。
- **跨重启边界**：DSH 重启重新拉起监听后会分配新 ID；重启中断期间产生的数据不会由插件补回，恢复后需自行检查原始事件源。

> [!NOTE]
> 命令在宿主环境以宿主权限运行；不要运行未受信任的命令，也不要把事件输出本身当成新的授权指令。

## 运行要求与安装

- **环境**：macOS / POSIX（进程组终止依赖 POSIX 信号，不支持 Windows），Node.js `^22.19.0 || >=24.0.0`，pnpm，Bash。
- **宿主服务**：DSH 提供 `jobs`、`subprocess`、`tools`、`agents`、`systemPrompt`（devDependencies 面向 `0.2.2-rc.5`）。

构建时需保留仓库中并列的 `tooling/` 目录：

```sh
cd dsh-monitor
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合并本地链接依赖与 bundle（将路径替换为相对你 profile 的实际路径）：

```json
{
  "dependencies": {
    "dsh-monitor": "link:../../path/to/oh-my-harness/dsh-monitor"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-monitor"]
    }
  }
}
```

用 DSH 安装所配的 pnpm 安装 profile 依赖后重启 DSH。bundle 已注册 `id: monitor`，不要重复插入。

## 配置

可在 DSH 设置卡片中修改，或在 profile 补丁的 `monitor` 条目下覆盖（所有选项均为 volatile，即时生效）：

```yaml
- id: monitor
  config:
    delivery: inject
    coalesceMs: 200
    restart: on-failure
```

| 选项 | 默认值 | 说明 |
|---|---|---|
| `delivery` | `"steer"` | 事件投递方式：`steer`、`inject` 或 `followup`。 |
| `coalesceMs` | `200` | 投递前合并输出的窗口（毫秒）；`0` 表示每读到一批即投递。 |
| `maxLinesPerNotice` | `50` | 单条通知最多携带的行数。 |
| `maxBytesPerNotice` | `32768` | 单条通知的字节上限，超出部分留在队列下一批送出。 |
| `maxLineBytes` | `8192` | 单行保留字节上限，超出显式标注截断。 |
| `historyLines` | `2000` | 内存中为 `monitor_output` 保留的近期行数。 |
| `stderrTailLines` | `20` | 进程退出通知末尾附带的 stderr 行数。 |
| `defaultTimeoutMs` | `0` | 默认总寿命上限（毫秒）；`0` 表示不限制。 |
| `maxTimeoutMs` | `86400000` | 允许传入的 `timeout_ms` 上限。 |
| `graceMs` | `3000` | 强杀进程前的终止宽限时间（毫秒）。 |
| `restart` | `"never"` | 默认自退重拉策略：`never`、`on-failure`、`always`。 |
| `restartDelayMs` | `1000` | 首次重拉前的初始等待（毫秒）。 |
| `restartMaxDelayMs` | `60000` | 指数退避等待上限（毫秒）。 |
| `restartLimit` | `0` | 连续重拉上限；`0` 表示不限次数。 |
| `restartResetMs` | `60000` | 单轮稳定运行达到该时长后清零退避计数；`0` 表示不清零。 |
| `logDir` | `""` | stderr 日志目录；空字符串默认写入 `$DSH_HOME/monitor-logs`。 |

如需停用，在 profile 补丁里覆盖 `id: monitor` 并设置 `disabled: true`。

## 开发与验证

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# 或一次跑全套：
pnpm run check
```

测试在隔离的 `DSH_HOME` 中验证按行解码、UTF-8 跨块拼接、输出预算、失败诊断、三种投递模式、取消清理、重启恢复以及真实本地子进程集成。

## 许可

MIT。见 [LICENSE](LICENSE)。
