中文 | [English](README.en.md)

# dsh-message-tidy

[← oh-my-harness](../README.md)

整理 DSH 塞进模型上下文的系统消息：给插件通知加来源标签、去掉同一步里的重复提醒、把后台任务的长命令换成用途说明，以及把指令文件的小幅改动转成 unified diff。

DeepSeek Harness 的部分内置通知以 `user` 角色进入对话，后台任务的完成通知又会把整条命令原封不动再抄一遍：

```text
# 开启前：模型看到的一条 user 消息
background job bash-4 (bash: ssh -o BatchMode=yes example-host 'echo ...' 2>&1) finished [status: completed, exit code: 0]

# 开启后：带来源标注 + 短任务名
<system-reminder source="tool-jobs">
Automatic system notice (the user did not write this)

background job bash-4 (bash: Build sample preview) finished [status: completed, exit code: 0]
</system-reminder>
```

## 它解决什么问题

插件包在 `agent/pre-step` 的最外层（`prepend: true`），在内层宿主插件写入消息之后、送给模型之前做四项独立处理，同时原样保留 `source` 元数据供宿主记账：

- **通知来源标注（`noticeLabel`）**：将命中 `noticeSources` 的插件通知首段文本包进 `<system-reminder>`，注明插件来源且非用户输入。已有外框的消息保持不变。这只标明来源，不授予权限。
- **同一步精确去重（`noticeDedupe`）**：同一步内，若两条通知的角色、完整 `source` 与正文完全一致，只保留第一条。用户与助手消息不去重；宿主已安排的唤醒也不会被撤回。
- **后台任务用途名（`jobLabel`）**：监听 `tools/result`，为成功的后台或转后台 `bash` 调用按 Agent 记住 `jobId → description`；后续完成通知和 `source.summary` 用短说明替换整条命令。未记录 `description` 的旧任务保留原样。
- **指令文件差异（`instructionsDiff`）**：将更新后的指令文件与该会话已实际写入的上一版基线对比，两版均完整且改动比例不超过 `maxDiffRatio` 时只发 unified diff。缺基线、被预算截断、改动过大或未提交的失败/取消步骤都会回退发全文；关闭开关时立即清空缓存。

宿主对重复提醒的排除规则仍由宿主配置控制，本插件不修改。

## 安装

需要兼容的 DeepSeek Harness（测试基线 `0.2.2-rc.1` / `0.2.2-rc.5`）、Node.js `^22.19.0 || >=24.0.0` 和 pnpm。构建依赖仓库根目录相邻的 `tooling/`。

在插件目录验证构建与测试：

```sh
pnpm install --frozen-lockfile
pnpm run check
```

在 DSH profile 的 `package.json` 中接入依赖与 bundle：

```json
{
  "dependencies": {
    "dsh-message-tidy": "link:../../path/to/oh-my-harness/dsh-message-tidy"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-message-tidy"]
    }
  }
}
```

用 DSH 支持的 pnpm 安装依赖，校验 profile 后重启 DSH。bundle 自带 `cordis.patch.yml` 插入条目 `id: message-tidy`，不要在 profile 里重复手写 `insert`。

## 配置

所有字段均为 `volatile`，在 DSH 设置页或 profile 补丁中修改后立即对后续步骤生效，无需重启：

```yaml
- id: message-tidy
  config:
    noticeSources: ['*']
    noticeDedupe: true
    instructionsDiff: true
```

禁用整个插件时设 `disabled: true`。

| 字段 | Schema 默认值 | Bundle 默认值 | 说明 |
| --- | --- | --- | --- |
| `noticeLabel` | `true` | `true` | 为选中的插件通知添加 `<system-reminder>` 来源标注 |
| `noticeSources` | `['*']` | `['repeat-tool-reminder', 'tool-jobs']` | 要标注的 `source.kind` 列表；`'*'` 匹配全部插件通知 |
| `noticeDedupe` | `true` | `true` | 去掉同一步内角色、来源、内容完全相同的通知 |
| `jobLabel` | `true` | `true` | 在后台任务完成通知中使用 `description` |
| `jobLabelMaxChars` | `120` | `120` | 任务名称最大字符数（最小 `8`，超出截断加省略号） |
| `instructionsDiff` | `true` | `true` | 小幅指令变更只发 unified diff；关闭时清空缓存 |
| `maxDiffRatio` | `0.5` | `0.5` | 允许发 diff 的最大改动比例（`0`–`1`），超出则发全文 |
| `contextLines` | `2` | `2` | diff 每处改动前后保留的上下文行数 |

## 验证与维护

```sh
pnpm run typecheck
pnpm run build
pnpm run test
pnpm run check   # 依次执行以上三项
```

单测覆盖来源保留、不可变消息对象、同一步去重、后台任务名（含带括号命令与追加输出）、已写入基线的指令 diff、失败步骤不推进基线及预算截断回退。`host-repeat.test.ts` 会从 `DSH_APP_ASAR` 或标准 macOS 应用路径读取桌面端归档校验宿主排除约定，未安装 App 时自动跳过。

排查效果时直接检查后续模型步收到的消息正文。DSH 升级后若改动了指令消息标题格式，未识别文本会原样放行；上游原生支持对应能力时移除对应模块即可。

## 许可

MIT。见 [LICENSE](LICENSE)。
