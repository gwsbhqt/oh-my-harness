[中文](README.md) | English

# dsh-session-ui

[← oh-my-harness](../README.en.md)

Four DSH session-UI ergonomics upgrades combined into a single plugin (loader entry ID and settings namespace: `session-ui`). Each feature lives in its own child fiber and toggles independently via `volatile` settings without restarting.

## Modules

| Switch | Default | Behavior |
| --- | --- | --- |
| `hideFinished` | `true` | Filters "Background jobs" and "Subagents" in the session panel (`0.2.3-alpha.3`) or header menus (`0.2.2-rc.5`) to active items only, while keeping the current subagent, its ancestors, and non-empty team boards accessible |
| `pathMention` | `true` | Turns backticked paths in assistant replies that actually exist locally into clickable chips: left-click previews files or opens directories, right-click opens with an app, and dragging drops into the composer (subject to host connection permissions) |
| `runStatus` | `true` | Listens to public host events (`session/event`, `agent/status`, `session/disposed`, `agent/assistant-stream`) and hook timing to show the active step and elapsed duration above the composer, plus an expanded stats card below showing wait medians and Magpie output speed |
| `copySessionId` | `true` | Adds a "Copy session ID" button to `conversation.session.header.utilities`; on web appends `#machine` from `/api/session-ui.machine`, turning into a reference chip when pasted into `dsh-composer` |

Disabling any switch unmounts its child fiber, slots, routes, and listeners cleanly; re-enabling remounts them immediately.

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
    "dsh-session-ui": "link:../../path/to/oh-my-harness/dsh-session-ui"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-session-ui"]
    }
  }
}
```

The bundle ships `cordis.patch.yml` registering `id: session-ui`; do not add a duplicate `insert`. Override settings on an id-only profile patch row:

```yaml
- id: session-ui
  config:
    runStatus: false
```

| Key | Default | Meaning |
| --- | --- | --- |
| `hideFinished` | `true` | Show only running background jobs and subagents |
| `pathMention` | `true` | Make existing local paths clickable, right-click openable, and draggable |
| `runStatus` | `true` | Status line above composer and expanded stats card below |
| `copySessionId` | `true` | Header copy-session-ID button |
| `magpieBaseUrl` | `''` | Magpie gateway URL; when empty and `magpie` is on `PATH`, defaults to `http://127.0.0.1:3425` (remote gateways require `https`) |
| `magpieKeyRef` | `''` | Credential reference name for a remote gateway key (never the raw key); empty uses the local key in local mode |

When no local or remote Magpie is available, the card still displays DSH's own wait-inclusive speed and session statistics.

## Speed metrics

- **Magpie average output**: Computed across the gateway's unfiltered 60-request live Routing window for measurable replies belonging to the current session (total output tokens divided by total generation seconds; buffered replies display a `>=` lower bound or unmeasured).
- **Wait-inclusive speed**: Computed directly from DSH session history (step start to completed reply, including prep, queueing, and reasoning), showing the latest turn, session average since the last model switch, and median time-to-first-content even for older sessions outside the gateway window.

## Development and license

`pnpm run check` runs typechecks, host/client builds, and unit tests using synthetic fixtures.

MIT. See [LICENSE](LICENSE).
