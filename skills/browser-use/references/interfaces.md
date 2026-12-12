# 网页控制和调试 API

`skills.browser_use.cra` 和 `skills.browser_use.chrome` 每次分别创建一个 `Browser("cra")` 和 `Browser("chrome")`。在同一次任务中复用取到的对象。若需连接指定的实例，可用 `Browser("chrome", endpoint=...)`。

`Browser("cra")` 在连接 Cra 后会动态发现并按会话缓存实时 `tools/list` schema，新增的 Cra 工具和可选参数无需等待 `browser-use` 发版即可直接校验并透传。未连接时可先通过 `await browser.call("新工具", ...)` 触发发现，连接后即可直接用 `browser.<新工具>(...)`、并在 `browser.tools()` 与 `browser.capabilities()` 中查看。

`Browser("chrome")`、`Browser.tools()` 静态调用与离线 CLI `tools` 使用内置基线定义。`capabilities` 按所选浏览器报告具有实现的操作。某个工具的个别选项仍可能受浏览器限制。

## 网页控制

内置基线包含 37 个控制接口（对应 Cra `0.1.70` 原生 MCP 约定，含 `page_styles(box)`、`page_viewport`、`page_mock`、`page_screenshot(nativeResolution)`、`tab_open`/`page_navigate(captureNetwork)` 等）；`Browser("cra")` 连接后以 Cra 实时 `tools/list` 为准。Cra 直接返回原生结果。Python 和普通 CLI 会解开仅含一个 JSON 文本块的回执。截图等多块结果保留原始 MCP `content`。MCP 服务向客户端提供标准 `tools/call` 回执。

| 使用目的 | 工具 | 使用约定 |
|---|---|---|
| 选页、开页、显示和关闭 | `tabs_list`、`tabs_search`、`tab_open`、`tab_show`、`tab_close` | 用返回的编号指向同一页。`tab_open` 默认后台打开，可传 `splitWith` 创建分栏。Chrome 的已有页可从列表选用；分栏与搜标签仅 Cra 可用。关闭操作限于本会话新开的页。 |
| 定位、读取和等待 | `page_snapshot`、`page_read`、`page_wait` | 从快照选 `ref`。Google 控件标识在当前会话内转换为页面引用。分页使用返回的 `nextOffset`；Cra 下 `page_read(ref)` 可回读本次触碰输入框后的新增文字。等待的条件必须同时成立。 |
| 交互 | `page_click`、`page_fill`、`page_type`、`page_press`、`page_hover`、`page_select`、`page_drag`、`page_scroll` | Chrome 使用 Google 官方输入工具。原生鼠标滚轮、`page_drag(path)` 和其他未提供的选项会明确拒绝。`page_fill` 表示替换，`page_type` 表示输入。 |
| 导航与弹框 | `page_navigate`、`page_history`、`page_dialog` | 正在等待用户答复的原生网页弹框使用 `page_dialog`。Chrome 导航遇到离页确认时尽量保留原页并报告。 |
| 页面证据与模拟 | `page_screenshot`、`page_console`、`page_network`、`page_styles`、`page_viewport`、`page_mock`、`page_evaluate` | 两端统一控制：`page_screenshot` 支持视口、`fullPage`、`ref`/`selector` 与 `jpeg`/`png`（Cra 支持 `nativeResolution=true` 原始分辨率 PNG）；`page_console(id)` 展开完整堆栈与嵌套对象；`page_styles(ref/selector, box=...)` 零 JS 返回计算样式、CSS 级联与盒模型；`page_network(id)` 返回脱敏头、重定向链、耗时与发起方。Cra 原生支持 `page_viewport` 与 `page_mock`；Chrome 另提供性能轨迹与堆快照。 |
| 文件 | `page_upload`、`page_pdf`、`page_download`、`download_status`、`download_cancel` | Chrome 的同机上传有文件系统前提。Cra 的无窗口下载、导出 PDF 及下载管理仅在 Cra 侧可用。 |
| 侧栏和空间 | `tab_move`、`tab_update`、`folder_create`、`history_search`、`site_notes` | Cra 根据其设置、权限和用户的空间执行。Chrome 对这些浏览器专用语义返回 `unsupported`。 |
| 同一页的连续动作 | `page_batch` | 最多 50 个 `page_` 动作，所有步骤绑定外层 `tabId`，不允许嵌套批处理。一步失败后，保留已经完成的步骤并标记余项。 |

Chrome 控制使用官方 [Chrome DevTools MCP 1.13.0](https://github.com/ChromeDevTools/chrome-devtools-mcp/blob/chrome-devtools-mcp-v1.13.0/docs/tool-reference.md)。Google 的页号和控件编号属于该连接。browser-use 保留会话内的对应关系，网页重绘或连接更换后无法确认原节点时会报错。Chrome 的普通标签页不具备 Cra 空间、独立无窗口标签或手动接管的原生语义。Google 读取正文和等待 DOM 时使用页面的执行环境，Cra 原生读取可以使用隔离的执行环境。

### 用当前网页中的 JavaScript 读界面

Cra 设置中打开「允许代理在页面运行 JavaScript」后，`page_evaluate` 可以读取当前文档中的文字、控件状态、最终样式和布局。普通 Cra 操作使用原生 MCP。下面的表达式在表单按钮唯一时返回读数，调用方能看到实际匹配数量。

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

把表达式交给 `page_evaluate(tabId=tab, expression=...)`。成功时从 `result.value` 读取这个对象。复杂的异步状态可以用有超时的 `Promise` 观察并返回，普通文字或元素状态可直接用 `page_wait`。点击、填写和键盘输入使用 `page_click`、`page_fill` 和 `page_press`。

网页刷新或导航到新文档会清除旧文档上的观察器。跨来源的 iframe 和样式表受浏览器同源规则限制，而 `page_styles` 可在无需页面 JS 的情况下直接读取计算样式、级联覆写标记、来源行号与跨域样式表规则（`ref` 支持开放 Shadow DOM 与同源 iframe）。页面脚本运行时，载入当前文档的请求已经发出。脚本可以给随后由它发起的请求加测试标记。

在隔离测试页上，Google 调试器给已绑定标签预设的请求头，可以随下一次导航的首个文档请求发出。另一来源的图片和后续导航也收到该标记，显式清除后才消失。这个验证使用无敏感信息的标记。设置请求头仅在独立的 Google 调试连接上验证，尚未作为 browser-use 接口发布。 官方的域名白名单会连其他来源的子资源一起拦截。目前缺少只给目标来源加标记、同时允许其他来源资源照常加载的上游选项。

### Chrome 输入的具体范围

Chrome 支持能对应 Google 无障碍控件的 `ref` 或唯一 CSS，左键单击和双击，也支持用当前截图的坐标点击。元素悬停、填写普通输入框和可编辑区域、发送按键、按值或文字选择原生单选下拉框、在两个控件间拖放，均使用 Google 的输入工具。覆盖目标的浮层、焦点被别的输入框抢走或引用失效时，先核对状态再操作。

Chrome 的 `humanize`、带修饰键的点击、右击、中击、三击、坐标悬停、像素滚轮和自定义下拉组件无法兑现相同动作时会明确报错。上传针对能确切定位的文件控件，每次 1 到 8 个普通文件，每个不超过 16 MiB，合计不超过 64 MiB。动作回执中的写请求来自前后两次观察期间的同页请求，同时发生的独立请求也可能出现在其中。

成功的动作回执表示对应输入已执行。Chrome 对支持的动作在前后分别观察能取得的控件、网页和网络记录。两端可观察的请求及事件并不总是相同。读回业务结果再判断提交是否成功。遇到 `BrowserError`，Python 可查看 `code`、`outcome` 和 `data`。`not_sent` 表示该动作在发出前被拒绝。`unknown` 表示结果需要复核。MCP 错误通过 `isError` 报告。保留原始错误块才能看见批处理中的部分结果。

## 调试

Cra 原生接口已覆盖手机视口与深浅色仿真（`page_viewport` / `tab_open`）、盒模型与样式级联（`page_styles(box=True)`）、原生分辨率整页内联 PNG（`page_screenshot(fullPage=True, format="png", nativeResolution=True)`）与同源回环接口模拟（`page_mock`），无需启动第二调试进程。

仅 `Browser("chrome")` 保留了依赖 Chrome DevTools MCP 的性能与内存诊断工具（调用均传 `tabId`）：

| 动作 | 主要参数 | 结果 |
|---|---|---|
| `debug_trace_start` | `tabId`，可选 `reload`、`autoStop`、`ignoreCache`、`filePath` | （仅 Chrome）启动性能记录。自动停止时可同时传入 `filePath` |
| `debug_trace_stop` | `tabId`，可选 `filePath` | （仅 Chrome）停止记录，返回摘要，可写文件 |
| `debug_heap_snapshot` | `tabId`、`filePath` | （仅 Chrome）从目标页采集并保存内存快照 |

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

`compare_screenshots` 也可独立使用，不需要连接浏览器。返回 `changed`、`sizeMismatch`、两张图的尺寸、变化像素数 `changedPixels` 和变化范围 `bounds`。同尺寸且有变化时，传入 `output` 才写红色差异图。相同或尺寸不同均不生成图，已有文件会保留。 支持 8 位非交错的灰度、灰度加透明度、RGB 和 RGBA 截图。每张至多 16,777,216 个像素，超过限制会明确报错。
