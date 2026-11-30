# dsh-compaction-bound

收紧 DSH 自带压缩（`@deepseek-ai/dsh-compaction-basic`）：固定压缩后保留的近期原文量、限制模型摘要字数、把用户亲手发的原文附录接在摘要后，并在写摘要超窗时压窗重发。公开使用见 [README.md](README.md)。

## 关键约束（容易踩坑的硬规则）

- **为什么改模式注册表而非补丁层**：profile 补丁只能整份覆盖模式条目，会切断随 DSH 升级；因此通过包装模式注册表 `register` 在 `retain.ts` 原地补入 `retainTokens` 及可选的 `thresholdRatio`、`headroomTokens`、`modelPolicies`，未显式配置的行/机型才补，卸载时按 `WeakMap` 精确还原。这四项修改会重挂模式，其余选项均 `volatile` 即时生效。
- **`llm/stream` 钩子约定**：只替换 `purpose: "compaction"` 且末条消息以 `You are now acting as a compaction engine` 开头的压缩指令（保留前缀缓存）；若认不出宿主措辞或请求冻结，原样放行并打 warn，不同步附附录。模型报错、取消或达到回复上限时原样透传。
- **用户原话附录边界**：只收集 `source.kind === 'user'` 的文本块与既有 `compact-checkpoint` 块（`</compacted-summary>` 前恰好匹配附录格式的一块），不采纳提醒/通知/工具结果里的相似文本；按轮次从 `sessionQuery.observeSession` 取号（禁止用已弃用的 `eventAt`）。
- **字数上限与压窗重发**：`summaryChars` 只约束模型摘要正文，超限最多发一次独立压短请求（要求栏目不变且 `Active User Requirements` 逐字不变），未过核对则保留原稿并记 `over-kept`。`fitWindow` 捕获写摘要 `CONTEXT_WINDOW_EXCEEDED`（查 `llm.resolveModelInfo` 窗口）后截长工具结果并按用户消息边界删最早段重发（最多两次），不动原会话记录。
- **核对状态**：宿主日志不落盘，挂载值与最近 20 次摘要/压窗记录写入 `$DSH_HOME/plugins/compaction-bound/status.json`。

## 验证与开发

```bash
pnpm run check   # typecheck + build + 单测 + 真实 DSH 压缩引擎链测试（test/host-chain.test.ts）
```

`test/host-chain.test.ts` 与 `test/compaction-bound.test.ts` 直接校验安装的 `@deepseek-ai/dsh-compaction-basic` 指令前缀与 `frameSummary` 结构；宿主升级若改措辞测试会第一时间红。
