# dsh-prompt-prefix

Pins workspace instructions, the skill catalog and the memory profile as system-prompt sections for the session. Cache reuse depends on the model service and the actual request prefix.

## What it does

- **DSH 0.2.2-rc.5** renders the system prompt after pre-step. A fresh session can place all three contributions at the end of its first system prompt.
- **DSH 0.2.3-alpha.3** captures system sections before pre-step. The first step of a fresh session delivers the original messages in full. Once they are committed, the next step appends the pinned sections as a system update. The originals remain in history. Resumes and forks recover existing content during assembly.
- A baseline already covered by the current assembly becomes a pointer. Matching catalog and profile messages are deduplicated. Changed workspace instructions and profiles pass through in full.
- A skill catalog change keeps the official update message in the step where it arrives. rc.5 also changes the pinned section that step. alpha.3 updates the section at the next assembly after the message commits.
- The `<available-memories>` path list inside the memory profile is unstable, so it is not put in the cached segment (models find memories with the OpenViking search tools).
- Pinned content is stored per session under `$DSH_HOME/plugins/prompt-prefix/sessions/<hashed session id>.json`; files not read for 30 days are cleaned at startup.

## Install

Point the profile `dependencies` `link:` here and add `dsh-prompt-prefix` to `dsh.profile.bundles`. The plugin ships its own patch layer inserting one `id: prompt-prefix`; do not add a second insert. No configuration.

## Dependencies and degradation

- Works with no external service dependency; the main benefit is pinning stable content to the end of the system prompt for cross-session cache reuse (a hit depends on the model service and an identical prefix).
- On rc.5, the optional `profileMessage(agent, { consume: true })` hook retrieves the profile when the memory plugin wraps this plugin. alpha.3 reads the committed profile message in either plugin order.

## Verify

`pnpm run check` runs type checking, the build and Cordis event regressions. Set `DSH_TEST_NODE_MODULES` to the `node_modules` directory of a DSH release when running the command to also exercise its system-prompt and session services for the first step, deduplication, catalog changes, resume and fork. The test uses temporary sessions and fictional content.

## Upgrade notes

Depends on host `agent/pre-step`, `system-prompt/assemble` details (workspace-instructions `source.baseline`, skill catalog `source.kind`, memory profile `source.kind`, fork inherited segment). Check these after a DSH or memory-plugin upgrade; if unrecognized it passes content through and never drops it.
