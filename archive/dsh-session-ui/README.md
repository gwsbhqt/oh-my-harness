中文 | [English](README.en.md)

# dsh-session-ui

[← oh-my-harness](../README.md)

把 DSH 会话界面的四项交互改进合并为一个插件（条目 ID 与设置命名空间均为 `session-ui`），每项挂在独立子 fiber 下，可通过 `volatile` 开关随时单独启停。

## 四个模块

| 开关 | 默认 | 作用与实现 |
| --- | --- | --- |
| `hideFinished` | `true` | 会话面板（`0.2.3-alpha.3`）或页头菜单（`0.2.2-rc.5`）里的「后台任务」与「子代理」只列出还在运行的条目，保留当前子代理及其上级和有内容的团队任务板入口 |
| `pathMention` | `true` | 助手回复中反引号里的本机真实路径变为可点击提及：左键预览文件或打开目录，右键选应用打开，支持拖入输入框（遵循宿主连接授权） |
| `runStatus` | `true` | 监听公开事件（`session/event`、`agent/status`、`session/disposed`、`agent/assistant-stream`）与钩子计时，在输入框上方显示当前卡在哪一步及耗时，并在输入框下方替换统计卡，展开可看等待时间与 Magpie 实时输出速率 |
| `copySessionId` | `true` | 在会话头栏 `conversation.session.header.utilities` 放「复制会话编号」按钮；网页端附带 `#机器代号`（由 `/api/session-ui.machine` 返回），贴入输入框后由 `dsh-composer` 转为引用芯片 |

关闭任一子开关时，对应子 fiber 的槽位、路由和事件监听一并卸载；重新开启即重新挂载，无需重启。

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
    "dsh-session-ui": "link:../../path/to/oh-my-harness/dsh-session-ui"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-session-ui"]
    }
  }
}
```

bundle 自带 `cordis.patch.yml` 插入 `id: session-ui`，不要手写第二条 `insert`。若需关闭某项或配置远程网关，只在 profile 补丁写只带 `id` 的覆盖行：

```yaml
- id: session-ui
  config:
    runStatus: false
```

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `hideFinished` | `true` | 仅显示运行中的后台任务和子代理 |
| `pathMention` | `true` | 真实本地路径可点击、右键打开、拖拽 |
| `runStatus` | `true` | 运行状态行与扩展统计卡 |
| `copySessionId` | `true` | 头栏复制会话编号按钮 |
| `magpieBaseUrl` | `''` | Magpie 网关地址；留空且本机 `PATH` 有 `magpie` 时自动用 `http://127.0.0.1:3425`，远程网关仅支持 `https` |
| `magpieKeyRef` | `''` | 远程网关密钥的凭据引用名（不要直接填密钥）；留空时本机模式自动读取本机钥匙 |

若本机未装 Magpie 且未配置远程地址，统计卡仍正常展示 DSH 自身记录的「含等待」速度与会话统计。

## 统计口径说明

- **Magpie 平均输出**：对应 Magpie「路由」页最近 `60` 次未筛选实时请求中属于本会话且可计时的回复，按总输出 token 除以总生成秒数计算（请求数含进行中与失败路由，同一请求重试计一次；集中送达的回复显示 `≥` 下限或「未测速」）。
- **含等待速度**：直接按 DSH 会话历史里每步开始到回复完成的时间计算，包含请求准备、等待和思考，支持显示最近一轮、换模型后均值与首段内容等待中位数；离线或脱离网关实时窗口的旧会话仍可用。

## 开发与许可

`pnpm run check` 运行类型检查、宿主与客户端双端构建及单测（夹具均为合成数据）。

MIT。见 [LICENSE](LICENSE)。
