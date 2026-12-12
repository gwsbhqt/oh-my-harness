中文 | [English](browser-control.en.md)

# 同一个网址开了两页，点击会落在哪一页？

在 Chrome 里把同一份本地校对清单打开两次，两个标签的标题和 URL 完全相同。只在第一个标签里勾选一项后分别读回计数，先开的页面显示 `1/3`，后开的页面仍是 `0/3`。

![同一份本地清单开了两页，先开的页勾了一项显示 1/3，后开的页仍是 0/3](../assets/two-tabs.png)

如果自动化脚本按“当前活跃标签”、“页面标题”或“URL 前缀”找目标，只要用户切了一下标签或者同网址开了两页，点击就会落错地方；如果点击“添加一行”后回复恰好丢包，再盲点一次就会多插一条重复记录。[归档实拍与步骤](../../skills/browser-use/README.md#two-tabs)

## 为什么按 `tabId` 绑定连接，并把网页操作与调试拆开

[`browser-use`](../../skills/browser-use/README.md) 把所有控制动作建立在两条硬约束上：

1. **连接内保留精确 `tabId`**：在 Python 中通过同一个 `Browser` 对象（或在命令行通过 `mcp` 子命令维持持久连接）调用 `tab_open`，保存回执里的 `tabId`。后续每次快照、点击、网络抓取都必须显式传入该 `tabId`，收尾只关闭自己打开的标签。
2. **网页操作与底层调试使用统一接口**：已有 Agent 只需要知道“读哪一页、点哪个控件”，`page_snapshot(tabId=...)`、查请求与看报错（`page_network(tabId=...)`、`page_console(tabId=...)`、`page_styles(tabId=...)`）在 Cra 上直接走单进程 Cra 官方 MCP，在 Chrome 上转成 Google Chrome DevTools MCP。

```python
async with skills.browser_use.chrome as browser:
    tab = await browser.tab_open("https://example.com/checklist")
    tab_id = tab["tabId"]
    # 即使另一个标签也打开了同一 URL，后续调用只作用于 tab_id
    snap = await browser.page_snapshot(tabId=tab_id)
    requests = await browser.page_network(tabId=tab_id)
```

同时，两条路径不抹平浏览器差异：Cra 的侧栏、空间和置顶标签属于 Cra 专有能力，调用前先用 `capabilities` 核对目标支持范围，不靠猜测降级。

## 回复丢失时，先读原标签再决定是否重试

假设模型点击“添加清单项”，服务端已经写入但回执超时丢失。正确恢复顺序是先对原 `tabId` 重新读取 `page_snapshot` 核对行数是否已经变化；只有确认动作未生效，或者无法再确认原标签身份时，才决定重试或停下报错。（旧版后台服务、SSH 路由和页面恢复机制保留在 [archive/browser-use-before-mcp](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/design/browser-control.md) 标签中。）

## 什么时候选本仓库，什么时候选上游工具

| 工具 | 适用场景 | 核心优势 |
| --- | --- | --- |
| **本项目 `browser-use`** | 同一套脚本要同时驱动 **Cra 与 Chrome** | 共享网页操作 + DevTools 调试接口，直接复用本机登录态 |
| **`browser-use/browser-use`** | 让模型自主规划整条网页任务 | 自带 1.0 `Agent`、CDP 控制与 Cloud 托管浏览器 |
| **Vercel `agent-browser`** | 固定 Shell 序列脚本 | 按精确目标 ID 选页，守护进程可跨命令复用 |
| **Playwright** | 每次代码改动的回归测试套件 | 原生角色/标签定位器、自动等待可操作状态与独立 auth 状态注入 |

## 边界与注意事项

- **同配置标签共享登录状态**：`tabId` 隔离的是操作目标，不隔离 Cookie 与本地存储；在共用浏览器资料的一个标签里退出登录，会同时影响另一个任务正在使用的标签。需要隔离账号状态时，必须连接启动了独立资料目录的浏览器实例。
- **调试能力依赖调试端口**：Chrome 连接要求调用方显式指定开启了远程调试的实例；未开启调试端点时，底层网络与控制台检查不可用。

## 参考实现与上游文档

- 本仓库实现与边界：[browser-use 说明](../../skills/browser-use/README.md) · [分发入口 `browser.py`](../../skills/browser-use/src/browser_use/browser.py) · [多任务隔离边界](task-isolation.md)
- 上游接口：[Cra 官方 MCP](https://github.com/VictorKildahl/cra/blob/v0.1.53/docs/mcp.md) · [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp)
- 生态参考：[Browser Use Agent](https://docs.browser-use.com/open-source/agent) · [Browser Harness](https://github.com/browser-use/browser-harness) · [Browser Use CLI](https://docs.browser-use.com/open-source/browser-use-cli) · [Browser Use Cloud](https://docs.browser-use.com/cloud/browser/playwright-puppeteer-selenium) · [Vercel agent-browser](https://github.com/vercel-labs/agent-browser/blob/v0.39.0/README.md) · [Playwright Locators](https://playwright.dev/python/docs/locators) · [Playwright Auth](https://playwright.dev/python/docs/auth)
