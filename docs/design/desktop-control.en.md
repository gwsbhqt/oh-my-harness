[中文](desktop-control.md) | English

# Which Window Gets the Click on a Shared Mac?

Two TextEdit windows are open, both titled “Draft.” You are typing in the left window while an assistant is told to click Preview in the right one. Even if the assistant screenshots the right window and computes exact coordinates, switching focus a millisecond before the click sends the pointer event straight into your draft—or drops half a sentence into the wrong document.

[`computer-use`](../../skills/computer-use/README.en.md) solves this by binding every handle to a process generation and system window ID, acting through macOS Accessibility controls instead of raw coordinates whenever possible, and rechecking focus on event-driven paths to report **`not_sent`** versus **`unknown`** rather than guessing.

![A single TextEdit window with three checklist items, the first two marked complete in turn](../assets/computer-use.gif)

*Captured from a real TextEdit window: reading a three-item fictional checklist, flipping the first two lines from `[ ]` to `[x]`, and reading the text back (retains the tool's earlier name).*

## Three Implementations of “Computer Use”

| Tool | Execution Surface | Best Fit |
| --- | --- | --- |
| **Anthropic Computer Use Demo** | Resettable Linux X11 container + VNC | Studying vision-based coordinate grounding on a dedicated desktop |
| **Peekaboo** | Local macOS CLI / MCP / menu-bar app | Standalone Mac automation with guided permissions and MCP support |
| **This repo's `computer-use`** | Swift + Python window handles for a **shared Mac** | Long tasks holding stateful window bindings alongside a live human user |

## Three Identity Layers Instead of Guessing Coordinates

Following the observe-then-act-by-reference pattern from OpenAI Codex Computer Use, [`computer-use.swift`](../../skills/computer-use/bin/computer-use.swift) returns Accessibility control trees by default (with an optional window screenshot) and enforces three identity checks:

1. **Window identity (`windowId`, `bundleId`, `pid`, `processStartTime`)**: A handle captures both the system window number and process generation. Relaunching the app, closing the window, or opening a second identically named “Draft” invalidates the handle instead of silently matching by title.
2. **Control identity (`role`, `identifier`)**: Numbered controls are scoped to a snapshot. If layout shifts, the tool re-resolves only by matching `(role, identifier)` inside the bound window—never by label alone. Controls supporting `AXPress` execute directly without moving the mouse cursor; right-click invokes the Accessibility menu action first (TextEdit ignores synthetic background right-clicks) and fails loudly if unavailable.
3. **Screen points & occlusion checks**: Window-ID captures read beneath overlapping windows (a failed bound capture returns an error instead of falling back to a screen rectangle). Explicit global mouse mode verifies the app under the cursor, the bound window, and the topmost window owner at that point—refusing any click occluded by another app.

## Focus Races: `not_sent` vs. `unknown`

A person at the keyboard can switch windows between any two checks. When typing into a bound window, the Swift text sender verifies the frontmost app, focused window, and whether the focused element still belongs to that window:

```text
Focus lost before first key  ──▶  returns `not_sent` (zero keys delivered; safe to retry)
Focus lost mid-sequence      ──▶  stops immediately, returns `unknown` (re-read window before retrying)
```

Verify the exact stop boundaries locally with the Swift sender and a synthetic key receiver (feeding `A中😀`):

```sh
uv run --no-sync --project skills/computer-use python -B -m unittest discover \
  -s skills/computer-use/tests -p test_native.py -k text_focus_change
```

The suite confirms an empty key log when focus leaves before key 1, and a single key-down/key-up pair when focus leaves right after the first character.

## Tradeoffs & Boundaries

- **Private SkyLight SPI dependency**: Targeted click and synthetic focus simulation adapt two Swift files from `iFurySt/open-codex-computer-use` (crediting Cua Driver and yabai). Because they call private macOS SkyLight interfaces, macOS OS updates can break background pointer paths.
- **Custom-drawn canvases**: Buttons painted directly onto a canvas without Accessibility nodes are visible in screenshots yet cannot be pressed in the background.
- **Multiple inputs in one window**: Focus verification checks window membership, so two text fields inside the same window both pass the window check.

## Sources & Upstream References

- Component & provenance: [computer-use README](../../skills/computer-use/README.en.md) · [design notes](../../skills/computer-use/references/maintenance.md#设计来源) · [vendored notes](../../skills/computer-use/VENDORED.md) · [third-party notices](../../skills/computer-use/THIRD_PARTY_NOTICES.md)
- Implementation & tests: [Swift executor](../../skills/computer-use/bin/computer-use.swift) · [Python handles](../../skills/computer-use/src/computer_use/elements.py) · [native boundary tests](../../skills/computer-use/tests/test_native.py) · [handle contract tests](../../skills/computer-use/tests/test_contract.py) · [task isolation](task-isolation.en.md)
- Upstream: [Peekaboo](https://github.com/openclaw/Peekaboo/blob/v4.9.9/README.md) · [Anthropic Computer Use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool) · [SkyLightSPI.swift](https://github.com/iFurySt/open-codex-computer-use/blob/93b817501e0b9fa04fba155face2630bfcd0322e/packages/OpenComputerUseKit/Sources/OpenComputerUseKit/SkyLightSPI.swift)
