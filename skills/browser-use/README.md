中文 | [English](README.en.md)

# browser-use

[← oh-my-harness](../../README.md)

用同一套 Cra 风格接口操作 Cra 与 Chrome：在 Python 内核中复用同一个 `Browser` 会话打开标签、读写快照、检查 CSS/控制台/网络请求、截取整页与对比 PNG，并在本机开发页拦截复现空态和 HTTP 错误。

| 浏览器 | 网页操作由谁执行 | 调试（`debug_*`）由谁执行 |
| --- | --- | --- |
| **Cra** | [Cra 官方 MCP](https://github.com/VictorKildahl/cra/blob/v0.1.53/docs/mcp.md)（首次连接需在 Cra 中授权） | [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp)（需传该 Cra 实例调试地址） |
| **Chrome** | Google Chrome DevTools MCP（需已开启远程调试的本机地址） | 同一个 Chrome DevTools MCP |

## 快速上手

### Python 技能内核

```python
# Cra：用官方 MCP 打开标签、读快照后关闭
async with skills.browser_use.cra as browser:
    opened = await browser.tab_open(url="https://example.com/")
    tab_id = opened["tabId"]
    try:
        snapshot = await browser.page_snapshot(tabId=tab_id, interactive=True)
        print(snapshot)
    finally:
        await browser.tab_close(tabId=tab_id)
```

在同一个标签上检查样式与网络请求（以本机 Cra 为例；Chrome 需开启 `--remote-debugging-port=9222`）：

```python
async with skills.browser_use.cra as browser:
    opened = await browser.tab_open(url="https://example.com/")
    tab_id = opened["tabId"]
    try:
        snapshot = await browser.page_snapshot(tabId=tab_id)
        styles = await browser.page_styles(tabId=tab_id, selector="main")
        requests = await browser.page_network(tabId=tab_id)
    finally:
        await browser.tab_close(tabId=tab_id)
```

- 每次读取 `skills.browser_use.cra` 或 `skills.browser_use.chrome` 都会新建会话，用 `async with` 固定一次并在任务内复用 `tabId`。
- 要操作已有标签时先调 `tabs_list()` 取选定项的 `id`；页面导航或状态变化后重读快照再使用新的 `ref`。发生超时时先读回原标签，再判断是否需要重试。
- 浏览器菜单、文件选择器与系统原生对话框交给 [computer-use](../computer-use/README.md)。

### 命令行与 MCP 入口

需要 Python 3.12 或更新版本（包本身仅依赖标准库），并已安装目标浏览器与官方 MCP 程序：

```sh
uv tool install ./skills/browser-use
browser-use --browser cra tabs_list
browser-use --browser chrome tools          # 离线查看内置基线工具参数 schema（Cra 会话连接后动态发现实时 tools/list）
browser-use --browser cra session           # 通过 JSON 行保持连续会话
browser-use --browser chrome --endpoint http://127.0.0.1:9222 mcp
```

- 入口详情：[Python 使用入口](PYSKILL.md) · [命令行入口](SKILL.md)
- 参考手册：[连接条件与旧版归档](references/common.md) · [工具和返回值](references/interfaces.md) · [命令行参考](references/cli.md)

<a id="two-tabs"></a>

## 归档实拍：标题和网址都相同的两个标签

旧版自管理驱动将[虚构清单](../../docs/examples/browser-task.html)打开两遍，仅在先打开的标签勾选一项；分别读回计数 `[1, 0]`，证明按开页返回的 `tabId` 绑定不会因标题和网址相同而点错标签。原版实现归档在 Git 标签 `archive/browser-use-before-mcp`。

![同一份本地清单开了两页，先开的页显示 1/3，后开的页仍为 0/3](../../docs/assets/two-tabs.png)

![旧版 browser-use 在本地示例页填写并勾选后读回结果](../../docs/assets/browser-use.gif)

- [归档版复现步骤](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/browser-use.md#two-tabs) · [浏览器控制设计](../../docs/design/browser-control.md)

## 测试与许可

```sh
uv sync --project skills/browser-use --extra test
uv run --offline --no-sync --project skills/browser-use pytest skills/browser-use/tests -q
```

MIT。见 [LICENSE](LICENSE)。
