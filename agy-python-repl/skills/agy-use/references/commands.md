# 参数与回执

## 架构与运行条件

`agy-use` 控制正在运行的 **Antigravity App**，依赖随 `repl` 插件（目录 `agy-python-repl`）提供的官方 Sidecar（`sidecars/app-bridge/sidecar.json`）。

- Sidecar 由 Antigravity App 启动并注入 `ANTIGRAVITY_LS_ADDRESS`、`ANTIGRAVITY_CSRF_TOKEN`、`ANTIGRAVITY_APP_DATA_DIR` 和 `agentapi` 入口；CSRF 令牌只保留在 Sidecar 进程内存中，不写入磁盘，也不通过套接字返回。
- 外部进程（如终端、其他代理或 Python REPL 内核）仅连接当前本机账户可访问的 Unix 套接字：优先读取 `AGY_USE_SOCKET`（或 `--socket` / `socket_path`），未指定时使用 `${XDG_STATE_HOME:-~/.local/state}/agy-use/bridge.sock`（目录权限 `0700`，套接字与元数据 `0600`）。

## Antigravity App 函数与命令

所有 Python 函数均为异步函数，使用 `await skills.agy_use.<函数>(...)`。`timeout` 单位均为秒，`wait`、`new`、`send` 支持 `timeout=0` 表示一直等待到本轮结束；其余操作要求有限正数秒。

除 `hosts` / `use` / `pin` 外，所有函数与命令均支持跨机器参数 `host: str | None = None`（CLI `-H/--host`）与 `local: bool = False`（CLI `--local`），与 `dsh-use` 共用 `agentkit.remote` SSH 转发层及各自的 `pin.json`（`${XDG_STATE_HOME:-~/.local/state}/agy-use/pin.json`）。`host` 与 `local=True` 互斥；未传时读取 `pin.json`，配置文件损坏或不可读时返回 `invalid-pin`，绝不静默退回本机。CLI 始终输出 JSON，子命令亦接受 `--json` 选项。

| Python 函数 | `agy-use` 子命令 | 底层官方入口 |
| --- | --- | --- |
| `health(*, socket_path=None, timeout=10)` | `health [--socket PATH] [--timeout 秒]` | Sidecar `ConversationService/ListConversations` + `agentapi` 检查 |
| `sessions(*, query=None, project_id=None, tags=None, include_archived=False, limit=20, ...)` | `sessions [--query 词] [--project-id ID] [--tag T] [--include-archived] [--limit N]` | `ConversationService/ListConversations`（按需自动翻页） |
| `get(conversation_id, *, include_archived=True, include_metadata=True, ...)` | `get 会话编号 [--active-only] [--no-metadata]` | `ConversationService/GetConversation` + `agentapi get-conversation-metadata` + 本地 `transcript.jsonl` 摘要 |
| `new(prompt="", *, project_id=None, environment_id=None, title=None, model=None, tags=None, wait=False, timeout=120, poll_interval=0.5, ...)` | `new [提示] [--project-id ID] [--title 标题] [--model 模型] [--tag T] [--wait] [--timeout 秒]` | `ConversationService/CreateConversation`，可选轮询等待完成 |
| `send(conversation_id, prompt, *, title=None, wait=False, wait_receipt=False, timeout=120, poll_interval=0.5, ...)` | `send 会话编号 提示 [--title 标题] [--wait \| --wait-receipt] [--timeout 秒]` | 先 `GetConversation` 确认目标存在，再调用 `agentapi send-message` |
| `wait(conversation_id, *, since_step=None, since_time=None, expected_prompt=None, allow_user_input=False, receipt_only=False, timeout=120, poll_interval=0.5, ...)` | `wait 会话编号 [--since-step N] [--since-time ISO] [--expected-prompt 正文] [--allow-user-input] [--receipt-only] [--timeout 秒]` | 轮询 `GetConversation` 与 `transcript.jsonl`（含截断回落 `transcript_full.jsonl`） |
| `read(conversation_id, *, from_step=0, limit=50, full=False, ...)` | `read 会话编号 [--from-step N] [--limit N] [--full]` | 读取本地 `transcript.jsonl`（或 `transcript_full.jsonl`）与 `GetConversation` |
| `last(conversation_id, *, chars=4000, ...)` | `last 会话编号 [--chars N]` | 提取最近一条 `PLANNER_RESPONSE` |
| `rename(conversation_id, title, ...)` | `rename 会话编号 新标题` | `ConversationService/UpdateConversation` |
| `archive(conversation_id, *, archived=True, ...)` | `archive 会话编号 [--unarchive]` | `ConversationService/UpdateConversation` |
| `update(conversation_id, *, title=None, archived=None, pinned=None, starred=None, tags=None, group_id=None, ...)` | `update 会话编号 [属性选项...]` | `ConversationService/UpdateConversation` |
| `delete(conversation_id, ...)` | `delete 会话编号` | `ConversationService/DeleteConversation` |
| `doctor(*, home=None, socket_path=None, timeout=10, offline=False, host=None, local=False)` | `doctor [--offline] [--home DIR] [--socket PATH] [--timeout 秒]` | 离线目录/配置与 `$DATA/monitor/` JSON 检查 + Sidecar `health`（含 `monitor_available` / `monitors_active`） |
| `restart(*, app_path=None, before=None, detach=False, timeout=90, quit_timeout=30, ..., host=None, local=False)` | `restart [--app PATH] [--before CMD] [--detach] [--skip-doctor]` | 重启前 `monitor_restart_prepare`（失败时 `monitor_restart_abort`）、优雅退出并重拉 App |
| `restart_status(*, request_id=None, state_dir=None, host=None, local=False)` | `restart-status [--request-id UUID] [--state-dir DIR]` | 读取重启状态文件（含 `monitors_suspended`、`monitors_abort_recovery`、`monitors_active_after`） |
| `notify_status(watch_id=None, *, state_dir=None, host=None, local=False)` | `notify-status [WATCH_ID] [--state-dir DIR]` | 读取 `--notify` 回调监视记录（含跨机源主机 `source_host`） |
| `monitor_start(conversation_id, *, command, workdir=None, label=None, persistent=True, timeout_ms=None, restart=None, delivery=None, ignore_stdout_lines=None, ignore_stdout_patterns=None, match_stdout_patterns=None, coalesce_ms=None, notify_on_exit=None, quiet=False, exec_host=None, allow_duplicate=False, ...)` | `monitor start 会话编号 --command CMD [--workdir ABS_DIR] [--label NAME] [--no-persistent] [--timeout-ms MS] [--restart MODE] [--delivery MODE] [--ignore-line S] [--ignore-pattern RE] [--match-pattern RE] [--coalesce-ms MS] [--notify-on-exit MODE] [--quiet] [--exec-host HOST] [--allow-duplicate]` | 校验目标存在且未归档后经 `bridge.sock` `monitor_start` 启动后台监听 |
| `monitor_list(conversation_id=None, *, include_finished=True, ...)` | `monitor list [会话编号] [--active-only]` | `bridge.sock` `monitor_list`（指定会话时先解析编号） |
| `monitor_output(monitor_id, *, tail=100, since_seq=None, include_stderr=False, stderr_tail=20, filter_pattern=None, ...)` | `monitor output ID [--tail N] [--since-seq N] [--stderr] [--stderr-tail N] [--filter RE]` | `bridge.sock` `monitor_output`（只读输出，不消费投递队列） |
| `monitor_kill(monitor_id, *, reason=None, ...)` | `monitor kill ID [--reason TEXT]` | `bridge.sock` `monitor_kill` |
| `monitor_pause(monitor_id, ...)` / `monitor_resume(monitor_id, ...)` | `monitor pause ID` / `monitor resume ID` | `bridge.sock` `monitor_control`（`pause` / `resume`） |
| `monitor_control(monitor_id, *, action, delivery=None, quiet=None, restart=None, ignore_stdout_lines=None, ignore_stdout_patterns=None, match_stdout_patterns=None, coalesce_ms=None, ...)` | `monitor control ID --action ACT [...]` | `bridge.sock` `monitor_control`（`pause` / `resume` / `update` / `restart_now`） |
| `monitor_config(action="get", *, settings=None, ...)` | `monitor config [get\|set\|reset] [--json-patch JSON]` | `bridge.sock` `monitor_config` |
| `hosts()` | `hosts [--json]` | 列出 `~/.ssh/config` 主机别名与当前默认目标 |
| `use(name=None, *, clear=False)` / `pin(name=None, *, clear=False)` | `use [主机别名\|local] [--clear] [--json]` / `pin ...` | 查看或设置 `agy-use` 默认目标机器 |
| `capabilities(*, host=None, local=False)` | `[--local] --capabilities --json` | 读取本机或远端离线能力握手信息 |

### 常用返回字段

- `sessions`：`ok`、`sessions`（含 `id`、`title`、`summary`、`run_state`、`archived`、`pinned`、`starred`、`tags`）、`meta`（`shown`、`matched`、`include_archived`、`next_page_token`）。
- `get`：`ok`、`conversation_id`、`conversation`、`raw_conversation`、`metadata`、`transcript`（`exists`、`path`、`total_steps`、`last_step_index`、`last_response_preview`）。
- `read`：`ok`、`conversation_id`、`conversation`、`total_steps`、`last_step_index`、`has_more`、`diagnosis`、`steps`（原始 `transcript.jsonl` 步骤字典，每步含 `step_index`、`type`、`source`、`status`、`created_at` 与正文 `content`，不含 `response`/`answer`）。
- `last`：`ok`、`conversation_id`、`conversation`、`response`（最近一条 `PLANNER_RESPONSE` 正文）、`reply_step_index`、`last_step_index`、`total_chars`、`truncated`、`model`、`created_at`。
- `new` / `send` / `wait`：`ok`、`status`、`timed_out`、`receipt`（`conversation_id`、`since_step`、`prompt`）、`receipt_confirmed`、`receipt_step_index`、`reply`、`reply_step_index`、`diagnosis`（启用 `--notify` 时附 `notify.watch_id`）。
- `hosts` / `use` / `pin`：`ok`、`tool`（`"agy-use"`）、`target`（当前默认目标，`"local"` 或主机别名）；`hosts` 另含 `hosts` 列表。

### 目标定位与送达核实约定

带首条任务的 `new` 回执包含 `created=true`、`conversation_id`、`since_step=-1` 和原样的 `prompt`。在同一会话续等时，Python 传 `allow_user_input=True`，命令行加 `--allow-user-input`，以识别 App 保存的首条用户输入。`send` 的任务按默认设置核对 App 的消息收件记录。

- **精确目标**：`get`、`send`、`wait`、`read`、`last`、`rename`、`archive`、`update`、`delete` 传入完整 UUID 时直接通过 `GetConversation` 核对；传入至少 4 个字符的不完整前缀时执行列表扫描，若匹配到 0 个返回 `target-not-found`，匹配到多个返回 `ambiguous-target`，若 `next_page_token` 非空（扫描未完成）则一律拒绝判唯并返回 `incomplete-prefix-scan`，绝不自动猜测。
- **先验后发**：`agentapi send-message` 在某些不存在的会话编号上可能仍退出 0，因此 Sidecar 会在调用 `agentapi send-message` 前先向 `ConversationService/GetConversation` 确认目标存在。
- **防重发与不确定投递**：`send` 在发送前记录 `baseline`（`last_step_index`、`total_steps`、`update_time`、`run_state`）。返回字段 `sent` 为 `True` 表示 `agentapi` 退出 0，`False` 表示未发起或明确失败，`None` 且 `uncertain=True` 表示写入套接字后超时或断连、投递结果未知。超时、断连或取消后不要自动重发，应先用 `read`/`last` 核对同一 `conversation_id` 的转录变化。
- **DSH 跨宿主做完通知回调**：`dsh-use` 在 `send` / `new` / `chat` 中支持 `--notify agy:<会话编号或唯一前缀>`（及 Antigravity 终端里的 `--notify self`）。DSH 发送前先调用 `agy-use get --active-only --no-metadata` 核对目标存在、未归档且已开始首轮对话（`total_steps > 0`），待目标达到 `wait --settled` 终态（或等回答 `waiting-input`）后由 `DoneWatcher` 调用 `agy-use send --wait-receipt`（不传 `--title`）只按 `bridge.sock` 严格确认收件一次；通知正文仅含最小去敏元数据（目标任务编号、明确状态、监听 watch ID），不含标题、路径、回复、提问或命令细节；若仅 `sent=true` 而未确认到收件步骤或出现 `sent=null`/`uncertain=true`/超时，则持久化标为 `unconfirmed`（已提交，收件未确认），绝不标 `delivered` 也不重发。
- **严格收件与完成判定**：`send(..., wait_receipt=True)` / `wait(..., expected_prompt=..., receipt_only=True)` 仅以有效的整型 `since_step >= -1` 作为发送边界（`send` 若发现发送前非空转录缺少合法基准步号则直接报 `invalid-baseline` 且 `sent=False`；`receipt_only=True` 必须显式传入 `since_step >= -1`），核对 `since_step` 之后在目标 `conversation_id` 转录中此刻唯一出现的匹配收件步骤（返回最小去敏回执：`conversation_id`、`sent`、`status`、`receipt_confirmed`、`since_step`、`receipt_step_index` 与必要的 `error_code`/`error`/`timed_out`/`cancelled`/`matching_receipt_steps`/`run_state`/`update_time`/`last_step_index`，不返回 `events`、`conversation`、`baseline` 或 `agentapi` 输出；`send` 空转录基线 `since_step=-1` 且成功时严格满足 `receipt_step_index > since_step`），不等待模型结束回复也不依赖回复关键词；该通用接口仅承诺观察到基线后此刻唯一的同文收件，不声称识别另一发送者后来发送的相同正文。`send(..., wait=True)`（或未设 `receipt_only` 的 `wait`）只有在目标会话回到 `RUN_STATE_IDLE`、在 `since_step` 之后唯一出现包含本次正文的 App 收件步骤、且其后（下一条输入之前）存在非空的最终 `PLANNER_RESPONSE`（不含 `tool_calls`）时才判成功。中途工具调用、其他无关输入、旧轮结束、单独返回空闲、无最终答复（`no-final-response`）、空回复（`empty-response`）以及同正文并发重复收件（`ambiguous-reply`）均不判成功，并保留回执绝不重发。若 `transcript.jsonl` 步骤含 `truncated_fields`，客户端自动读取 `transcript_full.jsonl`；在完整列表覆盖全部候选步骤并解除截断前绝不确认。

- **基线与正文不可拆开**：`since_step` 是发送前基线，不是后来观测到的 `receipt_step_index`；精确续等必须满足 `receipt_step_index > since_step`，并同时传原回执正文作为 `expected_prompt`。把收件步号本身作为带正文的 `since_step` 会把该收件排除在严格后窗口之外；省略正文再尝试相邻步号只会得到保守的步号窗口结果，不能用来判定某张工单的最终归属，也不能把其 `unanswered` 当成原单无答复的证明。精确收件后遇到 `sender=system` 且 `MESSAGE_PRIORITY_LOW` 的相邻消息时，现有可信结构不能区分普通通知与合法低优工作提醒，先在边界截断并沿用原段终态判定；边界前没有明确完成或其他确定终态时才返回 `status=ambiguous` / `error_code=ambiguous-reply` 和 `ambiguous_step_index`，不采用后续答复；请查原对话并逐单核实产物。
- **没有最终答复时**：`status=unanswered` / `error_code=no-final-response` 表示空闲复查后或下一条输入已划界，仍未观察到本轮最终回复。`receipt_confirmed=true` 表示这一轮已收件。非仅收件模式下的 `wait` 与 `read` 现返回纯非内容结构化字段 `diagnosis`（仅含分类枚举、步号范围、工具名与计数，**绝不回显原始 `error` 文本、账号、路径、提示或参数**，也不会把普通正文文本栽成断连）：按本轮步骤时序的**最后一个可归属终态**与实时 `run_state` 判定（如阶段性回复后紧接取消/报错不判为 `completed`、报错后用户取消固定判为 `user_cancelled`、工具报错后重试并完成以最后的 `completed` 为准；任何用户取消 `cancelling` / `user_cancelled` 均严禁自动续接）。`read` 在分页仅见局部窗口（`has_more=true`、末步未达 `last_step_index` 或 `from_step` 漏掉本轮起点）时会标明 `observation_scope`、`window_complete=false` 与 `observed_step_range`，绝不宣称完整一轮已结束（归为 `partial_window` / `read_full_turn_before_acting`）。任何已发送请求均不提供自动重发建议，改由 `next_action` 与 `can_continue_explicitly` 明确下一步：`completed` 对应 `do_not_resend_completed_turn`（`can_continue_explicitly=false`）；`still_running` 对应 `wait_in_same_conversation_do_not_resend`；`cancelling` / `user_cancelled` 分别对应 `wait_for_cancel_then_confirm_with_user` / `do_not_auto_continue_user_cancelled`（`can_continue_explicitly=false`）；一旦 `tool_calls_observed > 0` 或 `unsettled_tool_calls=true`，固定返回 `inspect_side_effects_before_explicit_follow_up`（`can_continue_explicitly=false`）；仅当完整轮次且 `RUN_STATE_IDLE`、`transport_error`、`0` 工具调用时，`can_continue_explicitly=true`（`continue_explicitly_without_repeating_prompt`）。若只看到空闲和收件，等待会继续到本地期限，并以 `status=timeout` 保留已确认的收件与 `diagnosis`。`status=cancelled` / `cancellation_scope=wait` 表示本地等待被中断。用原会话编号、原始 `since_step` 和正文继续只读核对，禁止自动重发。旧版 `cancelled-without-response` 也按结果未知处理。

### Waiting without a final reply

For a later exact-turn check, `since_step` is the pre-send baseline, not the observed receipt step; the matching receipt must be strictly later. Pass the original prompt as `expected_prompt` as well. Trying adjacent baselines without that prompt is not an attribution protocol, and an unanchored `unanswered` does not prove that the original request had no final reply. After an exact receipt, an adjacent `sender=system` / `MESSAGE_PRIORITY_LOW` message closes the attributable segment. Preserve a completed or other definite outcome before that boundary; return `ambiguous-reply` only when no such outcome exists, never claim the later reply, and inspect the original conversation and per-task artifacts.

`status=unanswered` with `receipt_confirmed=true` means the App received the message. The wait observed no final reply for that turn after rechecking idle or reaching the next input. Non-receipt `wait` and `read` responses attach a non-content `diagnosis` object (containing only enum classifications, step ranges, tool names, and counts — **never raw `error` strings, accounts, paths, prompts, or tool args**, and never classifying ordinary message content as a transport drop). Classification tracks the **latest attributable outcome in chronological step order** alongside live `run_state`: an intermediate reply followed by cancellation/error never reports `completed`, an error followed by cancellation stays `user_cancelled` (never auto-continued), and an earlier tool error followed by recovery and a final reply resolves to `completed`. When paginated `read` sees only a partial window (`has_more=true`, truncated tail, or `from_step > 0` missing turn start), `diagnosis` records `observation_scope`, `window_complete=false`, and `observed_step_range`, never declaring the full turn complete (`partial_window` / `read_full_turn_before_acting`). No sent prompt ever receives an auto-resend flag; `next_action` and `can_continue_explicitly` guide the caller, setting `can_continue_explicitly=true` (`continue_explicitly_without_repeating_prompt`) only for a full-turn `RUN_STATE_IDLE` + `transport_error` with zero tool calls. If the wait only sees a receipt, idle state, and optional startup notices, it keeps waiting for the local deadline. `status=timeout` preserves the confirmed receipt and `diagnosis`, and a reply may still arrive. `status=cancelled` with `cancellation_scope=wait` identifies explicit cancellation of a local full wait. Treat the legacy `cancelled-without-response` code as an unknown outcome too. Read the original conversation or wait again with the original `since_step` and prompt. Do not resend. Receipt-only callers still receive the same compact receipt without `diagnosis`.

### 退出码

- `0`：成功（`ok: true`）。
- `2`：参数校验失败、`ValueError`/`OSError`、`invalid-argument`、`target-not-found`、`ambiguous-target`、`incomplete-prefix-scan` 或 `conversation-archived`。
- `69`：`sidecar-unavailable` 或 `ls-unreachable`（Sidecar 未运行或宿主语言服务不可达）。
- `124`：本地等待超时（`timed_out: true`）。
- `130`：键盘中断或任务取消（已取得的取消回执保留在 `cancelled.receipt` 并输出到 stdout）。
- `1`：其他运行时错误。
