[中文](task-isolation.md) | English

# Task Isolation Is a Set of Boundaries, Not a Second Desktop

Worker A is inspecting `https://example.com`, Worker B is editing another page in the same browser, a human is typing in a native Mac app, and Worker C is deploying over SSH.

Giving each worker its own DSH conversation and Git worktree is necessary, but nowhere near sufficient. **Session boundaries stop at the model transcript**: browser cookies, desktop focus, local OS credentials, and remote files remain shared mutable state. One untargeted click, one blind retry after a dropped reply, or two workers overwriting the same remote config collides immediately.

[`browser-use`](../../skills/browser-use/README.en.md), [`computer-use`](../../skills/computer-use/README.en.md), and [`remote-host`](../../skills/remote-host/README.en.md) enforce explicit boundaries across all three shared surfaces:

| Surface | Isolation & Identity Mechanism | Residual Shared State (Hard Boundary) |
| --- | --- | --- |
| **Browser (`browser-use`)** | Connection-scoped `tabId`; tasks close only tabs they opened | Auth cookies and site storage within the same browser profile |
| **Native Mac (`computer-use`)** | Process generation + window handle; task leases for apps, per-window short locks for browsers, shared input lock + focus recheck | Single OS foreground and user's ability to switch focus anytime |
| **Remote Host (`remote-host`)** | Shared target resolver + SSH transport; explicit target wins; conditional writes verify expected SHA-256 | Real filesystem and execution permissions of the authenticated account |

## 1. Browsers: Isolate `tabId`, Not Profiles

Two tasks opening the same URL can each hold their own `tabId` from `tab_open`, isolating snapshots, clicks, and DevTools network reads on their respective connections (`tabs_list()` discovers existing tabs; borrowed tabs stay open while task-created tabs are closed explicitly via `tab_close(tabId=...)`). [Two-tab capture & steps](../../skills/browser-use/README.en.md#two-tabs)

However, **`tabId` does not isolate accounts**: tabs inside the same Chrome or Cra profile share cookies and session storage. Signing out in one tab logs out the other; isolating credentials requires launching a separate browser instance with its own profile directory.

## 2. Native Desktop: Leases, Window Handles, and Input Locks

There is only one real macOS foreground, and Accessibility / Screen Recording permissions belong to the host process. [`computer-use.swift`](../../skills/computer-use/bin/computer-use.swift) narrows races by app category:

- **Non-browser apps**: Tracked by task ownership with rotating lease tokens; handoff or release invalidates stale leases immediately (verified in [`test_contract.py`](../../skills/computer-use/tests/test_contract.py) across competing tasks, windows, and expired leases).
- **Shared browser windows**: Bind per-window handles with short per-command locks so two tasks can automate different windows without locking the whole browser.
- **Keyboard, paste, and pointer events**: Acquire a shared desktop-input lock; long typing rechecks the frontmost app and focused window continuously, halting immediately and reporting `not_sent` vs. `unknown` if focus changes.

## 3. Remote Hosts: SSH Is Transport, Not a Sandbox

`computer-use`, `remote-host`, and `dsh-use` share [`target.py`](../../skills/_shared/agentkit/remote/target.py) and [`ssh.py`](../../skills/_shared/agentkit/remote/ssh.py). An explicit target always overrides defaults, bound desktop objects stay pinned to their original machine, and unknown aliases or missing remote tools fail loudly.

Crucially, **SSH runs with the authenticated account's real privileges**. Two workers on the same account can overwrite the same file. [`copy-verify.md`](../../skills/remote-host/references/copy-verify.md) therefore stages writes before placement and uses expected SHA-256 checks on conditional replacements to catch concurrent edits.

## Observe Before Retrying Uncertain Actions

Timeouts never roll back clicks, keystrokes, or remote writes. After any uncertain mutation, inspect the original target before retrying:

- **Browser**: Re-read `page_snapshot(tabId=...)` on the original tab to see if the row was already added.
- **Desktop**: Re-read the bound window's text to verify which characters landed.
- **Remote host**: Verify transferred bytes/SHA-256 and service health rather than relying on subprocess exit `0`.

## Sources & Tests

- Components & rules: [browser-use](../../skills/browser-use/README.en.md) · [computer-use](../../skills/computer-use/README.en.md) · [desktop rules](../../skills/computer-use/references/common.md) · [remote-host](../../skills/remote-host/README.en.md) · [transport rules](../../skills/remote-host/references/transport.md)
- Implementation: [`target.py`](../../skills/_shared/agentkit/remote/target.py) · [`ssh.py`](../../skills/_shared/agentkit/remote/ssh.py) · [`browser.py`](../../skills/browser-use/src/browser_use/browser.py) · [Swift executor](../../skills/computer-use/bin/computer-use.swift)
- Verification & related notes: [handle contract tests](../../skills/computer-use/tests/test_contract.py) · [archived task isolation](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/design/task-isolation.en.md) · [browser control](browser-control.en.md) · [desktop control](desktop-control.en.md)
