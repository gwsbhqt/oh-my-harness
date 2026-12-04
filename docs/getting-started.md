中文 | [English](getting-started.en.md)

# 上手指南

[← 文档导航](README.md) · [部件目录](components.md)

挑一条最贴近当前宿主的路径开始即可，无需使用维护者的 dotfiles，也不用整仓全装。

---

## 路径 A：独立命令行技能（任意终端或 Agent）

四项技能都能用 [uv](https://docs.astral.sh/uv/) 独立安装成命令（`browser-use` / `computer-use` 需 Python 3.12+，`remote-host` / `shot-sheet` 需 Python 3.10+）：

```sh
git clone https://github.com/gwsbhqt/oh-my-harness.git
cd oh-my-harness

uv tool install ./skills/shot-sheet
uv tool install ./skills/browser-use
uv tool install ./skills/computer-use   # 仅 macOS，依赖 Xcode Command Line Tools
uv tool install ./skills/remote-host
```

安装完成后即可离线校验入口：

```sh
shot-sheet --help
browser-use --browser chrome tools
computer-use --local capabilities --json
remote-host hosts
```

也可以用 `shot-sheet` 直接把自己的两张截图拼成审查图，详细参数见 [shot-sheet 说明](../skills/shot-sheet/README.md)。

---

## 路径 B：Antigravity 桌面工作台（`agy-python-repl`）

`agy-python-repl` 为 Antigravity 提供持久 Prime Python 内核、侧栏 Kernel Inspector、自动把普通命令重定向进内核的 `PreToolUse` 钩子，以及跨会话通信的 `agy-use`。

### 1. 打包、校验并安装

在仓库根目录执行：

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir" &&
agy plugin list --json
```

`bundle.sh` 会把 `python-repl-core` 与 `dsh-python-repl/vendor/prime` 一起打进 `_bundled/`，生成一个不依赖源码目录的自包含插件包。首次启动 MCP 服务时，`scripts/start_mcp.sh` 会通过 `uv` 在插件数据目录准备 Python 3.14 与锁定依赖；已就绪后支持 `UV_OFFLINE=1` 启动。

### 2. 验证变量跨轮保留

在 Antigravity 桌面端新开一条对话，连续执行两格：

1. 第一格定义 `samples = [3, 5, 8]` 并返回 `len(samples)`（输出 `3`）。
2. 第二格直接运行 `sum(samples)`（输出 `16`）。

要按项目加载 `.agents/skills/` 下的 Python 技能，在第一格把 `cwd` 设到该项目目录；运行 `await skills.describe("技能名")` 查看具体用法。

### 3. 升级插件

先让正在跑的 Python 调用结束，再重新运行 `bundle.sh`、`agy plugin validate --strict` 与 `agy plugin install`。随后在 Antigravity 的 **Customizations → Installed → MCP Servers** 重载 Python REPL 服务，并开一条新对话验证新版（Kernel Inspector 的 **Restart** 只重启当前对话的 Python 子进程，不会替换已加载旧代码的 MCP 服务进程）。

---

## 路径 C：DeepSeek Harness 插件（`dsh-*`）

下面以核心插件 `dsh-python-repl` 为例说明如何构建并接入 DSH。其余 `dsh-*` 插件流程完全相同。

### 1. 环境准备

- **系统与宿主**：macOS，已安装 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 且启用 PTC 工具。
- **工具链**：Node.js `^22.19.0 || >=24.0.0`、pnpm、[uv](https://docs.astral.sh/uv/)（默认准备 Python 3.14，最低 3.11）。
- **权限边界**：安装前请了解 [SECURITY.md](../SECURITY.md)。`dsh-python-repl` 会将内置 TypeScript PTC 替换为本地 Python 内核并关闭依赖原 TS 引擎的工作流条目；代码以当前系统账号权限直接运行。

### 2. 克隆、校验并构建插件

保持完整仓库目录结构（插件构建依赖相邻的 `tooling/` 与 `.git`，`dsh-python-repl` 还需打包 `python-repl-core/`）：

```sh
git clone https://github.com/gwsbhqt/oh-my-harness.git
cd oh-my-harness
REV="$(git rev-parse HEAD)"
git checkout --detach "$REV"

pnpm run check:public
pnpm --dir dsh-python-repl install --frozen-lockfile
pnpm --dir dsh-python-repl run check
```

也可在根目录运行 `node tooling/cli.mjs list` 查看所有 DSH 插件状态，或用 `node tooling/cli.mjs check dsh-python-repl dsh-use` 批量检查多个插件。

### 3. 链接进自己的 DSH profile

将本地插件合并进目标 DSH profile 的 `package.json`（保留你原有的配置与依赖，按实际源码位置调整相对路径）：

```json
{
  "dependencies": {
    "dsh-python-repl": "link:../../path/to/oh-my-harness/dsh-python-repl"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-python-repl"]
    }
  }
}
```

如果终端找不到 `dsh` 命令，先把桌面端自带 CLI 加入当前 `PATH`：

```sh
export PATH="/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin:$PATH"
dsh --version
```

安装 profile 依赖并重启 DSH（将 `workbench` 换成你的 profile 名称）：

```sh
dsh plugin --profile workbench install
```

组合包已内置加载入口声明，无需手动重复 `insert`。如果同时安装多个插件，建议一并加入 [dsh-doctor](../archive/dsh-doctor/README.md)，在重启前执行离线构建校验与隔离试启动。

### 4. 验证内核状态

在 DSH 新建一条会话，向助手发出这两轮指令：

> 第一格创建 `samples = [3, 5, 8]` 并只返回长度；第二格不要重新赋值，直接计算 `sum(samples)`。

分别返回 `3` 和 `16` 即确认变量在同一会话内跨轮保留。内存在内核重启或 DSH 重启后会从最近一次成功发布的快照恢复可序列化对象；每条新会话拥有各自独立的内核与快照。

---

## 按需叠加更多能力

| 下一步需求 | 推荐入口 |
| --- | --- |
| 外部 Agent 遥控 DSH、派活、等回执与监督 | [dsh-use](../archive/dsh-use/README.md) |
| 后台任务有新事件再唤醒会话 | [dsh-monitor](../archive/dsh-monitor/README.md) |
| 长对话有界压缩、防复读、图片与提示词治理 | [部件目录 · 上下文治理](components.md#3-上下文治理) |
| 固定提交打包、校验和回退流程 | [维护指南](maintenance.md) |

## 常见问题排查

- **构建清单或依赖报错**：确认仓库根目录保留了 `.git`、`tooling/` 与 `python-repl-core/`，并在插件目录运行过 `pnpm run check`。
- **DSH 没加载到最新修改**：`link:` 依赖改源码后必须重新运行插件构建并重启 DSH；只改 profile 文件不会刷新已加载的 Node 模块。
- **下一格找不到变量**：确认仍在同一会话内，或查看首格输出的快照恢复报告是否有不可序列化变量被跳过。
- **公开反馈**：提 issue 时请用虚构复现样例，安全漏洞走 [GitHub 私密报告](../SECURITY.md)。
