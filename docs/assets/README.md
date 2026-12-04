中文 | [English](README.en.md)

# 图示与演示素材

本目录包含适配 GitHub 亮/暗主题（`prefers-color-scheme: dark`）的 SVG 架构与数据图，以及使用虚构输入录制的真实交互截图和 GIF。

## 架构与数据图示（SVG）

每组图示提供中文（`*-light.svg` / `*-dark.svg`）与英文（`*-light.en.svg` / `*-dark.en.svg`）四个变体，通过 `<picture>` 标签自适应主题：

| 图示组 | 展示内容 | 引用位置 |
| --- | --- | --- |
| `hero-{light,dark}{,.en}.svg` | DeepSeek Harness 与 Antigravity 双宿主接入四层能力的总体架构 | [首页](../../README.md) |
| `benchmark-impact-{light,dark}{,.en}.svg` | 四面板实测对比：DSH 48 轮、Antigravity 48 轮、万行日志局部性与有界压缩 | [首页](../../README.md) · [评测总览](../../benchmarks/README.md) |
| `architecture-{light,dark}{,.en}.svg` | 宿主、Prime 内核、跨会话编排、上下文治理与设备技能的分层职责 | [架构与源码地图](../architecture.md) |
| `python-loop-{light,dark}{,.en}.svg` | 传统工具循环与持久 Python 内核（含快照恢复）的对照流程 | [dsh-python-repl](../../archive/dsh-python-repl/README.md) · [agy-python-repl](../../agy-python-repl/README.md) · [数据局部性设计](../design/python-data-locality.md) |
| `controller-worker-{light,dark}{,.en}.svg` | 主控派单、保存回执、长工执行、非阻塞唤醒与独立验收闭环 | [dsh-use](../../archive/dsh-use/README.md) · [主控与长工设计](../design/controller-worker.md) |
| `compaction-curve-{light,dark}{,.en}.svg` | 10 / 100 / 1,000 / 10,000 条消息下无界原话与有界压缩体积的对数曲线 | [dsh-compaction-bound](../../archive/dsh-compaction-bound/README.md) · [三代压缩设计](../design/three-generations-of-compaction.md) |

## 实拍截图与录屏（PNG / GIF）

所有截图与录屏均在隔离测试环境中以虚构输入完成，不含真实账号、私有地址或主机身份：

| 文件 | 内容 | 引用位置 |
| --- | --- | --- |
| `python-data-locality.gif` | 对比同一份虚构万行日志：直接输出全量文本 vs 持久 Python 聚合与跨轮复用 | [dsh-python-repl](../../archive/dsh-python-repl/README.md) |
| `bounded-display.png` | REPL 对 6,000 行虚构输出展示首尾截断并保留完整落盘路径 | [dsh-python-repl](../../archive/dsh-python-repl/README.md) |
| `controller-worker.gif` | 两个测试会话协作：主控派单留回执后等待，唤醒后独立复算验收 | [dsh-use](../../archive/dsh-use/README.md) |
| `monitor.gif` | 本地事件源触发后台唤醒并驱动会话推进的完整过程 | [dsh-monitor](../../archive/dsh-monitor/README.md) |
| `computer-use.gif` | 绑定 macOS 文本编辑窗口写入并修改虚构清单，读回原生文本核对 | [computer-use](../../skills/computer-use/README.md) |
| `remote-host.png` | 指定 SSH 测试目标执行只读命令并核对回执与校验摘要 | [remote-host](../../skills/remote-host/README.md) |
| [two-tabs.png](two-tabs.png) · [browser-use.gif](browser-use.gif) | 两个同标题本地清单页仅先开页被勾选（`1/3` vs `0/3`）及页面填写回读录像 | [browser-use](../../skills/browser-use/README.md#two-tabs) · [浏览器设计](../design/browser-control.md) |

仓库另在 `.github/social-preview.png`（1280×640）提供 GitHub OpenGraph 预览图，并在 [benchmarks/python-repl/results/round-002/scores.png](../../benchmarks/python-repl/results/round-002/scores.png) 提供 DSH 重跑逐轮交付图。

重新生成或录制任何素材时，需先渲染检查帧画面与文字对齐，确保无私密信息残留，并运行 `pnpm run check:public` 校验引用。
