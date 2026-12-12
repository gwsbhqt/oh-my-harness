# 网页控制和调试 API

`skills.browser_use.cra` 每次创建一个新的 `Browser()` 会话。在同一次任务中复用取到的对象。

`Browser` 在连接 Cra 后会动态发现并按会话缓存实时 `tools/list` schema（含 `page_styles(box)`、`page_viewport`、`page_mock`、`page_screenshot(nativeResolution)`、`tab_open`/`page_navigate(captureNetwork)` 等），新增的 Cra 工具和可选参数无需等待 `browser-use` 发版即可直接校验并透传。Python 中可直接调用 `await browser.<工具名>(...)`，CLI 可通过 `browser-use tools` 在连接后列出实时工具集。Cra 直接返回原生结果；Python 和普通 CLI 会解开仅含一个 JSON 文本块的回执，截图等多块结果保留原始 MCP `content`。

## 网页控制

| 使用目的 | 工具 | 使用约定 |
|---|---|---|
| 选页、开页、显示和关闭 | `tabs_list`、`tabs_search`、`tab_open`、`tab_show`、`tab_close` | 用返回的编号指向同一页。`tab_open` 默认后台打开，可传 `splitWith` 创建分栏，或传 `windowless=True` 与视口/配色/抓包参数。关闭操作限于本会话新开的页。 |
| 定位、读取和等待 | `page_snapshot`、`page_read`、`page_wait` | 从快照选 `ref`。分页使用返回的 `nextOffset`；`page_read(ref)` 可回读本次触碰输入框后的新增文字。等待的条件必须同时成立。 |
| 交互 | `page_click`、`page_fill`、`page_type`、`page_press`、`page_hover`、`page_select`、`page_drag`、`page_scroll` | `page_fill` 表示替换，`page_type` 表示输入。`page_drag` 支持目标 `ref` 或坐标路径。 |
| 导航与弹框 | `page_navigate`、`page_history`、`page_dialog` | 正在等待用户答复的原生网页弹框使用 `page_dialog`。`page_navigate` 可选 `captureNetwork=True` 开启抓包。 |
| 页面证据与模拟 | `page_screenshot`、`page_console`、`page_network`、`page_styles`、`page_viewport`、`page_mock`、`page_evaluate` | `page_screenshot` 支持视口、`fullPage`、`ref`/`selector`、`jpeg`/`png` 与 `nativeResolution=True`；`page_console(id)` 展开完整堆栈与嵌套对象；`page_styles(ref/selector, box=...)` 零 JS 返回计算样式、CSS 级联与盒模型；`page_network(id)` 返回脱敏头、重定向链、耗时与发起方；`page_viewport` 与 `page_mock` 提供视口/深浅色仿真与回环接口模拟。 |
| 文件 | `page_upload`、`page_pdf`、`page_download`、`download_status`、`download_cancel` | 支持本机文件上传、导出 PDF 及无窗口下载管理。 |
| 侧栏和空间 | `tab_move`、`tab_update`、`folder_create`、`history_search`、`site_notes` | 按 Cra 设置、权限与用户空间执行。 |
| 同一页的连续动作 | `page_batch` | 最多 50 个 `page_` 动作，所有步骤绑定外层 `tabId`，不允许嵌套批处理。 |

### 用当前网页中的 JavaScript 读界面

Cra 设置中打开「允许代理在页面运行 JavaScript」后，`page_evaluate` 可以读取当前文档中的文字、控件状态、最终样式和布局。下面的表达式在表单按钮唯一时返回读数，调用方能看到实际匹配数量。

```javascript
(() => {
    const matches = document.querySelectorAll("form button");
    if (matches.length !== 1) return {count: matches.length};
    const button = matches[0];
    const {width, height} = button.getBoundingClientRect();
    return {count: 1, text: button.textContent.trim(), width, height,
            color: getComputedStyle(button).color};
})()
```

把表达式交给 `page_evaluate(tabId=tab, expression=...)`。成功时从 `result.value` 读取这个对象。复杂的异步状态可以用有超时的 `Promise` 观察并返回，普通文字或元素状态可直接用 `page_wait`。遇到 `BrowserError`，Python 可查看 `code`、`outcome` 和 `data`。`not_sent` 表示该动作在发出前被拒绝，`unknown` 表示结果需要复核。

## 调试与接口模拟

Cra 原生接口已覆盖手机视口与深浅色仿真（`page_viewport` / `tab_open`）、盒模型与样式级联（`page_styles(box=True)`）、原生分辨率整页内联 PNG（`page_screenshot(fullPage=True, format="png", nativeResolution=True)`）与同源回环接口模拟（`page_mock`），无需启动额外调试进程。

在 Cra 无窗口测试页上，可在 `tab_open(windowless=True, width=390, height=844, deviceScaleFactor=2, mobile=True, colorScheme="dark", captureNetwork=True)` 时一次性设好视口、暗黑模式与首屏抓包，或随后调用 `await browser.page_viewport(tabId=tab, ...)` 调整，用 `reset=True` 恢复默认尺寸。

### 本机开发页的接口测试

在 Cra 上用 `page_mock` 对当前标签的同源回环接口（`localhost`、IPv4 回环或 `[::1]`，支持 `/path` 与 `*` 通配符、可选 `method`/`headers`/`error` 断网故障）设置模拟响应，正文上限 64 KiB。

```python
await browser.page_mock(tabId=tab, action="set", url=api, status=200, body='{"items": []}')
try:
    await browser.page_click(tabId=tab, ref=refresh_button)
    await browser.page_wait(tabId=tab, text="暂无商品")
    listed = await browser.page_mock(tabId=tab, action="list")
finally:
    await browser.page_mock(tabId=tab, action="clear", url=api)
```

错误场景可传 `status=500, body='{"error": "fixture"}'` 或 `error="TimedOut"`。规则按标签页隔离生效，不传 `url` 调用 `action="clear"` 可清空当前标签的全部规则。

### 本机 PNG 差异图

```python
import base64
from pathlib import Path

before, after = Path("before.png").resolve(), Path("after.png").resolve()
img1 = await browser.page_screenshot(tabId=tab, fullPage=True, format="png", nativeResolution=True)
before.write_bytes(base64.b64decode(next(b["data"] for b in img1["content"] if b.get("type") == "image")))
# 触发需要验证的页面变化，等到界面显示预期结果，再保存第二张图。
img2 = await browser.page_screenshot(tabId=tab, fullPage=True, format="png", nativeResolution=True)
after.write_bytes(base64.b64decode(next(b["data"] for b in img2["content"] if b.get("type") == "image")))
change = await browser.compare_screenshots(baseline=str(before), current=str(after),
                                           output=str(Path("difference.png").resolve()))
```

`compare_screenshots` 可独立使用，不需要连接 Cra。返回 `changed`、`sizeMismatch`、两张图的尺寸、变化像素数 `changedPixels` 和变化范围 `bounds`。同尺寸且有变化时，传入 `output` 才写红色差异图。相同或尺寸不同均不生成图，已有文件会保留。支持 8 位非交错的灰度、灰度加透明度、RGB 和 RGBA 截图，每张至多 16,777,216 个像素。
