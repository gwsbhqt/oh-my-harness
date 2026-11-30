# dsh-session-ui

DSH 会话界面的四件小改动，合成一个插件、一个 loader 条目、一个设置命名空间 `session-ui`，四个子开关可单独关掉。

| 子开关 | 作用 |
| --- | --- |
| `hideFinished` | 会话面板的「后台任务」和「子代理」只列还在运行的条目。rc.5 在页头显示这些条目，并保留有内容的团队任务板入口。 |
| `pathMention` | 助手回复里用反引号写、且本机真实存在的路径渲染成可点的提及：左键文件在侧栏预览、目录在系统打开；右键用应用打开；可拖进输入框。 |
| `runStatus` | 输入框上方一行说清「深度求索中」这会儿卡在哪一步、这一段多久；输入框下方统计卡顶替宿主自带那张，给出更准的会话统计。展开可查看会话用时和 Magpie 输出速度。 |
| `copySessionId` | 会话头栏一个「复制会话编号」按钮，复制本会话裸编号；网页端加 `#机器名`。贴进输入框时由 dsh-composer 换成引用小块。 |

四块默认都开。关掉某一块时对应的槽位注册、宿主路由和事件监听都不挂。

## 安装

profile 的 `dependencies` 用 `link:` 指到本目录，`dsh.profile.bundles` 加 `dsh-session-ui`。
不要往 profile 的 `cordis.patch.yml` 手写同 id 的 `insert`（插件自带补丁层已经插入 `id: session-ui`，重复会报 `duplicate loader entry id`）。
临时关某一块只写只带 id 的覆盖行（不带 `name`）：

```yaml
- id: session-ui
  config:
    runStatus: false
```

## 配置

条目 id 与设置命名空间都是 `session-ui`。六项都是 volatile，改后作用于后续操作，无需重挂：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `hideFinished` | `true` | 只显示还在跑的后台任务和子代理 |
| `pathMention` | `true` | 回复里真实路径可点、可右键打开、可拖入 |
| `runStatus` | `true` | 输入框上方运行状态行与下方统计卡 |
| `copySessionId` | `true` | 头栏复制会话编号按钮 |
| `magpieBaseUrl` | `''` | Magpie 路由速率的网关地址。留空时自动使用本机安装的 Magpie |
| `magpieKeyRef` | `''` | 网关钥匙的凭据引用名，不填钥匙本身 |

网关选择规则：本机装了 Magpie（PATH 上有 `magpie`）就用本机地址和本机钥匙；没装才用显式配置的远程地址和引用名；都没有时只显示 DSH 自己的统计。公开代码里不写死任何网关地址或钥匙，都由配置注入。

## 怎么看速度

- **Magpie 平均输出**对应 Magpie「路由」页未筛选的实时列表。先从整个网关取最近 60 次请求，再取本会话可实测的回复，把输出 token 合计除以对应的生成秒数合计。显示的请求数含正在进行和失败的路由，同一请求内的重试只占一次。
- 生成时间从网关首次看到输出或推理时算起。推理起点缺失时，只能用有首段文字计时的答案。集中送达的回复可能只能给出 `≥` 下限，或显示「未测速」。卡片列出实测数量，并展示最近几次单项结果。
- **含等待**从 DSH 每一步开始算到收到完整回复，包含请求准备、等待和思考。底栏显示最近一轮，展开可看会话或换模型后的平均，以及等到首段内容的中位数。这些数据来自 DSH 会话历史。旧会话已离开网关实时列表或网关不可用时，卡片仍可显示含等待速度。

## 工作原理

- `hideFinished`（纯浏览器半，`src/client/hide-finished/`）：按宿主实际注册的位置过滤后台任务和子代理。DSH 0.2.3-alpha.3 的会话面板使用相同的目录显示列表与进度，0.2.2-rc.5 使用页头菜单。两个版本的标题切换框都保留当前子代理及其上级。打开会话、查看任务输出、停止任务与重试均使用宿主原有操作。
- `pathMention` 在助手回复中补上本机确实存在的路径。右键选择应用打开目录时使用宿主自带的打开方式。文件仍可交给已安装的编辑器，终端会打开文件所在目录。解析、打开和显示位置都遵循宿主的连接授权。
- `runStatus`（宿主 + 浏览器半）：宿主半只听公开事件（`session/event`、`agent/status`、`session/disposed`、`agent/assistant-stream`）和插件钩子计时，记每个会话卡在哪一步，开只读路由 `/dsh-run-status/state`，并登记会话投影 `runStatusTotals`；浏览器半分「等模型/思考/输出」等状态和统计卡。
- `copySessionId`（从 dsh-session-link 拆出的按钮）：浏览器半在头栏 `conversation.session.header.utilities` 注册 id `copy-session-id` 的小方按钮；机器代号由本包自己的宿主路由 `/api/session-ui.machine` 给出（`scutil --get LocalHostName`，拿不到退回 `os.hostname()`），不依赖别的插件。

## 开发

```sh
pnpm install
pnpm run check   # typecheck + build（宿主和浏览器两个产物）+ test
```

测试夹具都是合成或虚构数据，不含真实会话编号、路径、日志正文或私人端点。

## 许可证

MIT
