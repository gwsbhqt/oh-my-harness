# dsh-use 架构与实现细节

本文档收纳从 `AGENTS.md` 拆出的实现原理、协议边界与长流程说明，按需查阅。日常快速约束见 [AGENTS.md](../AGENTS.md)，公开安装与使用见 [README.md](../README.md)。

## 为什么必须通过插件接入运行中的 DSH

网页入口需要浏览器登录且一次性令牌由 App 启动时提供；`dsh` CLI 与 SDK（JSON-RPC）均会另起独立进程，不连接当前桌面窗口里的会话。本插件运行在 DSH 进程内部，直接通过 `ctx.typertGateway.invoke({namespace, method, args, peer})` 调用界面同款网关接口（DSH 0.2.1 起每次调用必须传 `peer`，共用 `tooling/runtime/gateway.mjs`），并从 `ctx.typert.local.list()` 动态读取接口描述，因此 DSH 新增接口无需改插件即可通过 `dsh-use api call` 调用。

## 通信口与握手细节

- `GET /v1/health` 与离线 `--capabilities --json` 均暴露 `tool: "dsh-use"`, `protocol: 1` 及 `features`（`local-routing`, `task-outcomes`, `send-receipts`, `chat-preflight`, `restart-receipts`, `settled-wait`, `done-notify`）。CLI 在 `--settled` / `--notify` 写前先核对在线服务的 `/v1/health`，防止将新 CLI 当成旧插件已更新。
- `$DSH_HOME/dsh-use/dsh.sock` 目录权限 `0700`、socket `0600`。为防热重载时旧实例关闭误删新实例 socket，先绑临时路径再硬链接到 `dsh.sock`，关闭前校验 inode 属于自己才删除；每 5 秒自查 socket 缺失并重建。
- 每次调用记一行至 `$DSH_HOME/dsh-use/audit.log`（时间、命令、成功与否、耗时，不记正文）。
- 跨机器通过可选共享库 `agentkit/remote/` 经 SSH 在远端跑 `dsh-use`（`-H` 单次指定，`use`/`pin` 记住默认机器），不开放网络端口。

## 远程机器面板与临时端口隧道

设置页「远程机器」（`src/machines.ts` 与 `src/client/`）与 `open <机器> <服务>`、`tunnel close` 共用隧道逻辑，按 profile 中 `dsh-use` 的 `machines` / `services` 配置驱动：
- 本机端口 = `服务端口 + 10000 + 机器 slot`，按 `scutil --get LocalHostName` 识别本机并排除，重名或端口冲突即报错；每个服务独立走 `ssh -f -N -L 127.0.0.1:<local>:127.0.0.1:<remote>`，不复用连接。
- `open` 取回的带登录口令网址只在宿主交给 `open`，不回传前端；临时端口通过按需扫描远端 `lsof` TCP 监听并在列表选取，由本机 ssh 参数反推活动状态。后端端点 `/api/dsh-use.{plan,scan,tempOpen,tempBrowse,tempClose}` 自带登录校验。

## 重启（`restart`）与升级（`upgrade`）实现

`restart` 由命令行自驱（DSH 退出时插件同步下线），默认 `--quit-via apple-event`（`menu` 路径依赖 `~/.local/bin/computer-use` 只读核对退出菜单）。主要阶段：
1. **预检与单执行者锁**：先跑离线 `doctor`；通过 `restart.lock` 独占保证同一时刻仅有一个执行者，DSH 会话内（非空 `DSH_SESSION_ID` / `DSH_SHELL=1`）自动 `--detach` 并移除会话环境变量，写日志到 `$DSH_HOME/dsh-use/restart-logs/`（最多保留 20 份）。
2. **清场顺序**：暂停在跑会话的自动续跑 `goals/pause` → 中止会话与子代理（`subagents/interruptByUser`）→ 挂 `jobs.wait` 再停普通后台任务（避免宿主发「任务结束」误唤醒闲会话）→ 经 `dsh/restart-prepare` 暂停持久 `dsh-monitor`（失败则 `dsh/restart-abort` 立即接回）→ 处理仅剩定时提醒的确认框后退出或结束进程。
3. **`--before '<命令>'`**：清场后、退出前用 `/bin/sh -c` 执行（上限 10 分钟），仅在无会话/排队用户消息及活动任务时执行；失败则中止重启并向原会话回传日志与原因。
4. **重启后恢复**：等待旧进程退出、新实例就绪；对被中止会话先跑 `requeue-lost` 找回已被取走但未落盘的用户消息，再分别发送「继续」通知（若本轮最后用户消息未回应则原文带上让模型先回复；仅被停任务的闲主人发 `notice --quiet`；被停的子代理通知其上级会话重新派或续接），恢复 `goals/resume` 并重拉显式后台 bash 任务（`monitor --restart never --quiet`）。
5. **`upgrade`**：下载并校验签名/公证/sha512 后离线试启动（`--check`），交给 `restart --install-app` 在旧进程退出后原子替换 `/Applications/DeepSeek Harness.app`，两分钟未就绪自动回滚旧版。

## 等待判据、提问赛跑与模型选择

- **`wait` 与 `wait --settled`**：`wait` 要求会话非运行、无排队、`--since` 后有新 `turn/end` 且最后一轮为 `completed`（`waiting-input` 退出 10，`idle` 退出 11，`running` 退出 124）。`--settled` 与 `--notify` 额外要求本会话及子代理名下无在跑后台任务、子代理非运行/排队、无 active+armed goal、无挂起重启且稳定维持 3 秒。`--notify` 状态写入 `$DSH_HOME/dsh-use/done-watches/`，同目标同通知对象复用单条监听，支持跨机器观察进程。
- **阻塞与限时提问**：`ask_user_question` legacy 阻塞式事件不进会话投影，插件 `prepend` 监听 `user-questions/request`（`src/questions.ts`）与 `dsh-use answer` 赛跑，窗口全关时在 `questionGraceMs` 内通过 `terminal-notifier` 提醒；timed 模式走 `userQuestions/answer`。
- **两档选模与不换模原则**：安装 `dsh-models` 时委托 `modelTiers` 与 `modelSelectAutomatic`（不污染最后手动选择），未安装时走 `src/models.ts` 本地计算；已跑过至少一轮的会话默认拒绝 `model` 切换（退出 2，`--force` 强制），避免丢失前缀缓存。
- **消息通知**：`notice` 使用 `source: { kind: 'dsh-use', form: 'notice' }` 走 `agent.followup` / `agent.steer`（`--quiet` 走 `agent.inject`），严格按返回 `accepted` / `scheduled` 区分状态。
