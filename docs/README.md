中文 | [English](README.en.md)

# 文档导航

[← 项目首页](../README.md)

先按想解决的问题选入口。各部件的 `README` 负责安装、参数和边界；`docs/` 负责上手路线、整体架构与维护流程；`docs/design/` 拆解设计取舍。

| 目标 | 入口 |
| --- | --- |
| 第一次上手，先跑通一个宿主或命令行工具 | [上手指南](getting-started.md) |
| 按问题查找插件或独立技能 | [部件目录](components.md) |
| 了解宿主、Prime 内核与插件分层 | [架构与源码地图](architecture.md) |
| 用自己的 dotfiles 组织安装与配置 | [与 dotfiles 配合](dotfiles.md) |
| 校验、固定提交构建、回退与发布检查 | [维护指南](maintenance.md) · [参与贡献](../CONTRIBUTING.md) |

## 按场景阅读

| 场景 | 部件文档 | 设计文章 |
| --- | --- | --- |
| 在 DSH 或 Antigravity 中保留 Python 状态 | [dsh-python-repl](../archive/dsh-python-repl/README.md) · [agy-python-repl](../agy-python-repl/README.md) | [数据留在 Python，证据放进对话](design/python-data-locality.md) |
| 多会话分工派单、收执与独立验收 | [dsh-use](../archive/dsh-use/README.md) | [主控与长工的回执、状态与验收](design/controller-worker.md) |
| 后台进程有事件再唤醒会话 | [dsh-monitor](../archive/dsh-monitor/README.md) · [dsh-guard](../archive/dsh-guard/README.md) | [长输出、坏输出和后台事件需要各自收口](design/output-guard.md) |
| 长对话压缩后保留用户原话与约束 | [dsh-compaction-bound](../archive/dsh-compaction-bound/README.md) | [三代上下文压缩方案](design/three-generations-of-compaction.md) |
| 控制 Cra / Chrome 网页与 Mac 原生窗口 | [browser-use](../skills/browser-use/README.md) · [computer-use](../skills/computer-use/README.md) | [网页标签选择](design/browser-control.md) · [桌面窗口绑定](design/desktop-control.md) |
| 跨 SSH 操作远端主机与隔离任务目标 | [remote-host](../skills/remote-host/README.md) | [任务隔离与目标边界](design/task-isolation.md) |

其他上下文与界面插件：[dsh-message-tidy](../archive/dsh-message-tidy/README.md) · [dsh-image-cap](../archive/dsh-image-cap/README.md) · [dsh-history-cap](../archive/dsh-history-cap/README.md) · [dsh-session-link](../archive/dsh-session-link/README.md) · [dsh-grep-scope](../archive/dsh-grep-scope/README.md) · [dsh-prompt-prefix](../archive/dsh-prompt-prefix/README.md) · [dsh-runtime](../archive/dsh-runtime/README.md) · [dsh-doctor](../archive/dsh-doctor/README.md) · [dsh-settings](../archive/dsh-settings/README.md) · [dsh-session-tidy](../archive/dsh-session-tidy/README.md) · [dsh-session-ui](../archive/dsh-session-ui/README.md)。

## 评测与演示素材

- [shot-sheet](../skills/shot-sheet/README.md)：将多张截图拼成审查图、按时间抽帧或做前后对比标注。
- [可复现离线测量](../benchmarks/README.md)：虚构 10,000 行日志局部性与有界压缩的确定性基线脚本。
- [双端长程评测档案](../benchmarks/python-repl/results/README.md)：DSH 与 Antigravity 48 轮长程对比实录、逐轮数据与离线交互看板。
- [图示与演示素材清单](assets/README.md)：架构图、对比曲线、实拍截图与录屏的维护说明。

面向 AI Agent 的全文索引见 [llms.txt](../llms.txt)，安全与信任边界见 [SECURITY.md](../SECURITY.md)。
