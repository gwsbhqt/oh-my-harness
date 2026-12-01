[中文](browser-control.md) | English

# Two Tabs Share a URL. Which One Gets the Click?

Open the same local checklist twice in Chrome: identical titles, identical URLs. Check one item in the first tab, then read both counters back. The first tab reads `1/3`; the second still reads `0/3`.

![Two tabs showing the same local checklist: the first reads 1/3 and the second reads 0/3](../assets/two-tabs.png)

If an automation tool targets tabs by active focus, title, or URL prefix, a user switching tabs—or two workers inspecting the same site—sends clicks to the wrong page. Worse, if a click to “Add item” lands right before the reply drops, clicking again creates a duplicate row. [Original steps and capture](../../skills/browser-use/README.en.md#two-tabs)

## Bind Actions to `tabId` and Separate Page Control from Debugging

[`browser-use`](../../skills/browser-use/README.en.md) enforces two rules:

1. **Keep the `tabId` on one connection**: In Python, open tabs on a single `Browser` instance (or hold a stdio connection via the `mcp` subcommand), save each returned `tabId`, pass it to every snapshot, click, or network read, and close only the tabs your task created.
2. **Separate page control from DevTools inspection**: `page_snapshot(tabId=...)` routes through Cra's native MCP on Cra and translates to Google Chrome DevTools MCP on Chrome. Network and console debugging (`debug_network(tabId=...)`) routes through Chrome DevTools MCP on both (requiring an active debugging endpoint on the selected browser).

```python
async with skills.browser_use.chrome as browser:
    tab = await browser.tab_open("https://example.com/checklist")
    tab_id = tab["tabId"]
    # Even if another tab shares this URL, every call targets tab_id
    snap = await browser.page_snapshot(tabId=tab_id)
    requests = await browser.debug_network(tabId=tab_id)
```

Browser-specific features stay explicit rather than flattened: Cra owns its sidebar, spaces, and pinned tabs, so callers check `capabilities` before invoking browser-specific actions.

## Read First After a Lost Reply

Suppose a click on “Add checklist item” succeeds on the server just before the tool response times out. Never re-click blindly. Read `page_snapshot(tabId=...)` on the original tab first to verify whether the row already appeared; if that tab ID can no longer be confirmed, stop and re-resolve target identity. (The legacy daemon, SSH router, and page-recovery design is preserved under tag [`archive/browser-use-before-mcp`](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/design/browser-control.en.md).)

## Choosing the Right Browser Tool

| Tool | Best Fit | Key Strength |
| --- | --- | --- |
| **This repo's `browser-use`** | One script driving **both Cra and Chrome** | Shared page + DevTools debugging API against live local profiles |
| **`browser-use/browser-use`** | Autonomous model-planned web tasks | Built-in 1.0 `Agent`, direct CDP, and hosted Cloud browsers |
| **Vercel `agent-browser`** | Scripted shell sequences | Exact target IDs with a reusable background daemon |
| **Playwright** | Deterministic CI regression tests | Role/label locators, actionability waits, and isolated auth state |

## Tradeoffs & Boundaries

- **Shared profile means shared login state**: `tabId` isolates page actions, not cookies or local storage. Signing out in one tab signs out every other tab using that browser profile; true account isolation requires launching a separate browser instance with its own profile directory.
- **Debugging requires an explicit endpoint**: Network and console inspection only work when the chosen browser instance exposes a debugging endpoint.

## Sources & Upstream References

- Implementation & isolation: [browser-use README](../../skills/browser-use/README.en.md) · [`browser.py`](../../skills/browser-use/src/browser_use/browser.py) · [task isolation boundaries](task-isolation.en.md)
- Upstream MCPs: [Official Cra MCP](https://github.com/VictorKildahl/cra/blob/v0.1.53/docs/mcp.md) · [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp)
- Ecosystem alternatives: [Browser Use Agent](https://docs.browser-use.com/open-source/agent) · [Browser Harness](https://github.com/browser-use/browser-harness) · [Browser Use CLI](https://docs.browser-use.com/open-source/browser-use-cli) · [Browser Use Cloud](https://docs.browser-use.com/cloud/browser/playwright-puppeteer-selenium) · [Vercel agent-browser](https://github.com/vercel-labs/agent-browser/blob/v0.39.0/README.md) · [Playwright Locators](https://playwright.dev/python/docs/locators) · [Playwright Auth](https://playwright.dev/python/docs/auth)
