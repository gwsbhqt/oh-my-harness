中文 | [English](README.en.md)

# 公共 Python 支持（`agentkit`）

[← oh-my-harness](../../README.md)

为同级技能 `computer-use`、`remote-host` 与 `shot-sheet` 提供共用 CLI 适配、目标选机与 SSH 传输支持。本目录是内部库而非独立 Agent 技能，不要暴露到可调用技能列表，也不要安装全局兼容别名。

<a id="目录和依赖"></a>

## 目录和依赖

从源码使用时，将 `_shared` 与 `computer-use`、`remote-host`、`shot-sheet` 放在同一级，调用方按相对路径导入；各技能构建 wheel / sdist 时会自动打入所需模块，已安装的命令行包无需额外安装全局 `agentkit`。

- **`agentkit.cli`**：将显式导出的 Python 函数包装为命令行动作，校验签名、等待异步协程并保留非零退出码与结构化输出（`agentkit.cli.main(module, prog=..., actions=...)`）。
- **`agentkit.remote`**：提供各工具独立的主机 pin、SSH 配置与传输、连通性诊断、反向代理转发、文件复制校验与通知支持。
- **`agentkit.deps`**：从同级源码目录或可导入的 `computer_use` 包定位原生配套程序，可通过 `COMPUTER_USE_SKILL` 显式指定源码目录。

全部实现仅使用 Python 标准库。调用端支持 macOS；SSH 载荷可运行在兼容 Unix 目标上；原生桌面控制仅支持 macOS 并依赖对应权限。

## 配置与边界

- **独立选机与 SSH 配置**：各工具的默认主机记录在 `${XDG_STATE_HOME:-~/.local/state}/<tool>/pin.json`；SSH 身份、端口和跳板完全读取用户自己的 SSH 配置，不内置机器清单。可选网段标签读取 `${XDG_CONFIG_HOME:-~/.config}/remote-host/networks.json`。
- **显式失败**：找不到必需库、远端命令或系统权限时直接报错，不会跨机器兜底，也不负责为远端安装软件。
- **权限边界**：载荷以当前用户的真实权限执行，不是安全沙箱。通知收到「请求已记录」只表示已记录，不代表已调度或已完成。

## 测试与许可

在本目录执行：

```sh
python3 -m unittest discover -s tests -q
```

MIT。见 [LICENSE](LICENSE)。
