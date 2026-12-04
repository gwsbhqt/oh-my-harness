[中文](three-generations-of-compaction.md) | English

# Three Generations of Context Compaction: Make the Boundary Inspectable

Long conversations fail in two opposing ways. Keep too much history and the prompt explodes—an unbounded verbatim appendix hits **3,619,298 UTF-16 code units** at 10,000 user messages. Summarize aggressively and the model silently drops or rewrites an earlier user correction (“never touch production DNS”). Worse, stuffing mixed assistant/user turns into a single synthetic user message corrupts authorship provenance.

This project went through three compaction architectures before retiring the first two and converging on [`dsh-compaction-bound`](../../archive/dsh-compaction-bound/README.en.md): two surgical extensions to DSH's built-in compactor that hold a 10,000-message user appendix flat at **10,645 UTF-16 units (~2,662 estimated tokens)** while keeping every older turn deterministically retrievable.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/compaction-curve-dark.en.svg">
  <img alt="Unbounded verbatim appendix versus bounded compaction growth from 10 to 10,000 messages" src="../assets/compaction-curve-light.en.svg">
</picture>

## Separate the Four Quantities Before Optimizing

A session simultaneously has an **event log**, a **projected message list**, a **provider request payload**, and **provider-billed usage**. A compaction tool returning “ok” does not prove the outgoing payload shrank; a smaller serialized payload does not prove the prefix cache survived; treating a missing metric as zero corrupts comparisons.

The rule across all three generations is to name the exact boundary: inspect outgoing wire bodies for payload size, structured events for authorship, and production bounding code for deterministic measurements.

## Evolution: Why Generations One and Two Were Retired

| Generation | Approach | Why It Was Retired |
| --- | --- | --- |
| **Gen 1** (Policy tuning) | Wrapped stock DSH compactor with per-model triggers, summary-model selection, and relevance filters | Switching models or altering prefixes still invalidated prefix caches; early synthetic transcripts mixed assistant/user roles inside user messages |
| **Gen 2** (Protocol layer) | Owned wire-level shadow round-trips, numbered range summaries, tool-output pointers, and object restoration | Preserving prefix caches required reconstructing exact field order for untouched messages; dual-compactor ownership gates and UI/adapter maintenance grew too wide |
| **Gen 3** (Current plugin) | Leaves triggering, checkpoint storage, and replay to DSH; intervenes in only two places | Narrow surface area with hard appendix bounds, verified provenance, and deterministic turn recovery |

*(Code for Generations 1 and 2 is retired and excluded from the public repository.)*

## Generation Three: Two Surgical Extensions

### 1. Inject a Default Retention Floor (`retain.ts`)

[`retain.ts`](../../archive/dsh-compaction-bound/src/retain.ts) sets `retainTokens = 12000` (~48,000 chars under DSH's 4-char heuristic) only when a preset row has not explicitly configured `retainTokens` or `retainRatio`. All other fields stay intact and follow the host registry lifecycle.

### 2. Bounded Structured Summary + Provenance-Verified Appendix (`summary.ts`)

Using `llm/stream`, the plugin rewrites recognized compaction requests (leaving unrecognized contracts untouched, and trimming oversized prompts via `fit.ts` up to twice when needed) in two halves:

- **Structured summary with safe shortening**: Instructs the model to update a sectioned summary (`summaryChars = 12000`). If the draft runs long, the plugin runs one summary-only shortening pass and accepts it **only** if it fits, keeps required headings in order, and leaves the active-user-requirements section byte-for-byte identical. Otherwise it keeps the original (`over-kept`) rather than chopping off trailing constraints.
- **Deterministic user-wording appendix**: User messages are never selected or paraphrased by the model. [`summary.ts`](../../archive/dsh-compaction-bound/src/summary.ts) collects only host-provenance user turns and validated checkpoint appendices into escaped JSON lines under two separate budgets:
  1. **Verbatim tail (`userMessageChars = 8000`)**: Keeps the newest contiguous messages in full. A single message exceeding 8,000 chars becomes an index entry instead of a mid-sentence clip.
  2. **Index & range collapse (`userIndexChars = 2000`)**: Older turns become `{turn, time, length, prefix}` index lines; when that budget fills, the oldest entries collapse into a single turn range and count.

## Scaling Behavior at 10,000 Messages

Measured by `benchmarks/compaction-budget.mjs` importing production functions (`boundItems`, `itemLine`, `attachmentText`, `parseAttachment`) directly with zero model calls:

| Fixture | User Messages | Unbounded Verbatim (UTF-16) | Bounded Appendix (UTF-16) | Est. Tokens | Full / Index / Range-Merged |
| --- | ---: | ---: | ---: | ---: | --- |
| `short` | 10 | 1,132 | **1,132** | 283 | 10 / 0 / 0 |
| `medium` | 100 | 36,394 | **10,636** | 2,659 | 22 / 23 / 55 |
| `long` | 1,000 | 361,296 | **10,598** | 2,650 | 22 / 22 / 956 |
| `extended` | 10,000 | 3,619,298 | **10,645** | 2,662 | 22 / 22 / 9,956 |
| `oversize-message` | 1 | 16,444 | **816** | 204 | 0 / 1 / 0 |
| `escaped-unicode` | 200 | 75,094 | **10,574** | 2,644 | 21 / 22 / 157 |

At 10,000 messages (`extended`), 22 recent turns stay verbatim, 22 stay indexed, and 9,956 collapse into a turn range—holding the appendix at **10,645 UTF-16 units**.

## Tradeoffs & Boundaries

- **Indexed turns require an explicit read**: Older turns collapsed into index or range lines are no longer automatically in context; retrieving exact wording requires a host history reader (pointed to by `historyReaderHint`). Without a reader tool, exact recovery is unavailable.
- **Targets are not hard wire ceilings**: `retainTokens * 4 + summaryChars + appendix` is an illustrative text target. Indivisible host messages, `over-kept` summaries, custom reader hints, system prompts, tool schemas, and images sit outside that sum.
- **Boundary enforcement, not summary grading**: Status history (`$DSH_HOME/plugins/compaction-bound/status.json`) records `within-target`, `condensed`, `over-kept`, and `failed` outcomes, ensuring inspectable bounds and recoverable wording without claiming provider-specific summarization quality.

## Sources & Tests

- Plugin docs: [dsh-compaction-bound](../../archive/dsh-compaction-bound/README.en.md)
- Implementation: [config & entry](../../archive/dsh-compaction-bound/src/index.ts) · [retention hook](../../archive/dsh-compaction-bound/src/retain.ts) · [bounding & validation](../../archive/dsh-compaction-bound/src/summary.ts) · [window fitting](../../archive/dsh-compaction-bound/src/fit.ts)
- Tests & benchmarks: [real-host chain](../../archive/dsh-compaction-bound/test/host-chain.test.ts) · [format & provenance](../../archive/dsh-compaction-bound/test/compaction-bound.test.ts) · [offline benchmark](../../benchmarks/README.en.md)
