[中文](README.md) | English

# dsh-session-tidy

[← oh-my-harness](../README.en.md)

Adds **Tidy this workspace** to the workspace `...` menu (`order: 250`, right above "Delete workspace") and exposes the `tidy_workspace_sessions` agent tool to batch-archive finished one-off/test sessions plus ungrouped orphan sessions via DSH's reversible `archiveSession` API.

Naive cleanup rules either leave finished work behind or misclassify active work waiting on review, while orphan sessions created in temporary probe directories have no bulk cleanup button in the UI.

## How it works

- **Silent background execution, reversible archiving**: Clicking runs in the background without blocking overlays and shows a completion toast ("Archived N" or "nothing to archive"). Nothing is deleted; archived sessions remain restorable from the Archive view.
- **Strict safety exclusions**: Live/open sessions, subagents, pinned sessions, already-archived sessions, and sessions belonging to other workspaces are never touched. Completely empty sessions (no title, no user messages, no assistant replies) are archived directly.
- **Completion-based classification**: Sends each candidate's title, creation timestamp, idle days, and **last assistant reply** (sending the first user message only when no assistant reply exists, so an initial task brief does not look "in progress") to Jev to score whether the task is over (done, delivered, abandoned, or closed). Scores `>= 0.38` are archived; any model failure or `15s` timeout keeps the session intact.
- **Keyless rule fallback**: When no key resolves for `apiKeyRef`, falls back to title-pattern rules plus `> 3` idle days. If a key is configured but the model endpoint fails, affected candidates are kept rather than falling back to rules.

## Installation and configuration

Requires a compatible DeepSeek Harness installation, Node.js `^22.19.0 || >=24.0.0`, and pnpm, keeping the shared `tooling/` directory alongside this plugin.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add to your profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-session-tidy": "link:../../path/to/oh-my-harness/dsh-session-tidy"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-session-tidy"]
    }
  }
}
```

The bundle ships `cordis.patch.yml` registering `id: session-tidy` (same settings namespace); do not add a duplicate `insert`.

All three settings are `volatile` and take effect immediately:

```yaml
- id: session-tidy
  config:
    apiKeyRef: EXAMPLE_API_KEY
    baseUrl: https://example.com/v1/systemone
    model: jev-latest
```

| Key | Default | Meaning |
| --- | --- | --- |
| `apiKeyRef` | `TYPESAFE_API_KEY` | Credential reference name resolved via `credentials.resolve` or env var (never the raw key) |
| `baseUrl` | `https://api.typesafe.ai/v1/systemone` | Full Jev endpoint URL (including `/systemone`) |
| `model` | `jev-latest` | Model identifier |

## Verification and upgrade notes

`pnpm run check` runs typechecks, host/client builds, and unit tests. Because the plugin uses host internals (`workspaceRegistry`, `sessionQuery`, `ctx.contextMenus`, `credentials.resolve`), re-run checks and verify in the live UI after DSH upgrades that live, pinned, current, and archived sessions remain untouched.

## License

MIT. See [LICENSE](LICENSE).
