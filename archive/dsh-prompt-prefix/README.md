中文 | [English](README.en.md)

# dsh-prompt-prefix

[← oh-my-harness](../README.md)

把工作区指令（`AGENTS.md`）、技能目录（`skill-catalog`）和记忆画像固定到系统提示词末尾并按会话持久化，让多轮与跨恢复/分叉请求复用稳定前缀。

默认情况下，DSH 会在首条用户消息之后逐条注入工作区指令、技能清单和记忆画像；中途指令追加、会话恢复或分叉时又容易变动前缀位置或重复发送相同内容，打断服务端的 prompt cache 命中。

## 它做什么

插件在 `system-prompt/assemble` 与 `agent/pre-step` 之间协同工作，兼容两代宿主渲染时序：

- **DSH `0.2.2-rc.5`**（预处理后渲染系统提示词）：首步即在系统提示词末尾写入三个固定章节（`prefix:instructions`、`prefix:skills`、`prefix:memory`），当步即可用指针或去重替代用户消息里的重复内容。
- **DSH `0.2.3-alpha.3`**（预处理前定稿系统提示词）：首步保留宿主发出的完整原始消息，待 `session/event` 确认写入后，从下一步开始以固定系统章节注入，原消息仍留在历史中；恢复或分叉会话时在组装阶段恢复已有锚点。

去重与过滤规则：

- 已进入当前系统提示词的相同工作区基线，替换为指向系统提示词章节的简短指针，并把原文引用写入 `PINNED_ORIGINALS`（供 `dsh-message-tidy` 做后续增量 diff，不向消息对象挂载不可序列化属性）；与锚点不同的更新内容按原文放行。
- 相同的技能目录与记忆画像直接省略；技能目录变化时保留官方更新消息，并在当步（`rc.5`）或提交后的下次组装（`alpha.3`）刷新固定章节。
- 记忆画像中易变的 `<available-memories>` 路径清单在固定前剥离，不污染缓存前缀（模型检索记忆走 OpenViking 搜索工具）。

固定内容按会话保存在 `$DSH_HOME/plugins/prompt-prefix/sessions/<会话 ID 哈希>.json`，每次读取刷新 `mtime`，插件启动时自动清理超过 30 天未读取的记录。

## 安装

需要兼容的 DeepSeek Harness、Node.js `^22.19.0 || >=24.0.0` 和 pnpm，并保留相邻的共用 `tooling/` 目录。无运行时配置项。

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 profile 的 `package.json` 中接入：

```json
{
  "dependencies": {
    "dsh-prompt-prefix": "link:../../path/to/oh-my-harness/dsh-prompt-prefix"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-prompt-prefix"]
    }
  }
}
```

bundle 自带 `cordis.patch.yml` 插入 `id: prompt-prefix`，不要重复手写 `insert`。

## 验证与升级注意

无外部服务依赖。在 `rc.5` 上若记忆插件排在外层，插件通过可选的 `openvikingMemory.profileMessage(agent, { consume: true })`（带 2 秒超时保护）获取画像；在 `alpha.3` 上直接读取已提交的画像消息，不挑插件顺序。实际缓存是否命中取决于模型服务商及完整请求前缀。

运行 `pnpm run check` 可执行类型检查、构建与 Cordis 事件回归；若在环境中设置 `DSH_TEST_NODE_MODULES` 指向真实 DSH 发行版的 `node_modules`，还会联动宿主的系统提示词与会话服务验证首步、去重、目录更新、恢复与分叉。

DSH 或记忆插件升级后，应核对工作区指令 `source.baseline`、技能目录 `source.kind`、记忆画像 `source.kind` 及分叉继承段约定；无法识别时内容会原样通过，不会丢失指令。

## 许可

MIT。见 [LICENSE](LICENSE)。
