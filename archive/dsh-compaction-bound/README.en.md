[中文](README.md) | English

# dsh-compaction-bound

[← oh-my-harness](../README.en.md) · [Design essay: Three generations of compaction](../docs/design/three-generations-of-compaction.en.md)

> Left unbounded, a verbatim user-message appendix swells to 3.62M UTF-16 chars over 10,000 turns—and replaying an already-oversized span to write a checkpoint fails with `CONTEXT_WINDOW_EXCEEDED`. `dsh-compaction-bound` caps retained history, model summaries, and user quotes, and fits overflowing compaction requests back into the window.

The plugin augments DSH's official `@deepseek-ai/dsh-compaction-basic` engine without altering host context windows, reply limits, or global compaction toggles.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/compaction-curve-dark.en.svg">
  <img alt="Log-scale curve comparing unbounded vs bounded compaction appendix size from 10 to 10,000 user messages" src="../docs/assets/compaction-curve-light.en.svg">
</picture>

## What it controls

1. **Fixed recent-text retention**: percentage-based retention grows alongside larger context windows. `retainTokens` (default `12000`, using DSH's 4-chars-per-token estimate) supplies a fixed retention ceiling to presets that do not already specify `retainTokens` or `retainRatio`—explicit preset values always win. Optional `thresholdRatio`, `headroomTokens`, and per-model `modelPolicies` let you tune trigger thresholds (for instance, `thresholdRatio: 0.5` on a 1M-window model to compact around ~500k tokens and preserve prompt caches).
2. **Bounded, incremental summaries (`summaryChars`)**: rewrites recognized compaction instructions into a seven-section Markdown checkpoint updated in place over any prior `<compacted-summary>`, targeting `12000` characters for model-written prose. If a summary runs over, the plugin sends at most one shortening request and accepts it only if it fits, preserves every section heading in order, and leaves **Active User Requirements** unchanged; otherwise it keeps the original and logs `over-kept`.
3. **Verbatim + indexed user appendix (`<user-messages format="json-lines-v2">`)**: the model never paraphrases or selects user quotes. Instead, the plugin extracts user-authored text directly (excluding attachments, notifications, tool results, and assistant replies):
   - Newest user messages stay verbatim as `{"turn","time","text"}` within `userMessageChars` (`8000`).
   - Older messages compress to turn-index lines `{"turn","time","chars","head"}` within `userIndexChars` (`2000`).
   - The oldest index entries merge into turn ranges `{"turns":[from,to],"count"}` when the index budget fills. Original messages stay in the session log; set `historyReaderHint` (with `{sessionId}`) only to name a real history reader provided by your host.

In `benchmarks/results.json`, scaling from 10 to 10,000 user messages pushes an unbounded appendix from `1,132` to `3,619,298` UTF-16 chars, while `dsh-compaction-bound` stays flat at `~10.6K` chars (`~2,650` est. tokens).

## Fitting overflowing compaction requests (`fitWindow`)

When a session has already outgrown its model's registered context window, replaying the whole span to write a checkpoint hits `CONTEXT_WINDOW_EXCEEDED` (either rejected by the provider or flagged by pi-ai after the reply).

With `fitWindow: true` (default), the plugin catches `CONTEXT_WINDOW_EXCEEDED`, discards the failed attempt, and resends a fitted copy (at most twice):

1. Shortens the oldest long tool results to head/tail excerpts.
2. If still oversized, drops oldest messages—cutting only before a user message so a tool call and its result are never split.
3. Always retains the system prompt, prior checkpoint, and final compaction instruction, noting how many earlier messages were omitted.
4. Sizes the target from provider-reported input tokens (or halves the request if unavailable) and remembers the characters-per-token ratio per model so later oversized compaction requests pre-fit before sending.

> [!NOTE]
> `fitWindow` modifies only the outbound summarization request. Session logs remain untouched, and omitted user turns are still attached to the checkpoint verbatim or indexed. Because the summarizing model only sees what was sent, detail from omitted earlier turns can be absent from the prose summary.

## Requirements and installation

- **Runtime**: Node.js `^22.19.0 || >=24.0.0`, pnpm.
- **Host services**: DSH providing `agentPresets`, `llm`, `sessionQuery`, and `@deepseek-ai/dsh-compaction-basic` (devDependencies target `0.2.2-rc.5`).

Keep the shared `tooling/` directory alongside this plugin when building:

```sh
cd dsh-compaction-bound
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-compaction-bound": "link:../../path/to/oh-my-harness/dsh-compaction-bound"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-compaction-bound"]
    }
  }
}
```

Install profile dependencies with DSH's pnpm and restart DSH. The bundle already registers `id: compaction-bound`; do not add a duplicate entry.

## Configuration

Override `compaction-bound` in your profile patch:

```yaml
- id: compaction-bound
  config:
    retainTokens: 12000
    boundSummary: true
    summaryChars: 12000
    userMessageChars: 8000
    userIndexChars: 2000
    historyReaderHint: ''
    fitWindow: true
```

| Setting | Default | Applies | Behavior |
|---|---|---|---|
| `retainTokens` | `12000` | Remounts presets | Recent-text token target (`>= 1000`, host 4-char estimate). Affects new sessions and sessions restored after a DSH restart. |
| `thresholdRatio` | Unset | Remounts presets | Optional trigger window fraction (`0.1–0.95`) forwarded to basic compaction when not explicit on the preset. |
| `headroomTokens` | Unset | Remounts presets | Optional trigger headroom tokens (`>= 1`) forwarded to basic compaction. |
| `modelPolicies` | `[]` | Remounts presets | Per-`provider` + `model` overrides for `thresholdRatio`, `headroomTokens`, and `retainTokens`. |
| `boundSummary` | `true` | Immediate | Rewrite recognized compaction instructions and attach the user-text appendix. `false` restores host summary flow while leaving retention active. |
| `summaryChars` | `12000` | Immediate | Character target for model summary prose (`>= 2000`, excluding appendix). |
| `userMessageChars` | `8000` | Immediate | Serialized-line budget for verbatim user messages (`>= 1000`). |
| `userIndexChars` | `2000` | Immediate | Serialized-line budget for older-message turn index entries (`>= 300`). |
| `historyReaderHint` | `""` | Immediate | Optional reader hint template replacing `{sessionId}` literally; setting a hint neither installs nor validates a reader. |
| `fitWindow` | `true` | Immediate | Fit and resend compaction requests that exceed the model's context window (at most twice), independent of `boundSummary`. |

Set `disabled: true` on `id: compaction-bound` to disable the entry. If host preset registry shapes or compaction prompt prefixes change, the affected hook logs a warning and leaves host behavior intact.

## Diagnostics (`status.json`)

The plugin writes mounted retention settings and the last `20` summary reports to `$DSH_HOME/plugins/compaction-bound/status.json`:

- `mounted`: effective `retainTokens` and policy values per preset.
- `history` / `lastSummary`: outcome (`within`, `condensed`, `over-kept`, `failed`) and appendix item counts.
- `fit` (present when fitting ran): registered window, input budget, overflow count, sizing source (`reported-usage`, `learned-ratio`, `halve`, `estimate`), shortened tool results, omitted messages, and final status.

## Development and tests

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# Or all three:
pnpm run check
```

Tests verify preset retention, request rewriting, appendix bounds and source filtering, legacy checkpoint parsing, shortening validation, cancellation, status persistence, and multi-compaction + window-fitting chains against real DSH session storage and the official compaction engine.

## License

MIT. See [LICENSE](LICENSE).
