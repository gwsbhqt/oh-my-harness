[中文](CHANGELOG.md) | English

# Changelog

## Unreleased

- Overhauled documentation and visual assets: redesigned the root README around the three core failure modes, dual-host architecture, 48-turn measured results, and 3-track quickstarts; consolidated redundant `docs/` stubs into each component's canonical README; added light/dark adaptive SVG diagrams.
- Extracted `python-repl-core` as the shared Prime kernel client, bounded output preview, snapshot recovery, and Python skill runtime powering both `dsh-python-repl` and `agy-python-repl`.
- Added `--notify agy:<conversation>` for Antigravity-to-DSH handoffs to report question, completion, or cancellation states back to the originating conversation, plus `agy-use --wait-receipt` for compact step receipts.
- Unified `browser-use` across Cra (native MCP) and Chrome (Chrome DevTools MCP); the pre-MCP implementation remains archived at [archive/browser-use-before-mcp](https://github.com/gwsbhqt/oh-my-harness/blob/archive/browser-use-before-mcp/docs/browser-use.en.md).
- Added `shot-sheet` for local screenshot contact sheets, before/after comparisons, numbered box annotations, and GIF/video frame extraction (`--label-position below` places captions underneath panels).
- Added zero-dependency `pnpm run check:public` (verifying local links, anchors, MIT manifests, and sensitive patterns) and automatic plugin discovery in CI with explicit macOS/Linux test boundaries.
- Fixed Bash background output completeness checks and `dsh-use` package manifest checks to exclude Python caches and surface shared log paths.

## 0.1.0

### Added

- `dsh-python-repl`: persistent Prime-backed Python execution for DeepSeek Harness with cross-turn variables, snapshots, `tools` bridging, and trusted Python skills.
- `dsh-use`: running-instance DSH control via Unix socket, CLI, Python API, and MCP with dispatch receipts, settled waits, `dsh-supervise`, and notifications.
- `browser-use`, `computer-use`, and `remote-host`: explicit tab-ID, macOS window-handle, and pinned SSH device operations.
- `dsh-monitor` and `dsh-guard`: producer-driven session wakeups and stream anomaly guards for repetition, whitespace, oversized args, and fake-done turns.
- Context and host runtime plugins: `dsh-compaction-bound`, `dsh-message-tidy`, `dsh-image-cap`, `dsh-history-cap`, `dsh-session-link`, `dsh-grep-scope`, `dsh-prompt-prefix`, `dsh-runtime`, `dsh-doctor`, `dsh-settings`, `dsh-session-tidy`, and `dsh-session-ui`.
- Seven architecture design essays, deterministic offline benchmarks (`benchmarks/results.json`), and community governance docs.
