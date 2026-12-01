中文 | [English](README.en.md)

# dsh-session-tidy

[← oh-my-harness](../README.md)

在工作区「…」菜单增加**整理本工作区**（`order: 250`，位于「删除工作区」上方），同时提供代理工具 `tidy_workspace_sessions`，一键把当前工作区已完结的一次性/测试会话以及不属于任何工作区的孤儿会话批量归档（走正式 `archiveSession`，随时可撤销恢复）。

单纯按“是不是测试会话”或“超过几天没动”清理，很容易把刚交付收口的真实任务留下、却误删还在等人工验收的会话；而临时探针或无标题孤儿会话又往往在界面里找不到批量入口。

## 它做什么

- **后台静默执行 + 可恢复归档**：点击菜单不弹遮罩，在后台批量归档，完成后顶部横幅提示「已归档 N 个」或「没有需要归档的」；所有归档可在「存档」中恢复，绝不删除文件。
- **保护活跃与重要会话**：正在打开或运行中（`live`）、子代理（`subagent`）、已置顶（`pinned`）与已归档会话永不触碰；其他工作区的会话不动。完全空白（无标题、无用户消息、无助手回复）的会话直接归档。
- **基于“是否已收口”的模型判定**：默认将候选会话的标题、创建时间、闲置天数和**最后一段助手回复**（仅在没有助手回复时才带首段用户消息，避免完整任务书被误读为“仍在进行”）发给 Jev 模型判断任务是否已经结束（完成/交付/放弃/收口），得分 `>= 0.38` 即归档；单条模型调用失败或超时（`15s`）时保留该会话，绝不因失败误归档。
- **无 key 兜底**：未配置有效 `apiKeyRef` 时退回纯规则判断（空白/测试标题模板或超过 `3` 天无用户消息）；若配置了 key 但模型服务不可用，仅保留对应候选而不会退回规则误杀。

## 安装与配置

需要兼容的 DeepSeek Harness、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 profile 的 `package.json` 中接入：

```json
{
  "dependencies": {
    "dsh-session-tidy": "link:../../path/to/oh-my-harness/dsh-session-tidy"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-session-tidy"]
    }
  }
}
```

bundle 自带 `cordis.patch.yml` 插入 `id: session-tidy`（设置命名空间同为 `session-tidy`），不要重复手写 `insert`。

三项配置均为 `volatile`，修改后立即生效：

```yaml
- id: session-tidy
  config:
    apiKeyRef: EXAMPLE_API_KEY
    baseUrl: https://example.com/v1/systemone
    model: jev-latest
```

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `apiKeyRef` | `TYPESAFE_API_KEY` | 从宿主 `credentials.resolve` 或环境变量读取密钥的引用名（不要直接写密钥） |
| `baseUrl` | `https://api.typesafe.ai/v1/systemone` | Jev 完整请求端点（含 `/systemone`） |
| `model` | `jev-latest` | 模型名称 |

## 验证与升级注意

`pnpm run check` 运行类型检查、宿主与客户端构建及单测。插件依赖宿主 `workspaceRegistry`、`sessionQuery`、`ctx.contextMenus` 与 `credentials.resolve`，DSH 升级后应重跑检查并在真实界面点选测试，确认运行中、置顶、当前与已归档会话保持原样。

## 许可

MIT。见 [LICENSE](LICENSE)。
