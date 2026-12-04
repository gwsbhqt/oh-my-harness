# dsh-prompt-prefix

把工作规范（AGENTS.md 基线）、技能目录和记忆画像固定到会话的系统提示词中。宿主何时定稿，决定新会话最早哪一步能使用固定章节。

## 怎么做的

- rc.5 的 `assembleContextFor` 提供 `agent` 和 `scope`，`step` 在 `agent/pre-step` 后调用 `renderPrompt`。监听器可以在首步将刚收到的原文加入同一个段落数组。
- alpha.3 的 `assembleContextFor` 同时提供 `session`。`assemble` 在 `agent/pre-step` 前保存各章节文本和 `order`，`systemUpdates()` 依据这些值写会话事件。首步让原消息完整送达，在 `session/event` 确认提交后保存。下一次组装才加入固定章节。宿主提供完整覆盖提示词时，保留原注入。
- 之后每步依据本次实际提供的固定内容去重。相同工作规范基线换成指针，相同技能目录或画像省去重复发送。工作规范或画像变化时放行原文。技能更新消息保留在会话历史，rc.5 同步替换系统内目录，alpha.3 在提交后的下次组装更新。
- 记忆画像里的 `<available-memories>` 路径清单不固定：它随记忆增长频繁变化，会让这段跨会话缓存失效，模型要找记忆用 OpenViking 搜索工具。
- rc.5 通过 `openvikingMemory.profileMessage(agent, {consume: true})` 取外层记忆插件的画像，子代理遵守 `skipSubagentSessions`。alpha.3 使用已提交的原消息，也能读到外层插件发出的画像。
- 固定内容按会话存 `$DSH_HOME/plugins/prompt-prefix/sessions/<会话编号哈希>.json`。恢复时用会话观察接口核对可见历史里的最新技能目录。查询失败则下步重试，alpha.3 以空文本撤回此前已生效的目录章节。读取会刷新文件修改时间，启动时只清理 30 天没被读过的。
- 分叉在组装阶段从继承的工作规范指针或宿主已提交的完整原文恢复。按分叉点选择目录，父会话之后的更新只属于父会话。升级前的固定文件仅保存最新目录时，可从旧版系统消息里核对当时的官方目录。

## 改动时注意

- 依赖宿主内部细节：工作规范消息 `source.baseline`、技能目录 `source.kind === 'skill-catalog'`、记忆画像 `source.kind` 为 `plugin:openviking-memory` 且 `form === 'instructions'`、会话的 `snapshotEvents` 与 `inheritedEventCount`（读分叉继承段）、`profileMessage` 的 `consume` 参数（所用记忆插件必须支持该参数）。主动取画像最多等 2 秒，记忆服务连不上时不再叠加一次健康检查超时。DSH 或记忆插件升级后先核对这几处；认不出就原样放行，不会丢内容。
- 工作规范基线换成指针时，原消息记在 `globalThis[Symbol.for('dsh-prompt-prefix.originals')]` 这张以指针消息为键的 WeakMap 里，dsh-message-tidy 靠它和指针里的 `pin=` 标记接上「指令只发差异」；改指针格式或这张表要同步改那边。不能把原消息挂在指针消息上：宿主记录消息时只收纯 JSON，多一个符号键或不可枚举键整轮报 `non-JSON-serializable`。
- 固定段放在系统提示词最后，按稳定程度排：工作规范 → 技能目录 → 记忆画像。不要往这里放时间、目录、召回这类每步会变的东西：系统提示词中途变化可能使依赖稳定前缀的缓存失效，具体行为由模型服务决定。
- 跨会话命中的前提：同一模型（系统提示词开头有模型名）、同一工作区、三样内容没变。
- `pnpm run check` 运行类型检查、构建和 Cordis 事件测试。提供 `DSH_TEST_NODE_MODULES` 时，同时用指定发行版的真实系统提示词和会话服务测试。
