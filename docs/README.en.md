[中文](README.md) | English

# Documentation

[← Project home](../README.en.md)

Pick an entry point by the problem you want to solve. Component READMEs own installation, options, and limits; `docs/` covers onboarding, architecture, and maintenance; `docs/design/` unpacks architecture tradeoffs.

| Goal | Entry point |
| --- | --- |
| Run your first host plugin or standalone CLI | [Getting started](getting-started.en.md) |
| Browse plugins and skills by problem | [Component catalog](components.en.md) |
| Understand hosts, Prime kernel, and source layout | [Architecture and source map](architecture.en.md) |
| Wire components into your own dotfiles | [Using dotfiles](dotfiles.en.md) |
| Verify, build pinned commits, roll back, and release | [Maintenance](maintenance.en.md) · [Contributing](../CONTRIBUTING.en.md) |

## Read by scenario

| Scenario | Component docs | Design essay |
| --- | --- | --- |
| Keep Python state across turns in DSH or Antigravity | [dsh-python-repl](../archive/dsh-python-repl/README.en.md) · [agy-python-repl](../agy-python-repl/README.en.md) | [Keep the data in Python, put the evidence in the conversation](design/python-data-locality.en.md) |
| Dispatch across sessions with receipts and verification | [dsh-use](../archive/dsh-use/README.en.md) | [A controller and a worker need receipts, state, and an acceptance boundary](design/controller-worker.en.md) |
| Wake an agent on background events and guard bad streams | [dsh-monitor](../archive/dsh-monitor/README.en.md) · [dsh-guard](../archive/dsh-guard/README.en.md) | [Long outputs, bad streams, and background events need separate boundaries](design/output-guard.en.md) |
| Retain exact user requirements across compaction | [dsh-compaction-bound](../archive/dsh-compaction-bound/README.en.md) | [Three generations of context compaction](design/three-generations-of-compaction.en.md) |
| Control Cra / Chrome pages and macOS windows | [browser-use](../skills/browser-use/README.en.md) · [computer-use](../skills/computer-use/README.en.md) | [Browser tab targeting](design/browser-control.en.md) · [Desktop window binding](design/desktop-control.en.md) |
| Operate remote hosts over SSH and isolate targets | [remote-host](../skills/remote-host/README.en.md) | [Task isolation is a set of boundaries](design/task-isolation.en.md) |

Additional context and UI plugins: [dsh-message-tidy](../archive/dsh-message-tidy/README.en.md) · [dsh-image-cap](../archive/dsh-image-cap/README.en.md) · [dsh-history-cap](../archive/dsh-history-cap/README.en.md) · [dsh-session-link](../archive/dsh-session-link/README.en.md) · [dsh-grep-scope](../archive/dsh-grep-scope/README.en.md) · [dsh-prompt-prefix](../archive/dsh-prompt-prefix/README.en.md) · [dsh-runtime](../archive/dsh-runtime/README.en.md) · [dsh-doctor](../archive/dsh-doctor/README.en.md) · [dsh-settings](../archive/dsh-settings/README.en.md) · [dsh-session-tidy](../archive/dsh-session-tidy/README.en.md) · [dsh-session-ui](../archive/dsh-session-ui/README.en.md).

## Benchmarks and visual assets

- [shot-sheet](../skills/shot-sheet/README.en.md): local screenshot contact sheets, video/GIF frame extraction, and before/after annotations.
- [Reproducible measurements](../benchmarks/README.en.md): deterministic offline benchmarks for 10K-row locality and bounded compaction.
- [Long-horizon eval records](../benchmarks/python-repl/results/README.md): 48-turn DSH and Antigravity transcripts, turn-by-turn scores, and offline dashboard.
- [Diagrams and demo media](assets/README.en.md): inventory of architecture SVGs, benchmark charts, and screen captures.

See [llms.txt](../llms.txt) for an agent-readable index and [SECURITY.en.md](../SECURITY.en.md) for trust boundaries.
