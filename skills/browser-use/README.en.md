[中文](README.md) | English

# browser-use

[← oh-my-harness](../../README.en.md)

Control Cra and Chrome through one Cra-shaped API: open tabs, inspect accessibility snapshots, query CSS/console/network traffic, capture element or full-page PNGs, diff screenshots locally, and mock loopback API responses during development.

| Browser | Page controls | Debugging (`debug_*`) |
| --- | --- | --- |
| **Cra** | [Official Cra MCP](https://github.com/VictorKildahl/cra/blob/v0.1.53/docs/mcp.md) (first-use approval in Cra) | Google's [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp) (requires that Cra instance's debugging endpoint) |
| **Chrome** | Google's Chrome DevTools MCP (loopback endpoint with remote debugging enabled) | The same Chrome DevTools MCP connection |

## Quick start

### Python skill kernel

```python
# Cra: open a tab, inspect its snapshot, and close the tab you created
async with skills.browser_use.cra as browser:
    opened = await browser.tab_open(url="https://example.com/")
    tab_id = opened["tabId"]
    try:
        snapshot = await browser.page_snapshot(tabId=tab_id, interactive=True)
        print(snapshot)
    finally:
        await browser.tab_close(tabId=tab_id)
```

Debug network requests in the same tab (using a running Chrome instance with `--remote-debugging-port=9222`; for Cra debugging, pass `"cra"` and that instance's debugging `endpoint`, and allow page JavaScript tools in Cra so the debugger can verify tab identity):

```python
async with skills.browser_use.Browser("chrome", endpoint="http://127.0.0.1:9222") as browser:
    opened = await browser.tab_open(url="https://example.com/")
    tab_id = opened["tabId"]
    try:
        snapshot = await browser.page_snapshot(tabId=tab_id)
        requests = await browser.debug_network(tabId=tab_id)
    finally:
        await browser.tab_close(tabId=tab_id)
```

- Each attribute access (`skills.browser_use.cra` / `.chrome`) opens a fresh session; hold one with `async with` and reuse `tabId` across calls.
- To inspect an existing tab, call `tabs_list()` and pick its `id`. Re-read snapshots after navigation or UI changes before reusing `ref`, and read the page back after timeouts before retrying.
- Use [computer-use](../computer-use/README.en.md) for browser menus, file pickers, and native OS dialogs.

### CLI and stdio MCP

Requires Python 3.12 or newer (stdlib only at runtime), the target browser, and its official MCP server:

```sh
uv tool install ./skills/browser-use
browser-use --browser cra tabs_list
browser-use --browser chrome tools          # print shared input schemas offline
browser-use --browser cra session           # JSON-lines persistent session
browser-use --browser chrome --endpoint http://127.0.0.1:9222 mcp
```

- Entry guides: [Python guide](PYSKILL.md) · [CLI guide](SKILL.md)
- References: [Connection & archive notes](references/common.md) · [Tool contract](references/interfaces.md) · [CLI reference](references/cli.md)

<a id="two-tabs"></a>

## Archived capture of two tabs with the same title and URL

The previous self-managed driver opened the [fictional checklist](../../docs/examples/browser-task.html) in two tabs and checked a box only in the first. Reading both counters returned `[1, 0]`, showing `1/3` and `0/3` because binding by `tabId` targets the exact page even when title and URL match. The archived driver is tagged at `archive/browser-use-before-mcp`.

![Two tabs showing the same local checklist: the first reads 1/3 and the second reads 0/3](../../docs/assets/two-tabs.png)

![Archived browser-use filling and checking a box on a local example page and reading back the result](../../docs/assets/browser-use.gif)

- [Archived reproduction steps](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/browser-use.en.md#two-tabs) · [Browser control design](../../docs/design/browser-control.en.md)

## Tests and license

```sh
uv sync --project skills/browser-use --extra test
uv run --offline --no-sync --project skills/browser-use pytest skills/browser-use/tests -q
```

MIT. See [LICENSE](LICENSE).
