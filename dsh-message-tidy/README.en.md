[中文](README.md) | English

# dsh-message-tidy

[← oh-my-harness](../README.en.md)

Clean up host-injected notices before they hit the model: tag automatic plugin notices with their source, drop duplicate notices within a step, replace raw background command dumps with short job descriptions, and send small instruction-file edits as unified diffs.

In DeepSeek Harness, plugin notices arrive under the `user` role, and background job completions repeat the entire shell command verbatim:

```text
# Before: raw user-role message sent to the model
background job bash-4 (bash: ssh -o BatchMode=yes example-host 'echo ...' 2>&1) finished [status: completed, exit code: 0]

# After: explicit source frame + recorded job description
<system-reminder source="tool-jobs">
Automatic system notice (the user did not write this)

background job bash-4 (bash: Build sample preview) finished [status: completed, exit code: 0]
</system-reminder>
```

## How it works

The plugin wraps the outermost `agent/pre-step` hook (`prepend: true`) so it sees messages added by inner host plugins right before the model step runs. Original `source` metadata is preserved intact for host bookkeeping:

- **Notice labels (`noticeLabel`)**: Wraps the first text block of matching plugin notices (`source.form === 'notice'`) in `<system-reminder>`, explicitly stating the source and that the user did not write it. Already framed notices pass through untouched. This records provenance, not permission.
- **Per-step deduplication (`noticeDedupe`)**: Within one step, keeps only the first notice when multiple notices share identical role, full `source`, and full content. Repeated user or assistant turns are left alone; already-scheduled host wake-ups are not cancelled.
- **Job labels (`jobLabel`)**: Listens on `tools/result` and remembers `jobId -> description` per agent whenever a background or promoted `bash` call succeeds with a non-empty `description`. Subsequent completion notices and `source.summary` substitute that short purpose for the raw command. Jobs started before state was recorded keep their original labels.
- **Instruction diffs (`instructionsDiff`)**: Compares an updated instruction file against the last baseline actually committed to that agent's session (`user/message` / `turn/end`). Sends a unified diff only when both versions are complete and the change ratio stays within `maxDiffRatio`. Missing baselines, budget truncation, large edits, oversized matrices, or failed/cancelled uncommitted steps fall back to full text. Disabling the flag clears the cache immediately.

Host repeat-reminder exclusions remain governed by DSH host configuration.

## Requirements and installation

Requires a compatible DeepSeek Harness installation (tested against `0.2.2-rc.1` / `0.2.2-rc.5`), Node.js `^22.19.0 || >=24.0.0`, and pnpm. Building requires the shared `tooling/` directory beside this plugin.

Verify build and tests from the plugin directory:

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-message-tidy": "link:../../path/to/oh-my-harness/dsh-message-tidy"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-message-tidy"]
    }
  }
}
```

Install profile dependencies using DSH's supported pnpm, validate the profile, and restart DSH. The bundle's `cordis.patch.yml` registers `id: message-tidy`; do not add a duplicate `insert` entry.

## Configuration

All fields are `volatile` and take effect on subsequent steps via the DSH Web UI settings card or a profile override without restarting:

```yaml
- id: message-tidy
  config:
    noticeSources: ['*']
    noticeDedupe: true
    instructionsDiff: true
```

Set `disabled: true` on `id: message-tidy` to disable the plugin.

| Key | Schema default | Bundle value | Meaning |
| --- | --- | --- | --- |
| `noticeLabel` | `true` | `true` | Wrap matching plugin notices in `<system-reminder>` |
| `noticeSources` | `['*']` | `['repeat-tool-reminder', 'tool-jobs']` | `source.kind` list to label; `'*'` matches all plugin notices |
| `noticeDedupe` | `true` | `true` | Drop identical notices within the same step |
| `jobLabel` | `true` | `true` | Replace raw commands with recorded `description` in completion notices |
| `jobLabelMaxChars` | `120` | `120` | Max job label length (min `8`, truncated with ellipsis) |
| `instructionsDiff` | `true` | `true` | Send small instruction updates as diffs; disabling clears cache |
| `maxDiffRatio` | `0.5` | `0.5` | Max diff-to-full-text ratio (`0`–`1`) before falling back to full text |
| `contextLines` | `2` | `2` | Context lines kept around each diff hunk |

## Development and verification

```sh
pnpm run typecheck
pnpm run build
pnpm run test
pnpm run check   # runs all three
```

Tests cover source preservation, frozen message objects, exact per-step deduplication, job labeling (including parenthesized commands and appended output), committed-baseline instruction diffs, aborted turns, budget omissions, and optional pinned-instruction interoperability. `host-repeat.test.ts` inspects the desktop archive via `DSH_APP_ASAR` or the standard macOS app path and skips if absent.

If a DSH upgrade alters instruction message headings, unrecognized text passes through unchanged. Remove each feature once DSH provides equivalent behavior natively.

## License

MIT. See [LICENSE](LICENSE).
