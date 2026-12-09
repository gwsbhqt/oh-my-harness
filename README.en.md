[中文](README.md) | English

# oh-my-harness

Persistent Python kernels, multi-session orchestration, bounded context hygiene, and standalone device skills for [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) and Antigravity.

[![CI](https://github.com/gwsbhqt/oh-my-harness/actions/workflows/ci.yml/badge.svg)](https://github.com/gwsbhqt/oh-my-harness/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Try It in 2 Minutes](#try-it-in-2-minutes) · [Measured Impact](#measured-impact) · [What's Inside](#whats-inside) · [Engineering Notes](#engineering-notes) · [Docs](docs/README.en.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/hero-dark.en.svg">
  <img src="docs/assets/hero-light.en.svg" alt="oh-my-harness overview: DeepSeek Harness and Antigravity sharing persistent Python kernels, multi-session orchestration, bounded context, and device skills">
</picture>

## Why this exists

Long-running agent sessions usually fail in three predictable ways:

1. **Raw tool outputs blow up context.** Dumping 10,000 log lines or multi-megabyte diffs into chat burns cached input budget and forces the model to spend attention on filtering that code handles in milliseconds.
2. **Single-session loops stall or forget.** As transcripts grow, compaction drops early constraints, streams occasionally loop or false-complete, and one stuck session takes the whole task down with it.
3. **Browser and desktop clicks hit the wrong target.** When two tabs share a title or two windows are both named "Draft," coordinate clicking turns into a race against whoever is typing.

Keep full intermediate objects in kernel memory and return only the answer and verifiable samples:

```python
# Turn 1 — 10,000 log rows stay in memory; chat receives 87 est. tokens
rows = [json.loads(line) for line in Path("app.log").read_text().splitlines()]
errors = [r for r in rows if r["status"] >= 500]
len(errors), {s: sum(1 for r in errors if r["service"] == s) for s in {"catalog", "checkout", "search"}}
```

```python
# Turn 2 — follow-up reuses `errors` directly without re-reading the file
sorted(errors, key=lambda r: r["latency_ms"], reverse=True)[:3]
```

## Measured Impact

### Python REPL Evolution Across Commits

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/repl-evolution-dark.en.svg">
  <img src="docs/assets/repl-evolution-light.en.svg" alt="Python REPL evolution across commits: top-level tool calls, cache-read tokens, output tokens, and cumulative wall time all improve across iterations">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/benchmark-impact-dark.en.svg">
  <img src="docs/assets/benchmark-impact-light.en.svg" alt="Four-panel measured impact: DSH 48-turn pass rate and output tokens, Antigravity 48-turn tool calls and cached input, 10K-row data locality, and 10K-message bounded compaction">
</picture>

| Benchmark | Baseline | With Harness | Delta | Notes |
| --- | --- | --- | --- | --- |
| DSH 48-turn suite ([round-002](benchmarks/python-repl/results/round-002/README.md)) | 42/48 (Billing 11/16 · Upgrade 15/16) | **48/48** (16/16 across all 3 tracks) | **+6 turns**, 1st-try pass 1 → 29 | Output tokens **158K → 109K (-31%)**, input **-14%** |
| Antigravity 48-turn ([round-005](benchmarks/python-repl/results/round-005/README.md)) | 48/48 (273 calls · 8 errors · 1,175s) | **48/48** (**120** calls · **0 errors** · **906s**) | Calls **-56%**, errors **-100%**, wall time **-23%** (**-45% vs v1**) | Cache-read **18.0M → 7.98M (-56%)**, output **-30%** |
| 10K-row data locality ([results.json](benchmarks/results.json)) | 494,025 est. tokens raw dump | 87 est. tokens Python summary | **-99.98%** | Deterministic offline estimator |
| 10K-message compaction ([results.json](benchmarks/results.json)) | Unbounded verbatim grows to 3.62M chars | `dsh-compaction-bound` holds at **~10.6K chars** | Flat cap (~2,650 est. tokens) | Retains recent tail + full user-message index |

Full turn-by-turn transcripts, offline dashboard, and reproduction scripts live in [benchmarks/](benchmarks/README.en.md) and [long-horizon eval records](benchmarks/python-repl/results/README.md).

## Try It in 2 Minutes

Pick the track that matches your host or workflow.

### Track A: Standalone CLI skills (any agent or shell)

Requires [uv](https://docs.astral.sh/uv/) (Python 3.12+ for `browser-use` / `computer-use`, Python 3.10+ for `remote-host` / `shot-sheet`):

```sh
uv tool install ./skills/shot-sheet
uv tool install ./skills/browser-use
uv tool install ./skills/computer-use   # macOS only, requires Xcode CLT
uv tool install ./skills/remote-host

shot-sheet --help
browser-use --browser chrome tools
computer-use --local capabilities --json
remote-host hosts
```

### Track B: Antigravity (`agy-python-repl`)

Bundle a self-contained plugin copy, validate strictly, and install:

```sh
bundle_dir="$(mktemp -d)" &&
sh agy-python-repl/scripts/bundle.sh "$bundle_dir" &&
agy plugin validate "$bundle_dir" --strict &&
agy plugin install "$bundle_dir"
```

Open a fresh desktop conversation, run `samples = [3, 5, 8]; len(samples)` in cell 1, then `sum(samples)` in cell 2. Returning `3` and `16` confirms kernel persistence. See [agy-python-repl](agy-python-repl/README.en.md).

### Track C: DeepSeek Harness (`dsh-*` plugins, archived)

> [!NOTE]
> All `dsh-*` plugins and shared plugin build tooling are retired and archived under [`archive/`](archive/README.en.md) (tag `archive/dsh-plugins-2026-12`); active development continues on `agy-python-repl`, `python-repl-core`, `agy-bridge`, `monitor-core`, and `skills/`.

Requires macOS, Node.js `^22.19.0 || >=24.0.0`, pnpm, and uv. Build and verify the plugin from the repo root:

```sh
pnpm --dir archive/dsh-python-repl install --frozen-lockfile
pnpm --dir archive/dsh-python-repl run check
```

Add `dsh-python-repl` (and optionally `dsh-use`, `dsh-monitor`, `dsh-compaction-bound`, `dsh-guard`, etc.) as `link:` dependencies and `dsh.profile.bundles` in your DSH profile `package.json`, run `dsh plugin --profile <name> install`, and restart DSH. See [Getting Started](docs/getting-started.en.md) for the full profile snippet.

## What's Inside

Components are organized in four tiers and installed individually:

### 1. Persistent Python Core

| Component | Role | Docs |
| --- | --- | --- |
| **python-repl-core** | Shared Prime kernel client, bounded preview, snapshot recovery, and skill loader | [README](python-repl-core/README.en.md) |
| **dsh-python-repl** | Replaces DSH's TS PTC runner with persistent Python, snapshots, and host tool bridge | [README](archive/dsh-python-repl/README.en.md) |
| **agy-python-repl** | Antigravity MCP workbench with Kernel Inspector and `PreToolUse` shell/skill/destructive-command guards | [README](agy-python-repl/README.en.md) |
| **monitor-core** | Host-agnostic pure-stdlib background process monitoring runtime with line streaming, flood filtering, and file-locked inbox | [README](monitor-core/README.en.md) |
| **agy-bridge** | Antigravity App Bridge Sidecar, six `monitor*` MCP tools, and inbox hooks | [README](agy-bridge/README.en.md) |

### 2. Multi-Session & Event Loops

| Component | Role | Docs |
| --- | --- | --- |
| **dsh-use** | Local socket, CLI, Python API, and MCP server for dispatch receipts, settled waits, and notices (includes `dsh-supervise`) | [README](archive/dsh-use/README.en.md) |
| **agy-use** | Antigravity desktop session skill with local/remote SSH (`-H/--host`), completion callbacks (`--notify`), AGY Monitor control, and `doctor`/`restart` | [Skill Guide](agy-bridge/skills/agy-use/SKILL.md) |
| **dsh-monitor** | Producer-driven background event wakeups so agents watch builds and logs without polling | [README](archive/dsh-monitor/README.en.md) |
| **dsh-session-link** | Compact cross-session pointers that fetch turns and search hits on demand | [README](archive/dsh-session-link/README.en.md) |

### 3. Context Hygiene & Runtime Stability

| Component | Role | Docs |
| --- | --- | --- |
| **dsh-compaction-bound** | Bounded compaction keeping a fixed verbatim tail and capped user-message index | [README](archive/dsh-compaction-bound/README.en.md) |
| **dsh-guard** | Stream guard for repetition, whitespace, oversized args, and fake-done turns plus goal brakes | [README](archive/dsh-guard/README.en.md) |
| **dsh-message-tidy** | Provenance tags on reminders, task-named background jobs, and diff-only config updates | [README](archive/dsh-message-tidy/README.en.md) |
| **dsh-image-cap** | Downscales oversized attachments and caps per-turn image counts before model requests | [README](archive/dsh-image-cap/README.en.md) |
| **dsh-history-cap** | Paginates long session transcripts in the UI without altering model context | [README](archive/dsh-history-cap/README.en.md) |
| **dsh-grep-scope** | Adds an `all` search scope covering hidden/ignored files and surfaces unreadable paths | [README](archive/dsh-grep-scope/README.en.md) |
| **dsh-prompt-prefix** | Pins instructions, skill catalogs, and memory blocks in stable order for prefix caching | [README](archive/dsh-prompt-prefix/README.en.md) |
| **dsh-runtime** | Restores login-shell environment on desktop launch and preserves symlinks on config save | [README](archive/dsh-runtime/README.en.md) |
| **dsh-doctor** | Pre-restart diagnostics for profile dependencies, build manifests, and isolated startup | [README](archive/dsh-doctor/README.en.md) |
| **dsh-settings** | Unified settings pane with shared draft/discard/save controls for presets, skills, and quick replies | [README](archive/dsh-settings/README.en.md) |
| **dsh-session-tidy** | Bulk-archives finished one-off workspace sessions with undoable archive support | [README](archive/dsh-session-tidy/README.en.md) |
| **dsh-session-ui** | Live active jobs, clickable file paths, stall diagnostics, and one-click session ID copy | [README](archive/dsh-session-ui/README.en.md) |

### 4. Device & Media Skills

| Skill | Role | Docs |
| --- | --- | --- |
| **browser-use** | Shared page and DevTools API across Cra (native MCP) and Chrome (DevTools MCP) | [README](skills/browser-use/README.en.md) |
| **computer-use** | Targeted macOS Accessibility and input via local Swift runner | [README](skills/computer-use/README.en.md) |
| **remote-host** | Explicit SSH host selection, verified file transfer, and remote jobs | [README](skills/remote-host/README.en.md) |
| **shot-sheet** | Local screenshot contact sheets, before/after diffs, annotations, and video/GIF frame extraction | [README](skills/shot-sheet/README.en.md) |
| **_shared** | Shared SSH transport, target pinning, and CLI adapter used by device skills | [README](skills/_shared/README.en.md) |

## Engineering Notes

Seven design essays unpack the architecture and tradeoffs directly against source files:

- [Keep the data in Python, put the evidence in the conversation](docs/design/python-data-locality.en.md) — Why programmatic tool calling needs cross-turn variables and snapshots.
- [A controller and a worker need receipts, state, and an acceptance boundary](docs/design/controller-worker.en.md) — Replacing single-session brute force with receipts, non-blocking wakeups, and independent verification.
- [Three generations of context compaction](docs/design/three-generations-of-compaction.en.md) — Moving from prompt heuristics and protocol proxies to a bounded host extension.
- [Two tabs have the same URL. Which one gets the click?](docs/design/browser-control.en.md) — Eliminating tab ambiguity across Cra and Chrome with explicit tab IDs.
- [Which window gets the click on a shared Mac?](docs/design/desktop-control.en.md) — Binding native desktop actions to window handles rather than screenshot coordinates.
- [Long outputs, bad streams, and background events need separate boundaries](docs/design/output-guard.en.md) — Separating REPL display budgets, stream anomaly guards, and producer event limits.
- [Task isolation is a set of boundaries, not a second desktop](docs/design/task-isolation.en.md) — Why separate conversations still collide without profile, window, and host isolation.

Further reading: [Architecture & Source Map](docs/architecture.en.md) · [Dotfiles Integration](docs/dotfiles.en.md) · [Maintenance](docs/maintenance.en.md) · [Contributing](CONTRIBUTING.en.md) · [Changelog](CHANGELOG.en.md).

## Security & License

The Python kernels and trusted skills execute code directly with the host user's filesystem, network, and process permissions—**they are not sandboxes**. Browser, desktop, and SSH tools operate under real account credentials, and host tool approvals apply only to bridged tool calls. See [SECURITY.en.md](SECURITY.en.md) for trust boundaries and private vulnerability reporting.

Released under the [MIT License](LICENSE). The Python execution and snapshot core originates from [Prime Agent](python-repl-core/vendor/PROVENANCE.md), preserving its upstream [license](python-repl-core/vendor/prime/LICENSE).
