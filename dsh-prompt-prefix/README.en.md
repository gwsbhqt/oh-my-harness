[中文](README.md) | English

# dsh-prompt-prefix

[← oh-my-harness](../README.en.md)

Pin workspace instructions (`AGENTS.md`), the skill catalog, and the memory profile to the end of the system prompt and persist that pin per session so stable prefixes stay cacheable across turns, resumes, and forks.

By default, DSH injects workspace instructions, the skill list, and the memory profile after the first user message, shifting or repeating blocks across mid-session updates, resumes, and forks and breaking provider prompt-cache prefixes.

## How it works

The plugin coordinates `system-prompt/assemble` and `agent/pre-step` across both DSH prompt-assembly models:

- **DSH `0.2.2-rc.5`** (assembles system prompt after pre-step): Captures the baseline on step 1 and appends `prefix:instructions`, `prefix:skills`, and `prefix:memory` at the end of the system prompt immediately, deduplicating or replacing user-turn injections in the same step.
- **DSH `0.2.3-alpha.3`** (finalizes system prompt before pre-step): Lets step 1 deliver the full original messages, records them once `session/event` commits them, and injects the pinned sections on the next assembly while leaving history intact. Resumes and forks reconstruct pins from stored files and inherited events.

Deduplication and filtering rules:

- Workspace instruction baselines already covered by the active assembly become a short pointer referencing the system prompt section. The original message is recorded in `PINNED_ORIGINALS` (a `WeakMap` shared with `dsh-message-tidy` for later diffing without attaching non-serializable keys). Modified instructions pass through in full.
- Unchanged skill catalogs and memory profiles are omitted. When the skill catalog changes, the official update message is kept in that step and the pinned section updates immediately (`rc.5`) or on the next assembly after commit (`alpha.3`).
- Volatile `<available-memories>` path listings are stripped before pinning so they do not churn the cached suffix (models query memories through OpenViking search tools).

Pins are stored atomically per session at `$DSH_HOME/plugins/prompt-prefix/sessions/<hashed-session-id>.json`. Reads touch `mtime`, and startup prunes files unread for 30 days.

## Installation

Requires a compatible DeepSeek Harness installation, Node.js `^22.19.0 || >=24.0.0`, and pnpm, keeping the shared `tooling/` directory alongside this plugin. No configuration options.

```sh
pnpm install --frozen-lockfile
pnpm run check
```

Add to your profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-prompt-prefix": "link:../../path/to/oh-my-harness/dsh-prompt-prefix"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-prompt-prefix"]
    }
  }
}
```

The bundle ships `cordis.patch.yml` registering `id: prompt-prefix`; do not add a duplicate `insert`.

## Verification and upgrade notes

Requires no external services; actual cache hits depend on the upstream provider and full request prefix. On `rc.5`, when the memory plugin wraps this plugin, it reads the profile via optional `openvikingMemory.profileMessage(agent, { consume: true })` with a 2-second timeout; `alpha.3` reads committed messages regardless of plugin ordering.

`pnpm run check` runs typechecking, build, and Cordis event regressions. Setting `DSH_TEST_NODE_MODULES` to a DSH release's `node_modules` additionally tests real system-prompt and session services for first-step pinning, deduplication, catalog updates, resume, and fork.

After upgrading DSH or the memory plugin, verify `source.baseline`, `source.kind`, and fork inherited segments. Unrecognized payloads pass through unchanged so instructions are never dropped.

## License

MIT. See [LICENSE](LICENSE).
