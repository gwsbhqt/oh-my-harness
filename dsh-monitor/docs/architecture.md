# dsh-monitor 架构与实现细节

本文档收纳从 `AGENTS.md` 拆出的流处理、重启接回、崩溃自愈与配置项说明，按需查阅。日常约束见 [AGENTS.md](../AGENTS.md)，公开说明见 [README.md](../README.md)。

## 工作原理与工具

基于宿主已有机制拼装：`ctx.jobs`（`kind: 'monitor'` 生命周期与面板）、`agent.steer()`（有输出时唤醒或注入）和 `ctx.subprocess.spawn`（分离 `stdout` / `stderr` 与进程组控制）。工具包括 `monitor`、`monitor_output`（只读不消费游标）、`monitor_kill` 和 `monitor_list`（含 `last_line_at`）。

- **投递与心跳过滤**：`delivery` 支持 `steer`（默认）、`inject`（只入上下文不唤醒）和 `followup`；`ignore_stdout_lines` 只按完整 stdout 行精确过滤自动投递（不吞 `monitor_output`）。`persistent: false` 监听在回合 idle 时自动停止，若命令尚未退出则补一条不唤醒通知。
- **结束通知策略**：正常退出且有输出时不额外补发（由宿主 `dsh-tool-jobs` 通知）；仅在非 0 退出、超时或零输出正常退出时补发带 stderr 末尾的通知；退出前刷新排空队列中剩余行。

## 跨插件挂载与重启接回

- 其他插件通过 `await ctx.parallel('dsh/monitor-start', request)` 挂载后台持久监听（`quiet: true` 时不送入会话）。
- 配合 `dsh-use` 约定三个跨插件事件：`dsh/restart-survivors`、`dsh/restart-prepare`（写 `$DSH_HOME/monitor/suspended.json` 600 权限并挂 `jobs.wait` 后停进程，防宿主误唤醒）、`dsh/restart-abort`（失败回滚立即接回）。新进程启动时若暂停未超过 30 分钟且找回主人会话则按原命令与目录重拉，并发送不唤醒说明（重启期间丢掉的输出不补）。

## 重拉与配置项

- `restart` 策略：`never`（默认）、`on-failure`（长驻推荐）、`always`。**被人叫停（kill/超时/销毁/卸载）永不重拉**；重拉保留原 job id 与日志但重建 `LineReader` 防跨进程半行拼接；2 倍退避（封顶 60s），活过 `restartResetMs`（默认 60s，`0` 表示从不判健康）清零计数。
- 配置条目与命名空间均为 `monitor`，全字段 `volatile`，客户端设置卡由 `src/client/index.tsx` 自注册；主要字段：`delivery`、`coalesceMs`（200）、`maxLinesPerNotice`（50）、`maxBytesPerNotice`（32768）、`maxLineBytes`（8192）、`historyLines`（2000）、`stderrTailLines`（20）、`defaultTimeoutMs`（0）、`maxTimeoutMs`（86400000）、`graceMs`（3000）、`restart`、`restartDelayMs`（1000）、`restartMaxDelayMs`（60000）、`restartLimit`（0）、`restartResetMs`（60000）、`logDir`。
