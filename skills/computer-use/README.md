中文 | [English](README.en.md)

# computer-use

[← oh-my-harness](../../README.md)

读取并操作明确选定的 macOS 原生应用、浏览器外壳与网页外对话框，把键盘和点击精准投递给指定窗口而不抢前台。网页内部操作请用 [browser-use](../browser-use/README.md)。

原生能力由随包本地编译的 Swift 执行程序通过 Accessibility、CoreGraphics 和定向事件实现；Python 层提供异步窗口/应用绑定、快照元素查找、任务归属检查与统一命令行入口。

## 实际效果

在系统自带文本编辑的真实窗口中写入虚构清单、修改两项，并在每一步后从同一窗口读回内容核对：

![computer-use 在真实文本编辑窗口里写入并修改虚构清单，逐步读回核对](../../docs/assets/computer-use.gif)

## 使用条件与安装

仅支持 macOS。需要 Python 3.12+ 与带有可用 `swift` 编译器的 Xcode Command Line Tools。原生执行程序会在目标机按当前架构编译并缓存在 `${XDG_CACHE_HOME:-~/.cache}/computer-use/build`，不要跨机器或跨架构复制缓存二进制。

- **命令行安装**：`uv tool install ./skills/computer-use`（wheel 会打包 Swift 源码、启动器及共享路由代码）；从源码目录运行需保留同级的 `skills/_shared` 并把 `scripts/computer-use` 加入 `PATH`。
- **Agent 入口**：将本目录放入宿主技能搜索路径。Python 技能内核读 [PYSKILL.md](PYSKILL.md)（`skills.computer_use`），命令行助手读 [SKILL.md](SKILL.md)。

```sh
computer-use --local version --json
computer-use --local capabilities --json
computer-use --local perms --json
```

## 绑定、检查、操作，再核对

操作任何真实窗口前先查权限（辅助功能用于读树与操作，屏幕录制用于截图；`version` 通过不代表已获授权），并用唯一 `scope` 与稳定窗口引用锁定目标：

```python
permissions = await skills.computer_use.perms(host="local")
windows = await skills.computer_use.windows("Calculator", host="local")
```

标准操作循环：

1. **绑定与取态**：按 `windows()` 返回的稳定窗口引用（含 `id` / `pid` / `startedAt`）建句柄并 `snap`，只看窗口标题不足以区分多窗口浏览器。
2. **定位与执行**：优先用开发者 `id` 或唯一 `label` 定位；界面变化或提示截断/超时后重读快照，绝不复用旧元素编号。
3. **二次核对**：输入或点击成功后再次读取同一窗口状态或产物文件，确认业务状态真正变化。

完整接口与规则见 [共用操作规则](references/common.md)、[Python 接口](references/interfaces.md)、[命令行参考](references/cli.md) 与 [维护指南](references/maintenance.md)。

## 边界、配置与远程执行

- **定向输入与私有接口**：定向键盘/鼠标不会静默退回全局前台输入；显式启用全局系统按键（`--system` / `key(..., system=True)`）或坐标点击（`--coord`）会影响当前前台应用。部分定向鼠标与模拟焦点操作依赖 **macOS SkyLight 私有接口**，系统大版本更新后可能失效并直接报错，不会切换成全局鼠标路径。
- **环境变量**：`COMPUTER_USE_CONTEXT_ID` 指定默认任务上下文；`COMPUTER_USE_NO_AUTOLAUNCH=1` 禁止取态时自动启动未运行的应用；`COMPUTER_USE_SKILL` 指定源码目录；`COMPUTER_USE_NO_SERVE=1` 关闭常驻 `serve` 进程。
- **远程执行**：通过 `skills/_shared/agentkit` 走真实 SSH 别名，要求目标机预先装好 `computer-use` 并授予 macOS 权限；缺工具或权限直接报错，不会退回本机或自动安装。工具及其 Python 运行环境均非沙箱。

## 测试与许可

从 `skills/` 目录执行单元测试（GUI 测试需显式开启并具备系统权限）：

```sh
uv run --project computer-use --extra test python -m unittest discover -s computer-use/tests -q
```

MIT。见 [LICENSE](LICENSE)；定向输入改编自上游实现，再分发须保留 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [VENDORED.md](VENDORED.md)。
