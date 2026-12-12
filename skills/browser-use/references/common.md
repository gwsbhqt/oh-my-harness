# 使用条件

## Cra

在 Cra 设置的「Agents」选项中开启允许本地代理控制。命令行默认查找安装的 Cra，使用当前本机用户的 Cra 套接字。另一个资料或测试实例可用 `--cra-executable` 和 `--cra-socket` 明确指定。Python 对应 `cra_executable` 和 `cra_socket`。

Cra 全程走单进程原生 MCP 连接，日常控制与调试（样式、网络、视口、模拟响应、原生分辨率截图）均不要求启用浏览器远程调试。

## 页面和文件的归属

Cra 的标签归属由 Cra 管理。保留本次连接取得的 `tabId` 和 `ref`。退出前显式关闭自建标签。多个标签可同时使用相同网址和标题。

## 恢复旧版本

公开 Git 标签 `archive/browser-use-before-mcp` 保存了早期浏览器自管理驱动的完整目录、测试和使用说明，可在独立 Git 工作树中查看。
