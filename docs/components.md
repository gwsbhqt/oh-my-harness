中文 | [English](components.en.md)

# 按问题找部件

[← 首页](../README.md) · [文档导航](README.md) · [上手指南](getting-started.md)

DSH 与 Antigravity 插件各自独立安装，设备与图片技能也可以直接在终端运行。每个部件的 `README` 包含完整的安装方式、配置字段与平台要求。

## 1. 持久 Python 执行

| 部件 | 解决什么问题 | 说明与设计 |
| --- | --- | --- |
| **python-repl-core** | 共享 Prime 内核客户端、有界输出预览、快照恢复与 Python 技能加载器 | [说明](../python-repl-core/README.md) |
| **dsh-python-repl** | 将 DSH 内置 TypeScript 执行器替换为跨轮持久 Python，支持快照与每格工具授权 | [说明](../archive/dsh-python-repl/README.md) · [设计](design/python-data-locality.md) |
| **agy-python-repl** | Antigravity MCP 工作台，附侧栏 Kernel Inspector、`PreToolUse` 命令/技能/破坏操作护栏、AGY Monitor 与 `agy-use` | [说明](../agy-python-repl/README.md) |

## 2. 多会话协作与事件循环

| 部件 | 解决什么问题 | 说明与设计 |
| --- | --- | --- |
| **dsh-use** | 通过本机 socket、CLI、Python 与 MCP 控制运行中的 DSH：派单留回执、等任务落定、跨端通知 | [说明](../archive/dsh-use/README.md) · [监督技能](../archive/dsh-use/skills/dsh-supervise/SKILL.md) · [设计](design/controller-worker.md) |
| **dsh-monitor** | 监听后台命令输出流，有事件到达再唤醒会话，消除无效轮询 | [说明](../archive/dsh-monitor/README.md) · [设计](design/output-guard.md) |
| **dsh-session-link** | 引用其他会话时只放轻量索引，按需拉取概览、单轮或搜索命中 | [说明](../archive/dsh-session-link/README.md) |

## 3. 上下文治理

| 部件 | 什么时候用 | 说明 |
| --- | --- | --- |
| **dsh-compaction-bound** | 长对话压缩后需要保留最近原文尾部与限长的用户原话索引 | [说明](../archive/dsh-compaction-bound/README.md) · [设计](design/three-generations-of-compaction.md) |
| **dsh-guard** | 拦截复读、大段空白、超长参数与只有思考的假完成，并约束目标空转 | [说明](../archive/dsh-guard/README.md) · [设计](design/output-guard.md) |
| **dsh-message-tidy** | 为系统提醒标明来源，后台任务按用途命名，配置变更只推送差异 | [说明](../archive/dsh-message-tidy/README.md) |
| **dsh-image-cap** | 发给模型前自动压缩超大图并限制单次附图数量 | [说明](../archive/dsh-image-cap/README.md) |
| **dsh-history-cap** | 长会话在界面端分页加载，避免切换会话卡顿（不影响发给模型的上下文） | [说明](../archive/dsh-history-cap/README.md) |
| **dsh-grep-scope** | 为文件搜索增加 `all` 范围以包含隐藏与被忽略文件，并标明不可读边界 | [说明](../archive/dsh-grep-scope/README.md) |
| **dsh-prompt-prefix** | 固定工作规范、技能目录与记忆画像排列顺序，稳定前缀缓存命中 | [说明](../archive/dsh-prompt-prefix/README.md) |

## 4. 宿主运行维护与界面

| 部件 | 什么时候用 | 说明 |
| --- | --- | --- |
| **dsh-runtime** | 桌面端启动时补全登录 shell 环境变量，保存配置时保留软链接并归一 patch 写法 | [说明](../archive/dsh-runtime/README.md) |
| **dsh-doctor** | 重启前离线检查 profile 依赖、本地构建清单与隔离试启动 | [说明](../archive/dsh-doctor/README.md) |
| **dsh-settings** | 把模式偏好、技能分级与快捷回复合并到统一的草稿/保存侧栏页 | [说明](../archive/dsh-settings/README.md) |
| **dsh-session-tidy** | 一键归档工作区里已结束的一次性任务会话（可撤销，跳过运行中与子代理） | [说明](../archive/dsh-session-tidy/README.md) |
| **dsh-session-ui** | 页头显示活任务、回复中真实路径可点击、阻塞提示与一键复制会话 ID | [说明](../archive/dsh-session-ui/README.md) |

## 5. 设备与媒体技能

| 技能 | 目标与能力 | 说明与设计 |
| --- | --- | --- |
| **browser-use** | Cra（原生 MCP）与 Chrome（Google DevTools MCP）共用的网页操作、样式/报错调试与截图对比 | [说明](../skills/browser-use/README.md) · [设计](design/browser-control.md) |
| **computer-use** | macOS 原生应用与窗口：按窗口句柄读界面、定向键鼠输入、截图核对 | [说明](../skills/computer-use/README.md) · [设计](design/desktop-control.md) |
| **remote-host** | 通过系统 SSH 在指定远端主机执行命令、传输校验文件与管理后台任务 | [说明](../skills/remote-host/README.md) · [设计](design/task-isolation.md) |
| **shot-sheet** | 本地截图拼图、前后对比、编号红框标注及视频/GIF 抽帧 | [说明](../skills/shot-sheet/README.md) |
| **_shared** | `computer-use` / `remote-host` / `shot-sheet` 共用的 SSH 传输、选机与 CLI 适配层 | [说明](../skills/_shared/README.md) |

## 相关入口

[架构与源码地图](architecture.md) · [与 dotfiles 配合](dotfiles.md) · [可复现测量](../benchmarks/README.md) · [维护指南](maintenance.md)
