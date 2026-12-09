中文 | [English](README.en.md)

# oh-my-harness

为 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 和 Antigravity 提供持久 Python 内核、跨会话编排、有界上下文治理与独立设备操作技能。

[![CI](https://github.com/gwsbhqt/oh-my-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/gwsbhqt/oh-my-harness/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[2 分钟上手](#2-分钟上手) · [实测数据](#实测数据) · [部件总览](#部件总览) · [工程笔记](#工程笔记) · [文档导航](docs/README.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.svg">
  <img src="docs/assets/hero-light.svg" alt="oh-my-harness 架构总览：DeepSeek Harness 与 Antigravity 共用持久 Python 内核、跨会话编排、上下文边界与设备操作技能">
</picture>

## 为什么需要它

长程 Agent 任务通常死在三个地方：

1. **原始输出撑爆上下文。** 一次工具调用返回上万行日志或几兆 diff，模型不仅要为冗余输入付缓存账单，还被迫用注意力去做程序几毫秒就能算完的聚合。
2. **单会话越跑越失焦。** 对话一长，压缩会丢掉用户早期的硬性约束，输出流偶发重复或假完成，单会话里一卡死就前功尽弃。
3. **浏览器和桌面点击打偏目标。** 两个同标题标签页、两个都叫“草稿”的窗口，靠截图坐标去点往往落在用户正在操作的那一个上。

把大块状态留在内核里，把对话留给结论与样本：

```python
# Turn 1 — 一万条日志留在内核变量里，对话只收回 87 个估算 token
rows = [json.loads(line) for line in Path("app.log").read_text().splitlines()]
errors = [r for r in rows if r["status"] >= 500]
len(errors), {s: sum(1 for r in errors if r["service"] == s) for s in {"catalog", "checkout", "search"}}
```

```python
# Turn 2 — 追问直接复用内存里的 errors，不用重读文件
sorted(errors, key=lambda r: r["latency_ms"], reverse=True)[:3]
```

## 实测数据

### Python REPL 随 Commit 演进（开销与效率）

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/repl-evolution-dark.svg">
  <img src="docs/assets/repl-evolution-light.svg" alt="Python REPL 随 commit 演进趋势：顶层工具调用、缓存读取 Token、输出 Token 与累计耗时均随迭代持续下降">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/benchmark-impact-dark.svg">
  <img src="docs/assets/benchmark-impact-light.svg" alt="四面板实测对比：DSH 48 轮交付率与输出 token、Antigravity 48 轮工具调用与缓存读、万行日志数据局部性、万条消息有界压缩">
</picture>

| 评测维度 | 对照基线 | 启用后 | 变化 | 详情 |
| --- | --- | --- | --- | --- |
| DSH 48 轮完整交付（[round-002](benchmarks/python-repl/results/round-002/README.md)） | 42/48（对账 11/16 · 升级 15/16） | **48/48**（三项全部 16/16） | **+6 轮**，首答完整交付 1 → 29 | 输出 token **158K → 109K (-31%)**，输入 **-14%** |
| Antigravity 48 轮（[round-005](benchmarks/python-repl/results/round-005/README.md)） | 48/48（273 次工具调用 · 8 报错 · 1,175s） | **48/48**（**120** 次调用 · **0 报错** · **906s**） | 调用 **-56%**，报错 **-100%**，耗时 **-23%**（较首版 **-45%**） | 缓存读 **18.0M → 7.98M (-56%)**，输出 **-30%** |
| 10,000 行日志局部性（[results.json](benchmarks/results.json)） | 原始返回 494,025 est. tokens | Python 聚合后 87 est. tokens | **-99.98%** | 同口径离线固定字符估算 |
| 10,000 条消息压缩（[results.json](benchmarks/results.json)） | 无界原话随历史涨至 3.62M 字符 | `dsh-compaction-bound` 稳在 **~10.6K 字符** | 附录体积封顶（~2,650 est. tokens） | 保留最近原话与全量用户索引 |

完整逐轮实录、离线交互看板与可复现脚本见 [benchmarks/](benchmarks/README.md) 与 [长程评测档案](benchmarks/python-repl/results/README.md)。

## 2 分钟上手

按你要用的宿主或工具选一条路径直接开始。

### 路径 A：独立命令行技能（任意 Agent 或终端）

只需要 [uv](https://docs.astral.sh/uv/)（`browser-use` / `computer-use` 需 Python 3.12+，`remote-host` / `shot-sheet` 需 Python 3.10+）：

```sh
uv tool install ./skills/shot-sheet
uv tool install ./skills/browser-use
uv tool install ./skills/computer-use   # 仅 macOS，依赖 Xcode CLT
uv tool install ./skills/remote-host

shot-sheet --help
browser-use --browser chrome tools
computer-use --local capabilities --json
remote-host hosts
```

### 路径 B：Antigravity 桌面端（`agy-python-repl`）

从源码打包自包含插件并完成严格校验与安装：

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir"
```

在 Antigravity 新开一条对话，第一格执行 `samples = [3, 5, 8]; len(samples)`，第二格直接执行 `sum(samples)`，两格分别返回 `3` 和 `16` 即说明持久内核就绪。详见 [agy-python-repl 说明](agy-python-repl/README.md)。

### 路径 C：DeepSeek Harness 插件（`dsh-*`，已归档）

> [!NOTE]
> 所有 `dsh-*` 插件与共享构建工具已停止维护并归档至 [`archive/`](archive/README.md)（标签 `archive/dsh-plugins-2026-12`）；当前活跃组件为 `agy-python-repl`、`python-repl-core`、`agy-bridge`、`monitor-core` 与 `skills/`。

需要 macOS、Node.js `^22.19.0 || >=24.0.0`、pnpm 与 uv。先在仓库根目录构建并自检要用的插件：

```sh
pnpm --dir archive/dsh-python-repl install --frozen-lockfile
pnpm --dir archive/dsh-python-repl run check
```

将插件以 `link:` 依赖和 `bundles` 条目合并进你的 DSH profile `package.json`，再用 `dsh plugin --profile <name> install` 安装依赖并重启 DSH。完整 profile 片段与 `dsh-use` / `dsh-monitor` / 上下文治理插件组合方式见[上手指南](docs/getting-started.md)。

## 部件总览

仓库按四层能力组织，各插件和技能均可独立选用：

### 1. 持久 Python 执行层

| 部件 | 定位 | 入口 |
| --- | --- | --- |
| **python-repl-core** | 共享 Prime 内核客户端、有界输出预览、快照恢复与技能加载器 | [说明](python-repl-core/README.md) |
| **dsh-python-repl** | 为 DeepSeek Harness 替换内置 TS 执行器，支持跨轮变量、快照恢复与 `tools` 授权桥 | [说明](archive/dsh-python-repl/README.md) |
| **agy-python-repl** | Antigravity MCP 工作台：含侧栏 Kernel Inspector 与 `PreToolUse` 命令/技能/破坏操作护栏 | [说明](agy-python-repl/README.md) |
| **monitor-core** | 宿主无关纯标准库后台进程监听运行时：行流读取、过滤防洪、文件锁收件箱 | [说明](monitor-core/README.md) |
| **agy-bridge** | Antigravity App Bridge Sidecar、6 个 `monitor*` MCP 工具与收件箱钩子 | [说明](agy-bridge/README.md) |

### 2. 多会话协作与事件循环

| 部件 | 定位 | 入口 |
| --- | --- | --- |
| **dsh-use** | 本机 socket、CLI、Python 与 MCP 入口，派单留回执、等任务真正落定后唤醒（含 `dsh-supervise`） | [说明](archive/dsh-use/README.md) |
| **agy-use** | Antigravity 桌面会话管理技能：支持本机/远端 SSH（`-H/--host`）、完成回调（`--notify`）、AGY Monitor 控制面与 `doctor`/`restart` | [技能说明](agy-bridge/skills/agy-use/SKILL.md) |
| **dsh-monitor** | 事件源驱动的实时唤醒，盯构建与日志变化而不靠模型轮询 | [说明](archive/dsh-monitor/README.md) |
| **dsh-session-link** | 跨会话只传轻量索引，按需拉取单轮详情与搜索结果 | [说明](archive/dsh-session-link/README.md) |

### 3. 上下文治理与运行稳定性

| 部件 | 定位 | 入口 |
| --- | --- | --- |
| **dsh-compaction-bound** | 有界压缩：保留固定最近原话尾部与限长用户指令索引 | [说明](archive/dsh-compaction-bound/README.md) |
| **dsh-guard** | 拦截复读、空白、超长参数与假完成输出流，配合空转刹车规则 | [说明](archive/dsh-guard/README.md) |
| **dsh-message-tidy** | 为系统提醒标明来源，后台任务按用途命名，配置变更只推差异 | [说明](archive/dsh-message-tidy/README.md) |
| **dsh-image-cap** | 发给模型前自动缩放超大图并限制单次附图数量 | [说明](archive/dsh-image-cap/README.md) |
| **dsh-history-cap** | 界面分页加载超长会话历史，避免切换会话卡顿 | [说明](archive/dsh-history-cap/README.md) |
| **dsh-grep-scope** | 为文件搜索增加含隐藏/忽略目录的 `all` 范围并暴露不可读边界 | [说明](archive/dsh-grep-scope/README.md) |
| **dsh-prompt-prefix** | 固定规范、技能与记忆画像顺序以提升前缀缓存命中 | [说明](archive/dsh-prompt-prefix/README.md) |
| **dsh-runtime** | 补齐桌面端登录 shell 环境变量，写入配置时保留软链接 | [说明](archive/dsh-runtime/README.md) |
| **dsh-doctor** | 重启前离线检查 profile 依赖、构建清单与隔离试启动 | [说明](archive/dsh-doctor/README.md) |
| **dsh-settings** | 合并模式偏好、技能分级与快捷回复到统一草稿/保存页 | [说明](archive/dsh-settings/README.md) |
| **dsh-session-tidy** | 批量归档当前工作区已结束的一次性会话并保留恢复入口 | [说明](archive/dsh-session-tidy/README.md) |
| **dsh-session-ui** | 页头活任务、回复可点击路径、阻塞原因提示与会话 ID 一键复制 | [说明](archive/dsh-session-ui/README.md) |

### 4. 设备与媒体操作技能

| 技能 | 定位 | 入口 |
| --- | --- | --- |
| **browser-use** | 统一 Cra（原生 MCP）与 Chrome（DevTools MCP）网页操作、样式/报错调试与截图对比 | [说明](skills/browser-use/README.md) |
| **computer-use** | 通过 Swift 执行器按窗口句柄读取并定向操作 macOS 原生应用 | [说明](skills/computer-use/README.md) |
| **remote-host** | 显式 SSH 选机、命令执行、文件传输校验与远端后台任务 | [说明](skills/remote-host/README.md) |
| **shot-sheet** | 本地截图拼图、前后对比、编号红框标注及视频/GIF 按时间抽帧 | [说明](skills/shot-sheet/README.md) |
| **_shared** | `computer-use` / `remote-host` / `shot-sheet` 共用的 SSH 传输、选机与 CLI 适配层 | [说明](skills/_shared/README.md) |

## 工程笔记

七篇设计文章直接对照仓库源码拆解取舍与边界：

- [数据留在 Python，证据放进对话](docs/design/python-data-locality.md) — 为什么单靠程序化工具调用不够，还要把持久变量和快照带进会话
- [主控与长工需要回执、实际状态和独立验收](docs/design/controller-worker.md) — 用回执、非阻塞唤醒与独立重算替代单会话硬扛
- [三代上下文压缩：让边界可以检查](docs/design/three-generations-of-compaction.md) — 从调提示词、协议代理到有界宿主扩展的演进
- [同一个网址开了两次，助手该改哪一页？](docs/design/browser-control.md) — 在 Cra 与 Chrome 中用显式标签页 ID 消除点击歧义
- [共享一台 Mac，点击会落在哪个窗口？](docs/design/desktop-control.md) — 为什么原生桌面需要按窗口句柄绑定而不是只靠截图坐标
- [长输出、坏输出和后台事件需要各自收口](docs/design/output-guard.md) — 区分 REPL 展示预算、输出流异常防护与事件监听边界
- [任务隔离划分边界，不会再造一个桌面](docs/design/task-isolation.md) — 分开会话之后，如何继续隔离浏览器配置、窗口与远端目标

更多结构与维护文档：[架构与源码地图](docs/architecture.md) · [与 dotfiles 配合](docs/dotfiles.md) · [维护与校验流程](docs/maintenance.md) · [参与贡献](CONTRIBUTING.md) · [更新记录](CHANGELOG.md)。

## 安全与许可

Python 内核和可信技能以当前系统用户权限直接执行代码，能够访问本地文件、网络与进程，**不是系统沙箱**；浏览器、桌面与 SSH 工具沿用真实账号和密钥权限，且宿主工具审批只约束通过工具桥接发起的调用。安全边界与漏洞私密上报见 [SECURITY.md](SECURITY.md)。

本项目基于 [MIT 许可证](LICENSE)开源。Python 执行与状态快照核心来自 [Prime Agent](python-repl-core/vendor/PROVENANCE.md)，完整保留其原始[许可证](python-repl-core/vendor/prime/LICENSE)。
