---
name: agy-use
description: 通过 Antigravity App 的官方 Sidecar 列出和管理本机或远端 SSH（-H/--host）桌面会话，向指定会话发送消息、核对收件和回复、按完成回调通知（--notify），以及执行健康检查与安全重启。
---

# agy-use

有 Python 技能内核时直接调用 `skills.agy_use` 完整下划线入口；无内核的传统代理使用 `agy-use` 命令行入口。读取、导入或调用失败时先报告并定位，不得换方式绕过接口。完整参数、套接字约定、退出码和异常边界见 [参数与回执](references/commands.md)。

`agy-use` 通过随插件提供的官方 Sidecar（`agy-bridge/app-bridge`）连接正在运行的 Antigravity 桌面 App。

## 检查桌面 Sidecar 与定位会话

先确认桌面 App 正在运行且 `agy-bridge/app-bridge` Sidecar 已启用，再列出或按关键词筛选桌面会话。`sessions` 默认隐藏已归档会话；全量扫描传 `limit=0`（命令行 `--limit 0`），返回 `{"sessions": [{"id", "title", "run_state", "update_time", ...}], "meta": ...}`；`get` 返回详情嵌套在 `detail["conversation"]` 下。目标可传完整编号或至少 4 位的唯一前缀，歧义或不存在时直接报错，不猜替代会话。

```python
state = await skills.agy_use.health()
listed = await skills.agy_use.sessions(query="demo", limit=20)
detail = await skills.agy_use.get("11112222")
```

```sh
agy-use health
agy-use sessions --query "demo" --limit 20
agy-use get 11112222
```

## 新建与向指定已有会话发消息

把首条任务传给 `new`，可以当场等待，也可以先保存创建回执。稍后核对首轮回复时，用回执中的会话编号、`since_step` 和 `prompt`，并启用首条用户输入匹配。只传标题会创建空会话。

```python
created = await skills.agy_use.new("请只回复 READY。", title="smoke-check")
receipt = created["receipt"]
reply = await skills.agy_use.wait(
    receipt["conversation_id"], since_step=receipt["since_step"],
    expected_prompt=receipt["prompt"], allow_user_input=receipt["created"], timeout=120,
)
```

```sh
agy-use new "请只回复 READY。" --title "smoke-check"
agy-use wait 11112222 --since-step -1 --expected-prompt "请只回复 READY。" --allow-user-input --timeout 120
```

`send` 先核对当前桌面会话并保存发送前的步号。启用等待后，它按收件正文找到这一条消息，再读取同一轮的最终答复；若只需严格确认对方已收件、不等本轮结束，使用只等收件确认选项（只返回确认标志、步骤索引和必要错误/状态字段，不输出事件或对话资料）。若先发送、稍后再等，请保留回执中的会话编号、`since_step` 和 `prompt`。

`since_step` 是**发送前基线**，不是观测到的 `receipt_step_index`；按正文匹配时，收件步必须严格大于基线。跨宿主派工稍后复核时，要同时使用原回执的 `since_step` 与 `prompt`（作为 `expected_prompt`），不能省略正文后逐个尝试相邻步号来猜归属。不带 `expected_prompt` 的步号查询会在下一条输入或系统收件处保守截断；其 `unanswered` 不是“原单没有最终答复”的充分证据。 对结构化 `sender=system` 与 `MESSAGE_PRIORITY_LOW` 的相邻消息，公开契约不能区分普通通知与合法低优工作提醒：只有边界前没有明确完成或其他确定终态时，精确续等才返回 `ambiguous-reply`；若边界前已有明确 DONE，仍返回前面的原答复，绝不采用 LOW 后的别单答复。

```python
sent = await skills.agy_use.send("11112222", "请继续核对上一轮结果。", wait=True, timeout=120)
receipt_acked = await skills.agy_use.send("11112222", "请收件。", wait_receipt=True, timeout=20)
receipt = sent["receipt"]
waited = await skills.agy_use.wait(receipt["conversation_id"], since_step=receipt["since_step"],
                                   expected_prompt=receipt["prompt"], timeout=120)
waited_receipt = await skills.agy_use.wait(receipt["conversation_id"], since_step=receipt["since_step"],
                                           expected_prompt=receipt["prompt"], receipt_only=True, timeout=20)
```

```sh
agy-use send 11112222 "请继续核对上一轮结果。" --wait --timeout 120
agy-use send 11112222 "请收件。" --wait-receipt --timeout 20
agy-use wait 11112222 --since-step 4 --expected-prompt "请继续核对上一轮结果。" --timeout 120
agy-use wait 11112222 --since-step 4 --expected-prompt "请收件。" --receipt-only --timeout 20
```

`status=unanswered` 且 `receipt_confirmed=true` 表示 App 已收件，但未观察到本轮最终文字回复。请结合返回里的非内容字段 `diagnosis`（或用 `read` 查看 `diagnosis`）区分 `still_running`、`transport_error` / `step_error`、`cancelling` / `user_cancelled` 或 `unknown_idle`，并按 `next_action` 与 `unsettled_tool_calls` 决策：任何已发送请求均不提供自动重发推荐；`completed` 严禁重发，`cancelling`/`user_cancelled` 严禁自动续接，存在 `unsettled_tool_calls` 或已触发工具调用时先核清目标产物后再在原会话发一条不重复副作用的显式续接消息。发送或等待超时、断开或本地中断时也保留回执，需要复核时用原来的 `since_step` 和正文再次调用 `wait`。

## 读取回复与管理桌面会话

`read` 读取同一 `conversation_id` 对应的本地 `transcript.jsonl`（或完整转录）及实时 `run_state`，返回 `steps`（原始 `transcript.jsonl` 步骤字典，每步含 `step_index`、`type` 与 `content`，不含 `response`/`answer`）、`total_steps`、`last_step_index`、`has_more` 与 `diagnosis`；`last` 与 `wait` 返回最近一条助手回复（正文在 `response` 字段，附 `reply_step_index`、`last_step_index`、`total_chars`、`truncated`）。`sessions` 返回 `sessions` 列表与 `meta`。`rename`、`archive`、`update` 和 `delete` 只在用户明确授权时对指定会话执行；`delete` 不可撤销。

```python
steps = await skills.agy_use.read("11112222", from_step=0, limit=20)
reply = await skills.agy_use.last("11112222", chars=4000)
renamed = await skills.agy_use.rename("11112222", "新的会话标题")
archived = await skills.agy_use.archive("11112222")
```

```sh
agy-use read 11112222 --from-step 0 --limit 20
agy-use last 11112222 --chars 4000
agy-use rename 11112222 "新的会话标题"
agy-use archive 11112222
```

## 健康检查与安全重启

`doctor` 检查 `~/.gemini` 目录、`config.json`、`mcp_config.json`、插件与钩子、技能链接、`$DATA/monitor/` 配置文件以及在线 `app-bridge` Sidecar（启用离线模式可仅做离线检查，在线模式同时汇报 `monitor_available` 与 `monitors_active`）。`restart` 默认先跑离线 `doctor`，通过后先请求 Sidecar 暂停持久监听（`monitor_restart_prepare`），再优雅退出 Antigravity、等主进程落净、可选执行前置命令、重新拉起 App 并等待 Sidecar 就绪（若退出或前置命令失败则 best-effort 调用 `monitor_restart_abort` 恢复）。在 Antigravity 内部触发自重启时启用后台脱离模式，事后用重启状态查询核对结果。

```python
diag = await skills.agy_use.doctor()
diag_off = await skills.agy_use.doctor(offline=True)
job = await skills.agy_use.restart(detach=True)
status = await skills.agy_use.restart_status(request_id=job["request_id"])
```

```sh
agy-use doctor
agy-use doctor --offline
agy-use restart --detach
agy-use restart-status
```

## 后台命令监听（`monitor`）

通过 `bridge.sock` 在指定未归档桌面会话下启动、查看、暂停、恢复或终止后台命令监听（支持 `--workdir` 绝对路径、正则过滤、静默模式 `--quiet`、重启策略 `--restart` 与远端执行 `--exec-host`；`output` 为只读回看，不消费事件投递队列；`pause`/`resume`/`control`/`config` 可动态调整策略或全局配置）。启动前会自动解析并校验目标会话存在且未归档。

```python
started = await skills.agy_use.monitor_start("11112222", command="npm run dev", workdir="/abs/path/to/app", label="dev-server", restart="on-failure")
listed = await skills.agy_use.monitor_list("11112222", include_finished=False)
out = await skills.agy_use.monitor_output(started["id"], tail=100, include_stderr=True)
await skills.agy_use.monitor_pause(started["id"])
await skills.agy_use.monitor_resume(started["id"])
await skills.agy_use.monitor_kill(started["id"], reason="done")
cfg = await skills.agy_use.monitor_config("get")
```

```sh
agy-use monitor start 11112222 --command "npm run dev" --workdir /abs/path/to/app --label dev-server --restart on-failure
agy-use monitor list 11112222 --active-only
agy-use monitor output mon-1 --tail 100 --stderr
agy-use monitor pause mon-1
agy-use monitor resume mon-1
agy-use monitor kill mon-1 --reason "done"
agy-use monitor config get
```

## 跨机器控制（`-H` / `hosts` / `use`）

基于 `agentkit.remote` SSH 远程路由：单次转发到远端执行 `agy-use`（如 `doctor`、`health`、`sessions`、`read`、`last`、`send`、`archive`、`restart`、`monitor`；命令行传 `-H <主机别名>`，Python 传 `host="alpha"`），用 `hosts` 查看可用主机（返回 `target` 与 `hosts`），用 `use` 切换默认目标机器（传主机别名或 `local`，`clear=True` / `--clear` 清除默认设置），用 `--local`（Python 传 `local=True`）强制本机执行。默认机器只属于 `agy-use`，先查再改，远端失败不退回本机。

```python
avail = await skills.agy_use.hosts()
diag = await skills.agy_use.doctor(host="alpha")
listed = await skills.agy_use.sessions(limit=10, host="alpha")
reply = await skills.agy_use.last("11112222", chars=4000, host="alpha")
steps = await skills.agy_use.read("11112222", from_step=0, limit=20, host="alpha")
sent = await skills.agy_use.send("11112222", "请继续核对上一轮结果。", wait=True, host="alpha")
archived = await skills.agy_use.archive("11112222", host="alpha")
job = await skills.agy_use.restart(detach=True, host="alpha")
mons = await skills.agy_use.monitor_list(include_finished=False, host="alpha")
pinned = await skills.agy_use.use()
```

```sh
agy-use hosts --json
agy-use -H alpha doctor
agy-use -H alpha sessions --limit 10
agy-use -H alpha last 11112222 --chars 4000
agy-use -H alpha read 11112222 --from-step 0 --limit 20
agy-use -H alpha send 11112222 "请继续核对上一轮结果。" --wait
agy-use -H alpha archive 11112222
agy-use -H alpha restart --detach
agy-use -H alpha monitor list --active-only
agy-use use
```

## 异步完成回调（`--notify`）

派发长任务给另一条 AGY 会话时，可传入完成回调目标（支持 `self`、`agy:<UUID>`），无需阻塞等待；后台 watcher 会脱离当前进程组等待目标落定并把结果摘要投递回目标会话，随时可查回调状态。Python 接口同时传入 `host=` 与 `notify=` 时，会在本机先行解析回调目标，远端仅执行发送不携带 `--notify`，成功后再由本机后台 watcher 跨机轮询远端会话并在结束后投递回本机目标。

```python
sent = await skills.agy_use.send("11112222", "跑完回归测试并汇报结果", notify="agy:11112222-bbbb-0000-0000-000000000002")
created = await skills.agy_use.new("分析日志并给出结论", title="log-audit", notify="agy:11112222-bbbb-0000-0000-000000000002")
watch = await skills.agy_use.notify_status(sent["notify"]["watch_id"])
```

```sh
agy-use send 11112222 "跑完回归测试并汇报结果" --notify self
agy-use new "分析日志并给出结论" --title "log-audit" --notify agy:11112222-bbbb-0000-0000-000000000002
agy-use notify-status
```
