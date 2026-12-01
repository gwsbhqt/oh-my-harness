中文 | [English](README.en.md)

# dsh-settings

[← oh-my-harness](../README.md)

把「模式偏好」「技能」「快捷回复」三页设置收进同一个 DSH 设置侧栏入口，共用一套「草稿 / 撤销 / 保存」页头（DSH 客户端插件之间不能跨包共享代码，因此合在一个包里维护）。

在高频使用多个工作区与上百个技能时，每次新建会话都要手动切换默认模式，技能列表一并塞进提示词占用前缀，常用纠偏话术也要反复手打。

## 三页设置

| 页面 | 作用 | 持久化位置 |
| --- | --- | --- |
| **模式偏好** | 按工作区配置新会话默认模式；`agents.createSession(request)` 未指定模式时按 `request.cwd` 所属项目自动补全 | `preferences.json` 的 `presetPreferences` 段 |
| **技能** | 按全局和每个项目调节每个技能的暴露级别，普通技能与 `python-repl` 技能分开控制，并向 `python-repl` 提供 `skillExposure.disabledPySkills` 服务 | `~/.agents/skill-exposure.json` |
| **快捷回复** | 在输入框工具行增加一键发送预设话术的按钮，并在设置页编辑预设条目 | `preferences.json` 的 `quickReplies` 段 |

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
    "dsh-settings": "link:../../path/to/oh-my-harness/dsh-settings"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-settings"]
    }
  }
}
```

bundle 自带 `cordis.patch.yml` 插入唯一条目 `id: settings-prefs`（设置命名空间同为 `settings-prefs`），不要在 profile 中重复手写 `insert`。

宿主配置只有一个 `volatile` 开关 `quickReply`（默认 `true`）：

```yaml
- id: settings-prefs
  config:
    quickReply: false
```

关闭后，输入框工具栏按钮与「快捷回复」设置页同时隐藏；改回 `true` 即时恢复，无需重启。其余偏好均直接在设置界面编辑。

## 验证与许可

`pnpm run check` 依次执行宿主与客户端类型检查（`tsconfig.json` + `tsconfig.web.json`）、构建和单测。内部设计细节见 [AGENTS.md](AGENTS.md)。

MIT。见 [LICENSE](LICENSE)。
