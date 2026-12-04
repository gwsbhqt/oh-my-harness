中文 | [English](README.en.md)

# dsh-compaction-bound

[← 返回首页](../README.md) · [设计取舍：三代压缩方案](../docs/design/three-generations-of-compaction.md)

> 当对话增长到数千轮，无界的用户原话附录会膨胀到 362 万字符；写摘要时把整段超窗对话直接重放给模型，会触发 `CONTEXT_WINDOW_EXCEEDED`。`dsh-compaction-bound` 给压缩后的近期保留量、模型摘要与用户原话附录全部封顶，并在请求超窗时自动压窗重发。

插件扩展 DSH 官方基础压缩引擎（`@deepseek-ai/dsh-compaction-basic`），不改动宿主触发压缩的全局开关逻辑、模型注册窗口或回复上限，而在以下三处收口。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/compaction-curve-dark.svg">
  <img alt="10 到 10,000 条用户消息下，无界附录与有界附录的字符数对比曲线" src="../docs/assets/compaction-curve-light.svg">
</picture>

## 解决什么问题

1. **压缩后仍保留过多近期原文**：宿主的按比例保留策略在大窗口模型下随上下文水涨船高。`retainTokens`（默认 `12000`）只对未显式设置 `retainTokens` / `retainRatio` 的预设补上固定近期保留量，显式配置始终优先；同时支持可选 `thresholdRatio`、`headroomTokens` 及按模型匹配的 `modelPolicies`（例如为 1M 窗口模型设 `thresholdRatio: 0.5`，瞄准 ~500k 触发压缩以保住前缀缓存）。
2. **多轮压缩摘要滚雪球**：识别到压缩请求时，插件把最后一条压缩指令改写成分栏限长、在旧 `<compacted-summary>` 上增量合并的指令，由 `summaryChars`（默认 `12000`）控制模型手写部分的总字数。超长时最多请求模型缩短一次，且仅当缩短稿不超限、保留全部七个栏目顺序并**原封不动保留 `Active User Requirements`** 时才替换，否则保留原稿并记为 `over-kept`。
3. **模型转述丢需求、原话无限长**：用户亲手发过的消息不交给模型转述或挑选，而是由插件直接提取并附在独立块 `<user-messages format="json-lines-v2">` 中，排除非文本附件、通知、工具结果与助手回复：
   - 最新原文在 `userMessageChars`（默认 `8000`）内逐字保留为 `{"turn","time","text"}`；
   - 更早消息在 `userIndexChars`（默认 `2000`）内降为轮次索引 `{"turn","time","chars","head"}`；
   - 最早条目超出索引预算时合并为轮次范围 `{"turns":[from,to],"count"}`。原文仍留在会话日志中，可选通过 `historyReaderHint`（支持 `{sessionId}` 占位符）指明宿主提供的实际历史读取工具。

在 `benchmarks/results.json` 的合成对照中，10 到 10,000 条用户消息下无界附录从 `1,132` 涨到 `3,619,298` UTF-16 字符，而 `dsh-compaction-bound` 的附录稳定在 `~10.6K` 字符（`~2,650` 估算 token）。

## 写摘要请求超窗时的自动压窗（`fitWindow`）

当会话已经长过模型登记的上下文窗口时，宿主会把整段待压缩对话重放给模型去写摘要，导致摘要请求本身被服务商拒收或被 pi-ai 判为 `CONTEXT_WINDOW_EXCEEDED`。

开启 `fitWindow: true`（默认）后，插件遇到 `CONTEXT_WINDOW_EXCEEDED` 会丢弃该次失败结果并压窗重发，最多两次：

1. 先把最早出现的长工具结果截断成首尾片段；
2. 仍放不下时从最早处移除消息，切口只落在用户消息之前，绝不拆开一次工具调用与它的结果；
3. 始终保留系统提示、上一份检查点与最后那条压缩指令，并告知模型前面省略了几条；
4. 按失败回报的输入 token（无回报时砍半）计算目标大小，并按模型记录「字符数 / token」比例，后续同模型超窗写摘要请求在发出前直接预压。

> [!NOTE]
> `fitWindow` 只改写发往摘要模型的那次请求，不修改会话记录，被省略轮次的用户原话依然会逐字或索引附在检查点后。由于模型只看到送过去的那段上下文，被省略的早期细节可能在手写摘要里丢失。

## 运行要求与安装

- **环境**：Node.js `^22.19.0 || >=24.0.0`，pnpm。
- **宿主服务**：DSH 提供模式注册表（`agentPresets`）、LLM 运行时（`llm`）、会话查询（`sessionQuery`）及 `@deepseek-ai/dsh-compaction-basic`（devDependencies 面向 `0.2.2-rc.5`）。

保留仓库并列的 `tooling/` 目录，在插件目录构建并验证：

```sh
cd dsh-compaction-bound
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中合入链接依赖与 bundle：

```json
{
  "dependencies": {
    "dsh-compaction-bound": "link:../../path/to/oh-my-harness/dsh-compaction-bound"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-compaction-bound"]
    }
  }
}
```

用 DSH 所配的 pnpm 安装 profile 依赖并重启 DSH。bundle 已注册 `id: compaction-bound`，不要重复添加。

## 配置

在 profile 补丁中覆盖 `compaction-bound`：

```yaml
- id: compaction-bound
  config:
    retainTokens: 12000
    boundSummary: true
    summaryChars: 12000
    userMessageChars: 8000
    userIndexChars: 2000
    historyReaderHint: ''
    fitWindow: true
```

| 选项 | 默认值 | 生效方式 | 说明 |
|---|---|---|---|
| `retainTokens` | `12000` | 重挂预设 | 基础压缩默认保留的近期估算 token（按宿主 4 字符/token 口径，最小 `1000`）。修改后新会话和重启恢复的会话使用新一代预设。 |
| `thresholdRatio` | 未设置 | 重挂预设 | 可选，转发给基础压缩的触发窗口比例（`0.1–0.95`）；未设置沿用宿主默认。 |
| `headroomTokens` | 未设置 | 重挂预设 | 可选，转发给基础压缩的触发预留 token（`>= 1`）；未设置沿用宿主默认。 |
| `modelPolicies` | `[]` | 重挂预设 | 按 `provider` + `model` 精确覆盖 `thresholdRatio`、`headroomTokens`、`retainTokens`。 |
| `boundSummary` | `true` | 即时 | 改写可识别的压缩指令并附加用户原话附录；设为 `false` 恢复宿主原摘要流程（不撤掉保留量调整）。 |
| `summaryChars` | `12000` | 即时 | 模型手写摘要的目标字符上限（最小 `2000`，不含附录）。 |
| `userMessageChars` | `8000` | 即时 | 附录中逐字用户原文的序列化行预算（最小 `1000`）。 |
| `userIndexChars` | `2000` | 即时 | 附录中更早消息轮次索引的序列化行预算（最小 `300`）。 |
| `historyReaderHint` | `""` | 即时 | 可选的历史读取工具提示模板，字面替换 `{sessionId}`；填写提示不会安装或验证读取工具。 |
| `fitWindow` | `true` | 即时 | 写摘要请求超出模型窗口时压窗重发（最多两次），与 `boundSummary` 互不影响。 |

如需完全停用，在 `id: compaction-bound` 上设 `disabled: true`。若宿主注册表结构或压缩指令前缀变化，插件会在日志发出警告并保留宿主原行为。

## 状态诊断（`status.json`）

插件持续将挂载状态与最近 `20` 次压缩报告写入 `$DSH_HOME/plugins/compaction-bound/status.json`：

- `mounted`：各预设实际生效的 `retainTokens` 与策略值；
- `history` / `lastSummary`：每次摘要的结果状态（`within`、`condensed`、`over-kept`、`failed`）及附录统计；
- `fit`（触发压窗时附带）：登记窗口、输入预算、溢出次数、目标估算依据（`reported-usage`、`learned-ratio`、`halve`、`estimate`）、截断的工具结果数、移除消息数与最终结果。

## 开发与验证

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# 或一次跑全套：
pnpm run check
```

测试覆盖预设保留量、指令改写、附录预算与来源过滤、旧检查点兼容性、缩短校验、取消、状态持久化，以及使用真实 DSH 会话存储与官方压缩引擎的连续压缩和超窗压窗链路。

## 许可

MIT。见 [LICENSE](LICENSE)。
