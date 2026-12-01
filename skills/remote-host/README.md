中文 | [English](README.en.md)

# remote-host

[← oh-my-harness](../../README.md)

通过系统 SSH 客户端在明确选定的远端主机执行命令、跑托管长任务、跨机复制并校验文件、采集远端屏幕或按需借用本机 HTTP 代理。目标机缺命令或不可达时直接报错，绝不悄悄退回本机执行。

## 实际效果

通过 SSH 在选定目标执行只读命令，回执结果与校验信息经过独立核对：

![只读 SSH 操作回执，校验值经独立核对](../../docs/assets/remote-host.png)

## 使用条件与安装

调用端支持 macOS，需要 Python 3.10+ 与系统 `ssh` 工具。Unix SSH 目标支持完整命令集（需预先装好目标解释器与对应工具）；Windows SSH 目标仅支持显式 PowerShell 载荷执行，不提供桌面或浏览器控制。

- **安装 CLI**：`uv tool install ./skills/remote-host`（wheel 会打包共享库 `_shared/agentkit`）；源码直接运行需保持同级 `skills/_shared` 并把 `scripts/remote-host` 加入 `PATH`。
- **Agent 入口**：将本目录放入宿主技能搜索路径。Python 技能内核读 [PYSKILL.md](PYSKILL.md)（`skills.remote_host`），命令行助手读 [SKILL.md](SKILL.md)。

```sh
remote-host hosts
remote-host -H example-target run 'uname -a'
```

```python
result = await skills.remote_host.run("uname -a", host="example-target", quiet=True)
```

`example-target` 代表你在 `~/.ssh/config` 中配置好的 SSH 别名（`remote-host hosts` 读取本机 SSH 配置且无 JSON 输出）。

## 核心工作流与不确定性边界

- **短命令 vs 托管任务 vs 持久会话**：有明确结束点的命令用 `run`（脚本经 `stdin` 发送，不被本机 shell 展开）；耗时操作用 `job start/list/wait/follow/tail/kill` 追踪任务 ID 与真实退出码；确实需要跨调用保留工作目录与环境变量时才用依赖远端 `tmux` 的 `send` / `peek` / `reset`。
- **传输与校验**：`copy` 默认先暂存再落位并逐文件校验内容；`verify` 与 `manifest` 可对比两棵目录树或生成哈希清单（`--quick` 仅比文件大小）。
- **超时与断连处理**：写操作超时或 SSH 断开（如退出码 `255`）时，停止本机等待不等于远端任务已停止。Python `Result` 通过 `result.remote_unknown` 与 `result.outcome`（`"unknown"` / `"exited"`）显式区分，重试前必须先查目标或任务状态。
- **独立选机**：`use` 固定默认主机/解释器/目录保存在 `${XDG_STATE_HOME:-~/.local/state}/remote-host/pin.json`，各工具独立选机，互不影响。

## 代理与配置

- **局域网与反向代理**：同一局域网可用 `-P` / `run(proxy=True)` 或 `REMOTE_HOST_PROXY=host:port`；跨网段用任务独占的 `proxy-run` / `reverse_proxy()` 建立临时 SSH 反向转发（仅监听远端 loopback，需远端 `sh` 与 `lsof`，退出自动清理，不修改全局 SSH 配置）。
- **诊断网段标签**：可选读取 `${XDG_CONFIG_HOME:-~/.config}/remote-host/networks.json`（CIDR 到标签名的 JSON 映射，例如 `{"192.0.2.0/24": "example network"}`）。

完整选项见 [命令行参考](references/cli.md)、[Python 参考](references/python.md)、[主机与代理](references/hosts-and-proxy.md) 与 [复制与校验](references/copy-verify.md)。载荷以认证账号的真实权限运行，非安全沙箱。

## 测试与许可

从 `skills/` 目录执行单元测试（使用隔离夹具，不依赖真实 SSH 目标）：

```sh
uv run --project remote-host python -m unittest discover -s remote-host/tests -q
```

MIT。见 [LICENSE](LICENSE)。
