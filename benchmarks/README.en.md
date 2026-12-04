[中文](README.md) | English

# Benchmarks & Empirical Results

`oh-my-harness` evaluates two complementary layers: 48-turn stateful workflows running live on both **DeepSeek Harness (DSH)** and **Antigravity (AGY)**, and deterministic offline microbenchmarks for data locality and bounded compaction.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/benchmark-impact-dark.en.svg">
  <img alt="oh-my-harness benchmark impact across DSH 48-turn, AGY 48-turn, 10K-row locality, and 10K-message compaction" src="../docs/assets/benchmark-impact-light.en.svg">
</picture>

## Key Findings

| Benchmark | Baseline | `oh-my-harness` | Delta | Source |
| --- | ---: | ---: | ---: | --- |
| **DSH 48-turn pass rate** (`round-002`) | 42/48 (87.5%) | **48/48 (100%)** | +6 turns (Billing 11→16) | [DSH round-002](python-repl/results/round-002/README.md) |
| **DSH 48-turn output tokens** (`round-002`) | 158,453 | **108,834** | **-31.3%** | [round-002 records](python-repl/results/round-002/records.json) |
| **DSH 48-turn input tokens (incl. cache read)** | 24,522,838 | **21,081,778** | **-14.0%** | [round-002 records](python-repl/results/round-002/records.json) |
| **AGY 48-turn top-level tool calls** (`round-005`) | 273 | **120** | **-56.0%** (both 48/48 pass) | [AGY round-005](python-repl/results/round-005/README.md) |
| **AGY 48-turn model steps / cached input** | 236 steps · 18.0M | **168 steps · 7.98M** | **-28.8% · -55.6%** | [round-005 records](python-repl/results/round-005/records.json) |
| **AGY 48-turn tool errors / wall time** | 8 · 1,175.0s | **0 · 906.0s** | **-100% · -22.9%** (**-45.1% vs v1**) | [round-005 records](python-repl/results/round-005/records.json) |
| **10,000-row log payload returned** | 494,025 est. tokens | **87 est. tokens** | **-99.98%** | [results.json](results.json) |
| **10,000-msg compaction appendix** | 3,619,298 chars | **10,645 chars** | Bounded (~2,662 est. tokens) | [results.json](results.json) |

---

## 1. 48-Turn Stateful Workflow Evaluation

Three synthetic campaigns run 16 consecutive dependent turns each (48 turns total per mode), testing cross-turn state reuse, process restarts at turn 9, late-arriving data corrections, and artifact verification:

- **A · Release Incident Review**: 4 hosts, 48 hourly logs, 120,000 initial events; clock skew correction, retry deduplication, and rollback list recomputation across handoffs.
- **B · Multi-Repo Plugin Upgrade & Rollback**: 4 synthetic repositories, 48 packages, 6 config suites; usage discovery, partial rollback, and cross-process test replay.
- **C · Usage & Billing Reconciliation**: 50,000 request attempts with cache contracts, price tiers, refunds, and late receipts arriving after month close.

### DSH 48-Turn Comparison (DeepSeek V4.1 Flash · `round-002`)

| Metric | DSH Standard | DSH Python REPL | Delta |
| --- | ---: | ---: | ---: |
| **Full delivery pass** | 42/48 (A 16 · B 15 · C 11) | **48/48 (A 16 · B 16 · C 16)** | **+6 turns** |
| **First-try full pass** | 1/48 | **29/48** | **+28 turns** |
| **Format-repair retries** | 46 | **19** | -27 |
| **Model requests** | 374 | **357** | -4.5% |
| **Top-level tool calls** | 296 | **291** | -1.7% |
| **Tool errors (all recovered in-turn)** | 1 | 8 | +7 |
| **Input tokens (incl. cache read)** | 24,522,838 | **21,081,778** | **-14.0%** |
| **Output tokens** | 158,453 | **108,834** | **-31.3%** |
| **Cumulative turn duration (s)** | 1,337.4 | 1,493.4 | +11.7% |

> **Takeaway**: On stateful multi-turn reconciliation (Campaign C), standard tool loops dropped edge cases when re-deriving totals from scratch (11/16). Keeping parsed tables and reconciliation helpers in the persistent Python kernel reached 48/48 while cutting output tokens by 31.3%.

### AGY 48-Turn Comparison (Gemini 4 Hydrogen High · `round-005`, commit `d3e2068`)

| Metric | AGY Standard | AGY Python REPL | Delta |
| --- | ---: | ---: | ---: |
| **Full delivery pass** | 48/48 | **48/48** | Tied |
| **Model steps** | 236 | **168** | **-28.8%** |
| **Top-level tool calls** | 273 | **120** | **-56.0%** |
| **Tool errors** | 8 | **0** | **-100%** |
| **Fresh input tokens** | 763,936 | **521,725** | **-31.7%** |
| **Cache-read tokens** | 17,976,829 | **7,983,989** | **-55.6%** |
| **Output tokens** | 173,261 | **121,818** | **-29.7%** |
| **Cumulative turn duration (s)** | 1,175.0 | **906.0** | **-22.9%** (**-45.1% vs v1 `1,651.0s`**) |

Full evidence: [Task Book & Graders](python-repl/README.md) · [Results & Interactive Dashboard](python-repl/results/README.md) · [AGY round-005](python-repl/results/round-005/README.md) · [DSH round-002](python-repl/results/round-002/README.md) · [round-001](python-repl/results/round-001/README.md) · [DSH Format Repair](python-repl/results/dsh-format-repair/README.md) · [Iterations](python-repl/iterations/README.md)

---

## 2. Deterministic Offline Microbenchmarks

Requires Python 3.10+ and Node.js 22.18+ (for native TypeScript type-stripping). Zero model keys or network calls:

```sh
python3 benchmarks/run.py --output benchmarks/results.json   # Run and write results
python3 benchmarks/run.py --check benchmarks/results.json    # Verify source hashes and invariants
```

### Data Locality: 10,000-Row Log Filtering

Compares returning a synthetic 10,000-row JSONL log directly to the conversation against parsing it in Python and returning only service error counts, slow-row totals, max latency, and three sample rows:

| Strategy | UTF-16 Units | UTF-8 Bytes | Est. Tokens (`ceil(UTF-16/4)`) |
| --- | ---: | ---: | ---: |
| Raw JSONL log dump | 1,976,098 | 1,976,098 | 494,025 |
| Python-filtered summary | **345** | **345** | **87 (-99.98%)** |

Use `--export-log` and `--export-conclusion` to inspect the generated fixture and canonical answer.

### Bounded Compaction: `dsh-compaction-bound` Appendix Growth

[compaction-budget.mjs](compaction-budget.mjs) imports `boundItems`, `itemLine`, `attachmentText`, and `parseAttachment` directly from production source [summary.ts](../archive/dsh-compaction-bound/src/summary.ts) and measures appendix size under default budgets (`retainTokens=12000`, `summaryChars=12000`, `userMessageChars=8000`, `userIndexChars=2000`):

| Fixture | User Messages | Unbounded Verbatim (UTF-16) | Bounded Appendix (UTF-16) | Est. Tokens | Full / Index / Range-Merged |
| --- | ---: | ---: | ---: | ---: | --- |
| `short` | 10 | 1,132 | **1,132** | 283 | 10 / 0 / 0 |
| `medium` | 100 | 36,394 | **10,636** | 2,659 | 22 / 23 / 55 |
| `long` | 1,000 | 361,296 | **10,598** | 2,650 | 22 / 22 / 956 |
| `extended` | 10,000 | 3,619,298 | **10,645** | 2,662 | 22 / 22 / 9,956 |
| `oversize-message` | 1 | 16,444 | **816** | 204 | 0 / 1 / 0 |
| `escaped-unicode` | 200 | 75,094 | **10,574** | 2,644 | 21 / 22 / 157 |

---

## Methodology & Caveats

- **Wall-clock latency vs. token efficiency**: Persistent Python execution trades higher per-turn wall-clock time (DSH +11.7%, AGY +40.5% due to kernel IPC, snapshot serialization, and multi-step cells) for substantially fewer tool calls, model steps, and cached input replays.
- **Host token accounting differences**: DSH reports `input_tokens` inclusive of `cache_read_tokens`; AGY reports fresh `input_tokens` separately from `cache_read_tokens`. Tables preserve each host's native accounting without synthesizing a unified billing figure.
- **DSH round-001 vs. round-002**: In `round-001`, a conflicting host instruction ("include a brief explanation") and task instruction ("JSON only") caused 94/96 DSH turns to fail strict JSON parsing (80/94 passed semantic grading when extracted). `round-001` is preserved for audit; `round-002` re-ran all 48 DSH turns under a shared turn-end format check and serves as the clean DSH baseline.
- **Offline estimator scope**: The microbenchmark uses a fixed `ceil(UTF-16 code units / 4)` heuristic for returned text only. System prompts, tool schemas, reasoning tokens, images, and provider-specific tokenization are excluded.
- **Single-seed sample**: Each 48-turn campaign ran once on seed `234942809`. Establishing variance bounds requires multi-seed paired runs under the same protocol.

## Related Design Essays

- [Keep the Data in Python](../docs/design/python-data-locality.en.md) — Why keeping intermediate state in a persistent kernel eliminates repeated reads.
- [Three Generations of Context Compaction](../docs/design/three-generations-of-compaction.en.md) — How protocol-level compaction evolved into a minimal two-hook extension.
- [Bound Output Without Confusing a Preview with a Result](../docs/design/output-guard.en.md) — Separating display budgets, model stream guards, and event-stream bounds.
