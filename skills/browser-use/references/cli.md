# 命令行

`browser-use --help` 列出连接选项。`browser-use tools` 连接 Cra 并输出实时工具名、说明和完整输入结构。`browser-use capabilities` 输出当前能力摘要。

## 单次命令

```sh
browser-use tabs_list
browser-use page_read '{"tabId":"实际标签编号"}'
```

末尾的 `-` 表示从标准输入读一个 JSON 参数对象。多个动作需复用页面或控件引用时，使用持续会话。

## 持续会话

```sh
browser-use session
```

每行输入一个对象，形如 `{"name":"tabs_list","arguments":{}}`。读取一行返回的 `result` 或 `error`，原样使用本次连接返回的标签编号与控件引用。关闭输入流结束会话。

## MCP 客户端

将 `browser-use` 注册为所需 MCP 客户端的 stdio 可执行文件，参数为 `["mcp"]`。通过 `initialize`、`tools/list` 和 `tools/call` 使用同一会话。

本机已保存的图片可用一次命令比较，不需要连接 Cra，例如 `browser-use compare_screenshots '{"baseline":"before.png","current":"after.png","output":"changes.png"}'`。Cra 上的 `page_viewport` 与 `page_mock` 直接通过 `tab_open` 返回的 `tabId` 在同一会话内调用。
