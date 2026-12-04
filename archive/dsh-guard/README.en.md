[中文](README.md) | English

# dsh-guard

[← oh-my-harness](../README.en.md)

> Abort runaway model streams—repetition loops, blank floods, oversized tool arguments, and empty reasoning finishes—and retry once with a corrective notice, while giving the model safe goal controls and an objective stall brake.

Long agent runs fail in two recurring ways that system prompts alone do not stop:

1. **Corrupted output streams**: the model repeats the same sentence in a loop, emits tens of thousands of escaped spaces inside a JSON tool call, or stops after reasoning with no answer and no usable tool call—burning the step budget and looking like a finished turn.
2. **Goal deadlocks and spin loops**: DSH's stock `update_goal` locks the model out once it calls `pause` (only a human can resume), notification turns after a restart grant no goal-editing authority, and a model blocked on an unavailable tool or kernel keeps spinning through continuation rounds.

`dsh-guard` ships two independent entries in one bundle (backed by the package root and `./goal-guard`): `output-guard` and `goal-guard`.

## Output guard (`output-guard`)

Once installed, `output-guard` inspects `llm/stream` for the main agent and all subagents while passing non-agent requests through untouched. When a check trips, it closes the upstream stream and marks the attempt failed. With `autoRetry` enabled, it appends a corrective notice tagged `output-guard` (with `dsh-guard` text) and retries that agent's step **at most once** per turn and step—without feeding the runaway text back. A second failure falls back to normal host error handling.

Four stream checks:

- **Repetition loops**: detects repeated cycles in reasoning and answer text (default: `8` consecutive repeats of a `4–160` char unit covering at least `64` chars within a `1000`-char normalized window). Whitespace and common Markdown emphasis are normalized; pure numbers and punctuation are ignored; **tool arguments are exempt** so ordinary code with repeated lines never trips the guard.
- **Excessive blank runs**: checks reasoning, text, and tool arguments (including JSON whitespace escapes) up to `maxBlankRun` (default `2000`).
- **Oversized tool arguments**: tracks total argument length per tool call independently (`maxToolArgsChars`, default `50000`). Split large file writes into a skeleton plus incremental edits instead of treating an aborted call as written.
- **Empty completions (`reasoningOnlyGuard`)**: rejects normal or token-limited finishes that carry neither answer text nor a usable tool call (a tool call truncated and dropped at the token cap does not count).

> [!NOTE]
> Output recovery confirms the stream resumed cleanly—not that the underlying task succeeded. If legitimate output hits a heuristic threshold, compare the intended payload against the active limits before tuning.

## Goal guard (`goal-guard`)

- **Scoped `update_goal` wrapper (`modelControl`)**: shadows `update_goal` on each agent's own tool layer. A model `pause` becomes a resumable `blocked` state (`model-paused`) so the UI shows why it stopped and the model can resume later; on root-session notification rounds lacking host goal authority, the wrapper calls the host goal service directly for `edit`, `complete`, `blocked`, and `resume`. Human-set `paused` states are left untouched, and subagents are excluded.
- **Wrap-up guidance (`wrapUpGuidance`)**: injects clear completion and pause rules when a goal tool is active, stopping the model from treating "waiting on a user or external step" as remaining work.
- **Continuation stall brake (`stallRounds`)**: counts consecutive auto-continuation rounds in `session/event` with zero successful tool calls. After `N` rounds (default `3`), it moves the active goal to `blocked` (`no-progress`) with the last tool error. Any successful tool call or user message resets the counter.

## Requirements and installation

- **Runtime**: Node.js `^22.19.0 || >=24.0.0`, pnpm.
- **Host services**: DSH providing `llm`, `agents`, `tools`, and `systemPrompt` (devDependencies target `0.2.2-rc.5`).

Keep the shared `tooling/` directory alongside this plugin when building:

```sh
cd dsh-guard
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-guard": "link:../../path/to/oh-my-harness/dsh-guard"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-guard"]
    }
  }
}
```

Install profile dependencies with DSH's pnpm and restart DSH. The bundle registers both `output-guard` and `goal-guard`; do not add duplicates.

## Configuration

All settings are volatile and take effect on the next request or step. Override either namespace in your profile patch or via the DSH settings UI:

```yaml
- id: output-guard
  config:
    enabled: true
    autoRetry: true
    maxBlankRun: 2000
    maxToolArgsChars: 50000
- id: goal-guard
  config:
    enabled: true
    modelControl: true
    wrapUpGuidance: true
    stallRounds: 3
```

**`output-guard` settings**

| Setting | Default | Purpose |
|---|---|---|
| `enabled` | `true` | Enable stream checks and corrective retry (`false` bypasses checks). |
| `reasoningOnlyGuard` | `true` | Reject finishes with no answer text and no usable tool call. |
| `autoRetry` | `true` | Retry a guarded failure at most once per agent, turn, and step. |
| `repeatCount` | `8` | Minimum consecutive repeats required to trip (`4–20`). |
| `minCycleChars` | `4` | Minimum normalized cycle length (`4–128`). |
| `maxCycleChars` | `160` | Maximum normalized cycle length (`16–512`). |
| `minRepeatedChars` | `64` | Minimum characters covered by the repeated span (`32–1024`). |
| `windowChars` | `1000` | Sliding normalized window inspected (`256–8192`). |
| `maxBlankRun` | `2000` | Maximum consecutive whitespace run (`500–100000`). |
| `maxToolArgsChars` | `50000` | Maximum argument characters per tool call (`5000–1000000`). |

**`goal-guard` settings**

| Setting | Default | Purpose |
|---|---|---|
| `enabled` | `true` | Master switch; off disables wrapping, guidance, and stall tracking together and resets the stall counter. |
| `modelControl` | `true` | Turn model `pause` into resumable `blocked` and fill in `edit`/`complete`/`blocked`/`resume` on unauthorized notification rounds. |
| `wrapUpGuidance` | `true` | Inject wrap-up rules into sessions that have `update_goal`. |
| `stallRounds` | `3` | Block an active goal after this many consecutive continuation rounds with no successful tool call (`0` disables). |

To remove an entry completely, override its `id` with `disabled: true`.

## Development and tests

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# Or all three:
pnpm run check
```

Unit tests exercise synthetic text/tool payloads, chunk fragmentation, cancellation, thresholds, the one-retry cap, goal wrapping, and stall counting. A real DSH Session test verifies that failed attempts stay out of compacted history while corrective notices are preserved.

## License

MIT. See [LICENSE](LICENSE).
