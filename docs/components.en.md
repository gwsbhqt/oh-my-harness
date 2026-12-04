[中文](components.md) | English

# Component Catalog

[← Home](../README.en.md) · [Docs](README.en.md) · [Getting Started](getting-started.en.md)

DSH and Antigravity plugins install independently per host; device and media skills also run standalone from the CLI. Each component README owns its install commands, config schema, and platform constraints.

## 1. Persistent Python Execution

| Component | What it solves | Docs & design |
| --- | --- | --- |
| **python-repl-core** | Shared Prime kernel client, bounded output preview, snapshot recovery, and skill loader | [README](../python-repl-core/README.en.md) |
| **dsh-python-repl** | Replaces DSH's TypeScript PTC runner with persistent Python, snapshots, and per-cell tool authority | [README](../archive/dsh-python-repl/README.en.md) · [Design](design/python-data-locality.en.md) |
| **agy-python-repl** | Antigravity MCP workbench with Kernel Inspector, `PreToolUse` shell/skill/destructive-command guards, AGY Monitor, and `agy-use` | [README](../agy-python-repl/README.en.md) |

## 2. Multi-Session & Event Loops

| Component | What it solves | Docs & design |
| --- | --- | --- |
| **dsh-use** | Local socket, CLI, Python, and MCP control over a running DSH: receipts, settled waits, and notices | [README](../archive/dsh-use/README.en.md) · [Supervision skill](../archive/dsh-use/skills/dsh-supervise/SKILL.md) · [Design](design/controller-worker.en.md) |
| **dsh-monitor** | Streams background command output into a session and wakes the agent only when events arrive | [README](../archive/dsh-monitor/README.en.md) · [Design](design/output-guard.en.md) |
| **dsh-session-link** | Compact session pointers that load overviews, single turns, or search hits on demand | [README](../archive/dsh-session-link/README.en.md) |

## 3. Context Hygiene

| Component | When to use it | Docs |
| --- | --- | --- |
| **dsh-compaction-bound** | Compact long transcripts while retaining a fixed recent tail and bounded exact user-message index | [README](../archive/dsh-compaction-bound/README.en.md) · [Design](design/three-generations-of-compaction.en.md) |
| **dsh-guard** | Intercept repetitive, blank, oversized-arg, or fake-done streams and enforce goal brakes | [README](../archive/dsh-guard/README.en.md) · [Design](design/output-guard.en.md) |
| **dsh-message-tidy** | Tag reminder provenance, name background jobs by task, and emit diff-only config updates | [README](../archive/dsh-message-tidy/README.en.md) |
| **dsh-image-cap** | Downscale oversized images and cap per-request attachment count before model calls | [README](../archive/dsh-image-cap/README.en.md) |
| **dsh-history-cap** | Paginate long conversation histories in the UI without changing model context | [README](../archive/dsh-history-cap/README.en.md) |
| **dsh-grep-scope** | Add an `all` search scope covering hidden/ignored files and expose unreadable boundaries | [README](../archive/dsh-grep-scope/README.en.md) |
| **dsh-prompt-prefix** | Pin instructions, skill catalogs, and memory blocks in stable order for prefix caching | [README](../archive/dsh-prompt-prefix/README.en.md) |

## 4. Host Runtime & UI

| Component | When to use it | Docs |
| --- | --- | --- |
| **dsh-runtime** | Restore login-shell environment on desktop launch, preserve symlinks on save, and normalize patches | [README](../archive/dsh-runtime/README.en.md) |
| **dsh-doctor** | Pre-restart checks for profile dependencies, build manifests, and isolated startup | [README](../archive/dsh-doctor/README.en.md) |
| **dsh-settings** | Merge presets, skill tiers, and quick replies into one settings view with shared draft/save state | [README](../archive/dsh-settings/README.en.md) |
| **dsh-session-tidy** | Bulk-archive finished one-off workspace sessions with undo support (skips live/subagent sessions) | [README](../archive/dsh-session-tidy/README.en.md) |
| **dsh-session-ui** | Live active jobs, clickable real file paths, stall indicators, and one-click session ID copy | [README](../archive/dsh-session-ui/README.en.md) |

## 5. Device & Media Skills

| Skill | Target and capability | Docs & design |
| --- | --- | --- |
| **browser-use** | Shared page and DevTools API across Cra (native MCP) and Chrome (Google DevTools MCP) | [README](../skills/browser-use/README.en.md) · [Design](design/browser-control.en.md) |
| **computer-use** | Native macOS apps and windows: Accessibility inspection, handle-bound input, and captures | [README](../skills/computer-use/README.en.md) · [Design](design/desktop-control.en.md) |
| **remote-host** | Explicit SSH host selection, verified transfers, and remote job control | [README](../skills/remote-host/README.en.md) · [Design](design/task-isolation.en.md) |
| **shot-sheet** | Local screenshot contact sheets, before/after diffs, annotations, and video/GIF frame extraction | [README](../skills/shot-sheet/README.en.md) |
| **_shared** | Shared SSH transport, target pinning, and CLI adapter used by device skills | [README](../skills/_shared/README.en.md) |

## Related Guides

[Architecture & Source Map](architecture.en.md) · [Dotfiles Integration](dotfiles.en.md) · [Reproducible Measurements](../benchmarks/README.en.md) · [Maintenance](maintenance.en.md)
