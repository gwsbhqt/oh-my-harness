中文 | [English](README.en.md)

# 基准测试与实测数据

`oh-my-harness` 在两类场景下做量化对比：跨 **DeepSeek Harness (DSH)** 与 **Antigravity (AGY)** 的 48 轮长程状态工作流实测，以及可本地离线复现的数据局域性与上下文压缩微基准。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/benchmark-impact-dark.svg">
  <img alt="oh-my-harness 四项核心指标对比：DSH 48 轮、AGY 48 轮、10K 行数据局域性与 10K 消息有界压缩" src="../docs/assets/benchmark-impact-light.svg">
</picture>

## 核心结论

| 测评维度 | 基线 / 对照 | `oh-my-harness` | 变化幅度 | 数据来源 |
| --- | ---: | ---: | ---: | --- |
| **DSH 48 轮交付通过率** (`round-002`) | 42/48 (87.5%) | **48/48 (100%)** | +6 轮（费用对账 11→16） | [DSH 重跑实测](python-repl/results/round-002/README.md) |
| **DSH 48 轮输出 Token** (`round-002`) | 158,453 | **108,834** | **-31.3%** | [DSH 重跑数据](python-repl/results/round-002/records.json) |
| **DSH 48 轮输入 Token（含缓存读）** | 24,522,838 | **21,081,778** | **-14.0%** | [DSH 重跑数据](python-repl/results/round-002/records.json) |
| **AGY 48 轮顶层工具调用** (`round-005`) | 273 次 | **120 次** | **-56.0%**（通过率同为 48/48） | [AGY round-005 实测](python-repl/results/round-005/README.md) |
| **AGY 48 轮模型步数 / 缓存输入** | 236 步 · 18.0M | **168 步 · 7.98M** | **-28.8% · -55.6%** | [round-005 数据](python-repl/results/round-005/records.json) |
| **AGY 48 轮工具错误 / 耗时** | 8 次 · 1,175.0s | **0 次 · 906.0s** | **-100% · -22.9%**（较首轮 **-45.1%**） | [round-005 数据](python-repl/results/round-005/records.json) |
| **10,000 行日志返回文本量** | 494,025 估算 token | **87 估算 token** | **-99.98%** | [results.json](results.json) |
| **10,000 条消息压缩附录长度** | 3,619,298 字符 | **10,645 字符** | 恒定上界（~2,662 估算 token） | [results.json](results.json) |

---

## 1. 48 轮长程状态工作流实测

三项合成工作流各包含 16 轮连续委托（共 48 轮），覆盖跨轮状态复用、进程重启恢复、迟到数据修正与最终产物交付：

- **A · 发布故障复盘**：4 台机器、48 份小时日志、12 万条事件，校验时钟漂移、重投去重与回滚名单。
- **B · 多仓插件升级与回退**：4 个合成仓库、48 个包与 6 套配置，完成升级、部分回退与跨进程测试验证。
- **C · 用量与费用对账**：5 万条请求尝试，按缓存合同、调价、退款与迟到回执核对月度账单。

### DSH 48 轮对比（DeepSeek V4.1 Flash · `round-002`）

| 指标 | DSH 标准模式 | DSH Python REPL | 差值 |
| --- | ---: | ---: | ---: |
| **正式交付通过** | 42/48（A 16 · B 15 · C 11） | **48/48（A 16 · B 16 · C 16）** | **+6 轮** |
| **首答即合规通过** | 1/48 | **29/48** | **+28 轮** |
| **触发格式补交** | 46 次 | **19 次** | -27 次 |
| **模型请求数** | 374 | **357** | -4.5% |
| **顶层工具调用** | 296 | **291** | -1.7% |
| **工具错误（均在当轮恢复）** | 1 | 8 | +7 |
| **输入 Token（含缓存读取）** | 24,522,838 | **21,081,778** | **-14.0%** |
| **输出 Token** | 158,453 | **108,834** | **-31.3%** |
| **三项累计耗时（秒）** | 1,337.4 | 1,493.4 | +11.7% |

> **关键发现**：当工作流跨越多轮状态与复杂对账逻辑（如 C 题），标准模式因反复用自然语言或一次性脚本重算而丢掉边缘条件（C 题仅 11/16）；持久 Python 工作区把中间表和校验函数留在内核变量中，拿到 48/48 全通过，同时减少 31.3% 的输出生成量。

### AGY 48 轮对比（Gemini 4 Hydrogen High · `round-005`，提交 `d3e2068`）

| 指标 | AGY 标准模式 | AGY Python REPL | 差值 |
| --- | ---: | ---: | ---: |
| **正式交付通过** | 48/48 | **48/48** | 持平 |
| **模型步数** | 236 | **168** | **-28.8%** |
| **顶层工具调用** | 273 | **120** | **-56.0%** |
| **工具错误次数** | 8 | **0** | **-100%** |
| **新输入 Token** | 763,936 | **521,725** | **-31.7%** |
| **缓存读取 Token** | 17,976,829 | **7,983,989** | **-55.6%** |
| **输出 Token** | 173,261 | **121,818** | **-29.7%** |
| **三项累计耗时（秒）** | 1,175.0 | **906.0** | **-22.9%**（较首轮 `1,651.0s` **-45.1%**） |

深入查看：[题本与评分器说明](python-repl/README.md) · [测评汇总与离线交互看板](python-repl/results/README.md) · [AGY round-005](python-repl/results/round-005/README.md) · [DSH round-002](python-repl/results/round-002/README.md) · [AGY/DSH round-001](python-repl/results/round-001/README.md) · [DSH 交卷修复验收](python-repl/results/dsh-format-repair/README.md) · [提交迭代记录](python-repl/iterations/README.md)

---

## 2. 可离线复现的确定性微基准

需要 Python 3.10+ 与 Node.js 22.18+（原生剥离 TypeScript 类型），无需 API 密钥或网络请求：

```sh
python3 benchmarks/run.py --output benchmarks/results.json   # 生成并写入结果
python3 benchmarks/run.py --check benchmarks/results.json    # 校验源码哈希与全部断言
```

### 数据局域性：10,000 行日志过滤

对比“把整份合成 JSONL 日志直接吐回对话”与“在 Python 变量中解析后仅返回分组统计与 3 条样本”：

| 方案 | 返回 UTF-16 码元 | UTF-8 字节 | 估算 Token (`ceil(UTF-16/4)`) |
| --- | ---: | ---: | ---: |
| 返回整份 JSONL 日志 | 1,976,098 | 1,976,098 | 494,025 |
| Python 本地计算后返回摘要 | **345** | **345** | **87 (-99.98%)** |

可通过 `--export-log` 与 `--export-conclusion` 导出同一份合成样本与规范答案。

### 有界上下文压缩：`dsh-compaction-bound` 附录体积

[compaction-budget.mjs](compaction-budget.mjs) 直接导入生产实现 [summary.ts](../archive/dsh-compaction-bound/src/summary.ts) 的 `boundItems`、`itemLine`、`attachmentText` 与 `parseAttachment`，验证默认预算（`retainTokens=12000`、`summaryChars=12000`、`userMessageChars=8000`、`userIndexChars=2000`）下随消息数增长的附录体积：

| 样例场景 | 用户消息数 | 无界逐字附录 (UTF-16) | 有界压缩附录 (UTF-16) | 估算 Token | 完整条目 / 索引 / 合并范围 |
| --- | ---: | ---: | ---: | ---: | --- |
| `short` | 10 | 1,132 | **1,132** | 283 | 10 / 0 / 0 |
| `medium` | 100 | 36,394 | **10,636** | 2,659 | 22 / 23 / 55 |
| `long` | 1,000 | 361,296 | **10,598** | 2,650 | 22 / 22 / 956 |
| `extended` | 10,000 | 3,619,298 | **10,645** | 2,662 | 22 / 22 / 9,956 |
| `oversize-message` | 1 | 16,444 | **816** | 204 | 0 / 1 / 0 |
| `escaped-unicode` | 200 | 75,094 | **10,574** | 2,644 | 21 / 22 / 157 |

---

## 方法论与边界说明

- **为什么 REPL 耗时更长但 Token 更少**：Python 内核启动、进程间通信与快照序列化会拉长单轮等待时间（DSH +11.7%，AGY +40.5%）；而模型把多步读取、关联与校验合并进单个代码格，显著压低了交互步数与重复读入历史上下文的开销。
- **双端 Token 口径差异**：DSH 上游报出的 `input_tokens` 已包含 `cache_read_tokens`；AGY 则分别报告新输入 `input_tokens` 与 `cache_read_tokens`。本文各表均按宿主原始口径列示，不强行换算为统一账单。
- **DSH 首轮归档与重跑**：`round-001` 中 DSH 题面与宿主指令存在交卷格式冲突（94/96 轮在 JSON 外夹带文字说明），保留为历史归档；`round-002` 在统一启用格式检查钩子后同条件完整重跑，作为当前 DSH 基准。
- **离线微基准口径**：数据局域性与压缩附录的估算 token 使用固定启发式 `ceil(UTF-16 code units / 4)`，不包含系统提示词、工具 schema、模型推理与图片输入；微基准度量的是协议与数据流边界的文本量特性，而非通用任务下的固定压缩比。
- **样本量**：长程工作流各模式每项均为单种子（`234942809`）完整 16 轮连续观测；确定性趋势检验需在相同题包下跨多种子配对展开。

## 相关设计文档

- [数据留在本地](../docs/design/python-data-locality.md) — 为什么持久 Python 内核能把中间结果留在变量中。
- [三代上下文压缩](../docs/design/three-generations-of-compaction.md) — 从协议接管退回两处有界扩展的演进过程。
- [输出防护与预览边界](../docs/design/output-guard.md) — 展示预算、模型失控防护与事件流契约的边界划分。
