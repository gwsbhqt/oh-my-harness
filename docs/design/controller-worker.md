中文 | [English](controller-worker.en.md)

# 主控与长工：用回执、稳态判定和事件唤醒替代盲等

长任务拆成“主控 + 长工”两个可见的 DSH 会话时，最常见的翻车不是模型写不出代码，而是控制循环里的三个状态错觉：

1. **超时重发导致重复副作用**：派活成功、本地 `wait` 超时，调用方误以为“没发出去”而再派一次，结果长工把同一段迁移脚本跑了两遍。
2. **把单轮结束当成任务完成**：一轮返回 `completed`，但后台编译进程还在跑、子代理还在排队，或者长工只是用完了 10 轮分段上限停下等人验收。
3. **靠模型轮询“还在吗”烧光上下文**：主控每两分钟被唤醒一次输出“继续等待”，无关历史不断滚雪球，真到验收时已经记不清当初定的红线。

[`dsh-use`](../../archive/dsh-use/README.md) 与 [`dsh-supervise`](../../archive/dsh-use/skills/dsh-supervise/SKILL.md) 并没有在 DSH 之外再造一套多 Agent 引擎，而是把 DSH 已有的会话、持久目标和后台任务状态接成一条可核对的闭环：**派发拿回执 → 事件等稳态 → 看守查异常 → 独立证据验收**。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/controller-worker-dark.svg">
  <img alt="主控派发、回执边界、非阻塞唤醒与独立验收流程" src="../assets/controller-worker-light.svg">
</picture>

## 为什么简单“发消息 + `sleep` 轮询”会失效

把协同逻辑硬塞进普通脚本或模型提示词，很快会在边界条件上失真：

- **没有 `since` 序号就无法安全恢复**：发送接口和等待接口分离时，一旦等待断连或超时，没有起始转录序号就分不清“消息没送到”还是“对方已经在干活”。
- **只看最后一轮状态会误判完成**：DSH 的持久目标有独立于单轮状态的阶段（active / armed / paused）。目标处于活跃但未允许自动继续时，会话不会再跑下一轮；反过来，后台作业结束到宿主排入下一事件之间也存在毫秒级间隙。
- **靠文本匹配“做完了”极易误报**：长工在总结阶段提到“已完成第一步”就会骗过关键词扫描。

## 核心架构：回执、稳态、持久化观察与结构化看守

### 1. 派活前先交付自包含任务书

长工看不到主控的早期对话。[任务书模板](../../archive/dsh-use/skills/dsh-supervise/references/brief-template.md)强制写清终态定义、检查清单、验证命令、禁止触碰的资源边界以及需要主控拍板的里程碑。主控把日常执行交给快档模型并保持自身会话精简；等长工期间主控暂停自己的持久目标，避免空转消耗轮次。

### 2. 发送回执锁定观察起点

每次派发返回三个关键字段：`requestId`、`sessionId` 与转录起始序号 `since`。如果同时登记了完成通知，回执还会带上通知观察 ID。

```text
派发成功 -> 返回 { requestId, sessionId, since, watchId }
后续等待超时 / 断连 -> 绝不重发任务！查询原 sessionId 并从保存的 since 续等
登记通知失败 -> 回执仍保留发送结果与通知错误；改用 wait --settled 跟进
```

[`dsh_use` Python 异步包装](../../archive/dsh-use/skills/dsh-use/src/dsh_use/__init__.py) 原样保留 CLI 的 JSON、退出码与标准错误；取消本地等待不会自动撤回远端 DSH 会话。

### 3. `wait --settled`：比“本轮结束”更深的稳态判定

[`service.ts`](../../archive/dsh-use/src/service.ts) 中的完成检查不会在单轮结束时立刻放行，而是逐项核对：

| 检查项 | 判定规则 |
| --- | --- |
| **转录序号与终态** | 保存的 `since` 之后确有新结束轮次，且末轮非失败/中止 |
| **活跃执行实体** | 无运行中或排队中的下级 Agent、无活跃后台任务、无待生效重启 |
| **目标自动续跑状态** | 目标不能同时处于“活跃且已武装自动继续（active + armed）” |
| **稳定防抖窗口** | 所有阻塞清除后默认再稳定保持 **3 秒**，覆盖后台结束到宿主入队的间隙 |

如果所需宿主状态不可读，命令直接报错 `unsupported`，而不是猜测任务已经完成。

### 4. 事件驱动唤醒与看守分工

协同过程把“代码轮询”和“模型唤醒”彻底拆开：

- **持久化完成观察 ([`done-watch.ts`](../../archive/dsh-use/src/done-watch.ts))**：订阅宿主状态事件并辅以 5 秒兜底检查，复用了 `wait --settled` 的稳态判定。同一长工与接收者的重复登记会自动合并；问题提醒按标识去重，不会每次检查反复刷屏。进程重启时，待完成观察恢复运行；但重启前正处于 `delivering`（投递中）的记录会被标为失败而不再盲目重投——因为进程无法确定对方是否已经收到。
- **独立看守程序 ([`watchdog.py`](../../archive/dsh-use/skills/dsh-supervise/scripts/watchdog.py))**：每 **120 秒**读取结构化状态、目标阶段、任务归属与转录序号（停滞阈值 **30 分钟**，断连告警阈值 **15 分钟**）。只有在“序号停滞且仍有忙碌条件”或“连续断连超时”时才唤醒主控，正常进展安静写入上下文，不浪费主控模型步数。

本地无需启动真实长工即可验证看守的状态机逻辑：

```sh
python3 -I dsh-use/skills/dsh-supervise/scripts/test_watchdog.py
```

## 边界与取舍

- **Worktree 隔离文件，不隔离外部身份**：独立 Git worktree 能防止两个长工改乱同一份源码，但它们依然共享同一台机器上的凭据、浏览器登录态和桌面焦点，必须在任务书里明确资源边界。
- **宁可报告“投递不确定”，不做盲目重发**：`done-watch` 在进程崩溃于 `delivering` 时选择标为失败，用有限重试换取不制造重复唤醒；这是一种面向副作用安全的取舍，而不是“恰好一次”消息中间件。
- **序号前进不等于业务前进**：长工陷入无效试错循环时，转录序号依然在增长。`watchdog.py` 只能发现静默和断连，最终验收必须由主控比对目标清单、测试输出与实际文件改动。

## 参考实现与测试

- 插件与技能入口：[dsh-use 说明](../../archive/dsh-use/README.md) · [dsh-supervise 技能](../../archive/dsh-use/skills/dsh-supervise/SKILL.md) · [任务书模板](../../archive/dsh-use/skills/dsh-supervise/references/brief-template.md)
- 核心实现：[网关适配](../../archive/dsh-use/src/gateway.ts) · [稳态判定](../../archive/dsh-use/src/service.ts) · [持久化完成观察](../../archive/dsh-use/src/done-watch.ts) · [结构化看守](../../archive/dsh-use/skills/dsh-supervise/scripts/watchdog.py)
- 单元测试：[完成观察测试](../../archive/dsh-use/test/done-watch.test.ts) · [看守状态机测试](../../archive/dsh-use/skills/dsh-supervise/scripts/test_watchdog.py)
