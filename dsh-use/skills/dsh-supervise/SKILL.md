---
name: dsh-supervise
description: "在 DSH 里让额度少的高级模型当主控、额度多的便宜模型（快档）当长工，两个完整会话协作完成长程任务：主控探索、定方向、写任务书、验收纠偏，长工带自己的目标连续干活；主控只在长工停下、主动汇报或卡死时被叫醒，不定时巡检。用户说「交给 flash 干」「派给长工」「你来盯着」「监督某个会话长程迭代」「省高级模型额度」时使用。"
---

# dsh-supervise

主控（高级模型短会话）定方向、写任务书并亲自验收；长工（快档完整会话）带独立目标连续干活。主控等长工时暂停自身目标，只靠事件唤醒，不定时巡检。

所有控制走 `dsh-use`（有 Python 技能内核时直接调 `skills.dsh_use` 同名下划线函数，不要用 shell 或 `json.dumps` 拼中文消息；否则走 CLI `--json`）。主控会话编号在 `DSH_SESSION_ID`。

## 适用边界与跨机

- **适合**：步骤多、耗时长、能用命令/截图/文件客观测验的任务；**不适合**：一两轮搞定或每步都需要设计判断的疑难排查。
- **跨机派工**：发给远端长工的所有命令加 `-H <机器>`（Python `host=`），`--notify self` 照写（由本机后台观察进程盯远端）；长工汇报加 `-H <主控所在机器>`；兜底检查加 `--host <机器>`。

## 两个目标与三种唤醒

| 角色 | 目标与暂停 | 轮数与完成 |
|---|---|---|
| **主控** | 写总目标与终态；等长工时 `update_goal` pause（`blocked_reason` 写「等长工：…」） | 主控亲自核验全部产物后再 `resume` → `complete` |
| **长工** | 写当前段目标；等主控/用户时**必须 pause**（否则空转） | 默认每段 10 轮（到 `round-limit` 停下续段），自查过后再收口 |

唤醒主控的三种事件（只按状态字段判断，不猜长工文本；醒来先查 `dsh-use goal`）：
1. **长工停下**：所有 `send`/`new` 带 `--notify self`（同长工只留一条监听；真做完与提问分别提醒）。
2. **长工主动汇报**：仅限 **★ 项做完、任务书有错/做不到、需要用户**时调 `dsh-use notice <主控> '内容' --summary '摘要'`；其余进度/回执加 `--quiet`（入上下文不唤醒）。
3. **兜底监控**：`scripts/watchdog.py` 仅在卡死（默认 30 分钟）、断线开始/超时（15 分钟）/恢复或脚本出错时发 `notice`。

## 五步工作流

### 0. 保持短主控与阶段交接

若当前会话超过 ~10 轮或已有大量无关上下文，先完成第 1 步定方向，再按 [阶段交接与分叉](references/handoff.md) 写好交接内容新开短主控：

```bash
dsh-use new <工作区名> '你是这次任务的主控，照 dsh-supervise 流程做。<交接：Goal、Verified Decisions、Active File Paths、任务书路径或全文>' --tier normal --json
```

原会话告知用户去新主控会话跟进并收口（主控后续上下文过大时同样做阶段交接；需要派生并行支线时用 `dsh-use fork`）。

### 1–2. 探索与写任务书

主控只做定方向所需探索，按 [任务书模板](references/brief-template.md) 写入 `<项目>/docs/plan.md`（写清主控编号、段上限、验收命令和少量关键 ★ 项），不让长工重复探索。

### 3. 派单与挂兜底

长工用工作区名开启以归入同组（独立 worktree 建完再 `cwd`）；优先用 `skills.dsh_use` 直接传中文原文（CLI 须用 `shlex.quote` 或 heredoc，禁用 `json.dumps`）：

```python
sid = (await skills.dsh_use.new("<工作区名>", tier="fast"))["data"]["sessionId"]
await skills.dsh_use.cwd(sid, "<工作目录绝对路径>")
await skills.dsh_use.send(sid, task_brief_text, notify="self")
```

跨机器时每步加 `host=<机器>` 且不用 `chat`。确认回执含 `notify.watchId`（若有 `notify.error` 不重发，改 `wait(settled=True)`），再挂兜底监控（`<本技能绝对目录>` 按加载目录填写）：

```bash
dsh-use monitor "$DSH_SESSION_ID" --cwd <项目绝对路径> --label 'dsh-supervise 兜底检查' --quiet \
  --command "python3 -I '<本技能绝对目录>/scripts/watchdog.py' --lead $DSH_SESSION_ID --worker <长工编号>"
```

若长工开工轮被 DSH 重启打断而没建出目标，主控 `send` 一句「现在用 create_goal 建目标」即可，不作废重开。最后主控目标 pause，简要汇报用户并结束本轮。

### 4. 被叫醒处理

先查 `goal`、`status`、`git log/diff`，必要时再读 `last`：
- **全部完成**：主控亲自跑验收命令、看截图与产物后再收口；有错就 `send` 打回。
- **★ 项汇报**：只验该项，有问题 `send --now` 插话。
- **到段上限（`round-limit`）**：有推进就 `send` 让其把 `max_goal_rounds` 加 10 后 `resume`；原地打转则看 `last` 纠偏。
- **长工暂停/提问**：能解决直接答或指引 `resume`；需用户操作/拍板由主控统一转告用户（长工先记录并跳过做其他项）。
- **兜底告警/重启通知**：核对后按实际状态处理（卡死用 `send --interrupt`，断线恢复补查期间产物，重启看目标是否已恢复）。

每次发长工必带 `--notify self`，处理完恢复主控目标 pause。

### 5. 收尾

主控逐项核验全部目标与远程推送状态 → `dsh-use kill-jobs <监控编号>` → 确认长工目标 `complete` → 主控 `resume` 并 `complete` → 向用户简明汇报结果、亲自核验项及待办。
