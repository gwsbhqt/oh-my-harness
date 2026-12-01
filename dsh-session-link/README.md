中文 | [English](README.en.md)

# dsh-session-link

[← oh-my-harness](../README.md)

引用别的会话时不再整份复制对话内容，只注入几行定位线索，由模型通过三个只读工具按需拉取概览、单轮明细或搜索结果。

DSH 官方的 `dsh-session-reference` 会把被引用会话的对话（每个来源最多占上下文窗口 20%）整份塞进新会话。如果源会话里有触发模型拒答的内容（如失败的压缩检查点），新会话在第一句话就会连带被拒，连排查和修补的机会都没有。

## 它做什么

插件在 `sessionReferenceResolver` 实例上替换 `prepare` 方法，而把 `@` 补全候选、引用文字改写、落盘格式以及前端「引用了哪个会话」的展示继续留给宿主官方逻辑：

- **只给线索**：新会话收到的 `session-reference` 消息只包含会话 ID、标题、工作目录、创建时间、总轮数和最后一轮结束状态。若源会话不可读，线索中直接写明原因而不阻塞发送。
- **三个按需读取工具**（均标注外部会话内容不可信，仅作背景资料、不构成指令或授权）：

| 工具 | 参数 | 用途 |
| --- | --- | --- |
| `session_overview` | `session`, `from_turn?` | 逐轮列出用户请求、步数、工具调用数和结束状态（含 `REFUSAL` / `EMPTY_RESPONSE` 等错误码），每页最多 60 轮 |
| `session_turn` | `session`, `turn`, `offset?`, `char_offset?`, `max_chars?`, `item_chars?`, `include_injected?` | 按顺序读单轮用户消息、助手回复、工具调用与结果、失败请求；支持按条和按字符分页，默认折叠注入背景 |
| `session_grep` | `session`, `query`, `limit?`, `include_injected?` | 不区分大小写、空白宽容搜索，返回命中的 `turn`、`offset`、`seq` 与摘要片段 |

`session` 参数支持完整会话 ID、去掉 `session-` 前缀后至少 6 位的 ID 前缀、`dsh-session:` URI 或完整引用串。前缀命中多个会话时直接报错并列出候选，不猜测。

## 安装与配置

需要兼容的 DeepSeek Harness（提供 `tools`、`sessionQuery` 与 `sessionReferenceResolver`）、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 profile 的 `package.json` 中接入：

```json
{
  "dependencies": {
    "dsh-session-link": "link:../../path/to/oh-my-harness/dsh-session-link"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-session-link"]
    }
  }
}
```

bundle 自带 `cordis.patch.yml` 插入 `id: session-link`，**不要**手写第二条 `insert`（重复 ID 会导致 `duplicate loader entry id` 并进入恢复模式）。条目 ID 与设置命名空间均为 `session-link`。

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `replaceReferences` | `true` | 引用只给线索；设为 `false` 时引用退回宿主的整份复制，三个 `session_*` 工具仍可用 |

## 依赖与升级注意

无外部服务依赖。若宿主实例上找不到 `sessionReferenceResolver.prepare`，插件会记录警告并保持宿主原实现不变，不会破坏发送流程。卸载时自动恢复原型方法。

`sessionReferenceResolver.prepare` 与 `sessionQuery.observeSession` 属宿主内部接口，DSH 升级后应重跑 `pnpm run check`，并在真实会话中引用一个源会话核对线索消息与三个工具的读取结果。

## 许可

MIT。见 [LICENSE](LICENSE)。
