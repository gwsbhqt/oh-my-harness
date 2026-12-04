[中文](architecture.md) | English

# Architecture and Source Map

[← Docs](README.en.md) · [Component Catalog](components.en.md)

DeepSeek Harness and Antigravity each own their conversation loops, model connections, tool policies, and host lifecycles. `oh-my-harness` layers a shared persistent Python execution core across both hosts, adds multi-session orchestration, bounded context hygiene, and runtime stability plugins for DSH, and ships standalone device and media skills.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/architecture-dark.en.svg">
  <img src="assets/architecture-light.en.svg" alt="oh-my-harness layered architecture: DSH and Antigravity hosts, python-repl-core, multi-session orchestration, context hygiene, and device skills">
</picture>

## Responsibility by Layer

| Layer | Provided by host / upstream | Owned by this repository |
| --- | --- | --- |
| **Session & model host** | Agent loop, model routing, goals, and approval policy in DSH or Antigravity | Host extensions and MCP servers that preserve existing call ownership and policy checks |
| **Persistent Python core** | Execution and snapshot engine (`rlm/repl.py`) from [Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent) | Shared `python-repl-core` client, display budgets, skill prep, plus `dsh-python-repl` & `agy-python-repl` adapters |
| **Multi-session & wakeups** | DSH sessions, subagents, background jobs; Antigravity Sidecar bridge | `dsh-use` receipts & settled waits, `dsh-monitor` event wakeups, `dsh-session-link` lazy pointers |
| **Context & runtime hygiene** | Host message list, compaction hooks, and local profiles | Bounded compaction, stream anomaly guards, image/history caps, prefix stability, doctor & UI panels |
| **Device & media skills** | Official Cra / Chrome MCPs, macOS Accessibility, OpenSSH, FFmpeg | Unified page/DevTools API, handle-bound window actions, pinned SSH transport, local contact sheets |

## Anatomy of a Run

1. **Fetch once into kernel memory**: The agent runs Python calling host tools (`read`, `glob`, `grep`, `bash`) or trusted skills and binds full results to variables.
2. **Return concise evidence to chat**: Display budgets truncate oversized outputs while saving full text to disk; follow-up turns compute directly on the in-memory objects.
3. **Coordinate across sessions without polling**: A controller dispatches work through `dsh-use`, records the receipt, and yields; a background watcher wakes the controller only when the worker settles.
4. **Recover cleanly across restarts**: The kernel publishes snapshots automatically; restarts restore serializable objects and explicitly report handles or connections that could not be rehydrated.

## Repository Layout

```text
oh-my-harness/
├── python-repl-core/    # Shared Prime client, bounded preview, snapshot store, skill runtime
├── dsh-python-repl/     # DSH persistent Python plugin + vendored upstream Prime files
├── agy-python-repl/     # Antigravity MCP workbench, Kernel Inspector, hooks, agy-use
├── dsh-*/               # 15 other standalone DSH plugins (each with its own package.json & tests)
├── skills/              # Standalone CLI & Python skills (browser-use, computer-use, remote-host, shot-sheet)
│   └── _shared/         # Shared SSH transport, target pinning, and CLI adapter
├── tooling/             # SHA-256 build manifests, scaffolding, startup doctor, repo checks
├── docs/                # Guides, 7 design essays (design/), and visual assets (assets/)
└── benchmarks/          # Deterministic offline measurements (results.json) + 48-turn evals (python-repl/)
```

Each `dsh-*` directory is an independent package so profiles can `link:` only what they need. `tooling/` discovers plugins and hashes shared repository inputs via relative paths, keeping the root layout compatible with both local builds and external symlinks.

## Source Reading Map

| Area | Entry points |
| --- | --- |
| Shared kernel client, display budget, snapshot store | [kernel_client.py](../python-repl-core/src/python_repl_core/kernel_client.py) · [output_budget.py](../python-repl-core/src/python_repl_core/output_budget.py) · [snapshot_store.py](../python-repl-core/src/python_repl_core/snapshot_store.py) |
| DSH kernel lifecycle, per-cell leases, background tools | [session.ts](../archive/dsh-python-repl/src/session.ts) · [lease.ts](../archive/dsh-python-repl/src/lease.ts) · [background-tools.ts](../archive/dsh-python-repl/src/background-tools.ts) |
| Antigravity MCP server and session routing | [server.py](../agy-python-repl/src/agy_python_repl/server.py) · [session_routing.py](../agy-python-repl/src/agy_python_repl/session_routing.py) |
| Dispatch receipts, settled watches, cross-host notices | [service.ts](../archive/dsh-use/src/service.ts) · [done-watch.ts](../archive/dsh-use/src/done-watch.ts) · [agy-notify.ts](../archive/dsh-use/src/agy-notify.ts) |
| Bounded compaction retention & user-text appendix | [summary.ts](../archive/dsh-compaction-bound/src/summary.ts) · [retain.ts](../archive/dsh-compaction-bound/src/retain.ts) |
| Unified browser API and native macOS runner | [browser_use/__init__.py](../skills/browser-use/src/browser_use/__init__.py) · [computer-use.swift](../skills/computer-use/bin/computer-use.swift) |
| Shared SSH selection and transport | [target.py](../skills/_shared/agentkit/remote/target.py) · [ssh.py](../skills/_shared/agentkit/remote/ssh.py) |
| Upstream Prime provenance and SHA-256 verification | [PROVENANCE.md](../python-repl-core/vendor/PROVENANCE.md) |

Continue with [Docs by scenario](README.en.md#read-by-scenario), [Dotfiles integration](dotfiles.en.md), or [Maintenance](maintenance.en.md).
