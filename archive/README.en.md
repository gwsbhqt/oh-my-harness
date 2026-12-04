# DSH Archive

> Git archive tag: [`archive/dsh-plugins-2026-12`](../README.en.md) (final pre-archive snapshot).

This directory preserves the retired DSH (DeepSeek Harness) plugins and shared plugin build tooling for read-only historical reference. Archived code here is excluded from active builds, releases, and link checks.

## Archived Contents

- **DSH Plugins (16)**:
  - Core & runtime: `dsh-python-repl`, `dsh-use`, `dsh-monitor`, `dsh-runtime`, `dsh-doctor`, `dsh-settings`
  - Compaction & trimming: `dsh-compaction-bound`, `dsh-history-cap`, `dsh-image-cap`, `dsh-message-tidy`, `dsh-session-tidy`
  - Guards, scoping & UI: `dsh-guard`, `dsh-grep-scope`, `dsh-prompt-prefix`, `dsh-session-link`, `dsh-session-ui`
- **DSH Plugin Tooling**: [tooling/](tooling/) (plugin scaffold, build manifest, tsdown presets, `doctor`, `rebuild`, `cli.mjs`, and tests)

## Actively Maintained Components

- [agy-python-repl](../agy-python-repl/README.md): Antigravity Python REPL plugin and `agy-use` skill
- [python-repl-core](../python-repl-core/README.md): Shared Python REPL kernel and vendored references (`vendor/`)
- [agy-memory](../agy-memory/): Antigravity memory integration
- [skills/](../skills/): Standalone automation and operational skills (`browser-use`, `computer-use`, `remote-host`, `shot-sheet`, `_shared`)
