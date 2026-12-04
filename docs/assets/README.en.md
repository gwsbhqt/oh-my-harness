[中文](README.md) | English

# Diagrams and Demo Media

This directory holds light/dark GitHub-native SVG diagrams (`prefers-color-scheme: dark`) alongside screen captures and GIFs recorded against fictional fixtures.

## Architecture and Data Diagrams (SVG)

Each SVG diagram ships in four variants—Chinese (`*-light.svg` / `*-dark.svg`) and English (`*-light.en.svg` / `*-dark.en.svg`)—embedded via `<picture>`:

| Asset set | What it shows | Placement |
| --- | --- | --- |
| `hero-{light,dark}{,.en}.svg` | Dual-host overview linking DeepSeek Harness and Antigravity to all four capability tiers | [Home](../../README.en.md) |
| `benchmark-impact-{light,dark}{,.en}.svg` | Four-panel comparison: DSH 48-turn, Antigravity 48-turn, 10K-row locality, and bounded compaction | [Home](../../README.en.md) · [Benchmarks](../../benchmarks/README.en.md) |
| `architecture-{light,dark}{,.en}.svg` | Layered responsibilities across hosts, Prime kernel, orchestration, context hygiene, and device skills | [Architecture](../architecture.en.md) |
| `python-loop-{light,dark}{,.en}.svg` | Traditional tool loop vs persistent Python kernel with snapshot recovery | [dsh-python-repl](../../archive/dsh-python-repl/README.en.md) · [agy-python-repl](../../agy-python-repl/README.en.md) · [Data locality](../design/python-data-locality.en.md) |
| `controller-worker-{light,dark}{,.en}.svg` | Controller dispatch, receipt capture, worker run, non-blocking wakeup, and independent verify | [dsh-use](../../archive/dsh-use/README.en.md) · [Controller/worker](../design/controller-worker.en.md) |
| `compaction-curve-{light,dark}{,.en}.svg` | Log-scale comparison of unbounded verbatim vs bounded compaction across 10 to 10K messages | [dsh-compaction-bound](../../archive/dsh-compaction-bound/README.en.md) · [Three generations](../design/three-generations-of-compaction.en.md) |

## Screen Captures and Recordings (PNG / GIF)

All captures run in isolated test environments with fictional data and zero account or host leakage:

| File | Contents | Placement |
| --- | --- | --- |
| `python-data-locality.gif` | Side-by-side comparison on a 10K-row fictional log: raw dump vs in-kernel filtering and variable reuse | [dsh-python-repl](../../archive/dsh-python-repl/README.en.md) |
| `bounded-display.png` | Bounded head/tail REPL output for 6,000 fictional lines alongside the saved full-text path | [dsh-python-repl](../../archive/dsh-python-repl/README.en.md) |
| `controller-worker.gif` | Two test sessions: controller dispatches with receipt, yields, then wakes to verify independently | [dsh-use](../../archive/dsh-use/README.en.md) |
| `monitor.gif` | Local producer emitting an event that wakes a settled session into action | [dsh-monitor](../../archive/dsh-monitor/README.en.md) |
| `computer-use.gif` | Bound macOS TextEdit window editing a fictional checklist with native text read-back | [computer-use](../../skills/computer-use/README.en.md) |
| `remote-host.png` | Read-only SSH execution on a selected test target with independently verified digest | [remote-host](../../skills/remote-host/README.en.md) |
| [two-tabs.png](two-tabs.png) · [browser-use.gif](browser-use.gif) | Two identical local checklist tabs (`1/3` vs `0/3` after clicking only tab 1) and form interaction capture | [browser-use](../../skills/browser-use/README.en.md#two-tabs) · [Browser design](../design/browser-control.en.md) |

Additional repository visuals live at `.github/social-preview.png` (1280×640 GitHub OpenGraph card) and [benchmarks/python-repl/results/round-002/scores.png](../../benchmarks/python-repl/results/round-002/scores.png) (DSH rerun turn-by-turn chart).

When regenerating assets, inspect rendered frames for typography and alignment, audit for private data, and run `pnpm run check:public` to validate all links.
