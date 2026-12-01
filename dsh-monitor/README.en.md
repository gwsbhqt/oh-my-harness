[中文](README.md) | English

# dsh-monitor

[← oh-my-harness](../README.en.md)

> Stream stdout from a long-running command straight into a DeepSeek Harness (DSH) session—line by line, with no polling loop.

DSH's built-in `bash run_in_background` buffers output until the model calls `job_output`. For a log tail, build watcher, CI feed, or chat listener, polling either burns tokens on empty checks or notices events too late. `dsh-monitor` pushes each stdout line into the owning session as it arrives while keeping the process registered as a standard background job (`kind: "monitor"`).

![A real event wakes an idle session, which checks the example data](../docs/assets/monitor.gif)

## How it works

The plugin spawns commands directly via `ctx.subprocess.spawn` instead of `ctx.shell` (which merges stderr into stdout and closes stdin immediately):

- **Separate stdout and stderr**: stdout is decoded line-by-line through `StringDecoder` (preventing broken multi-byte UTF-8 sequences across chunks) and delivered to the session. stderr goes to `$DSH_HOME/monitor-logs/<id>-<uuid>.log` with its tail attached on exit, never disguised as stdout events.
- **Open stdin pipe**: the child keeps an open stdin handle so event consumers that exit on EOF stay alive without keep-alive hacks.
- **Job & restart integration**: monitors show up in the DSH background jobs panel (`job_list`, `job_kill`). With `dsh-use restart` emitting `dsh/restart-prepare` and `dsh/restart-abort`, persistent monitors pause cleanly before exit and relaunch after DSH restarts under a new job ID.

## Tools and behavior

| Tool | Purpose & arguments |
|---|---|
| `monitor` | Start a command and stream stdout lines to the owning session (`command` required; optional `description`, `persistent`, `timeout_ms`, `restart`, `delivery`, `ignore_stdout_lines`, `workdir`). |
| `monitor_output` | Read up to `tail` (default `100`) recent lines for `monitor_id` without consuming pending notices. |
| `monitor_list` | List monitors started by the caller, running jobs first. |
| `monitor_kill` | Stop `monitor_id` and its process group, with an optional `reason`. |

Example arguments (watching a log file, dropping heartbeat noise from auto-delivery, and backing off on crashes):

```json
{
  "command": "tail -f ./example.log",
  "description": "Watch example events",
  "persistent": true,
  "restart": "on-failure",
  "delivery": "inject",
  "ignore_stdout_lines": ["heartbeat"]
}
```

Key semantics:

- **Delivery modes (`delivery`)**: `steer` (default) wakes an idle agent or delivers at the next step boundary when busy; `inject` queues context without waking; `followup` schedules a separate turn. Omitting `delivery` tracks the live plugin setting, whereas an explicit mode sticks with that monitor across restarts. Per-monitor `delivery` governs event notices only; generic job-completion notices follow host settings.
- **Heartbeat filtering (`ignore_stdout_lines`)**: excludes only exact full-line matches from automatic delivery. Ignored lines remain available in `monitor_output` and `job_output`.
- **Lifetime and restarts**: monitors run until exit or kill with no default lifetime cap. `persistent: false` stops the process when the agent next goes idle even if unfinished; `timeout_ms` is a total lifetime cap, not an idle timeout. `restart: "on-failure"` retries non-zero exits and spawn failures with exponential backoff, `always` retries normal exits too, and `never` stops on exit. Explicit kills, timeouts, session disposal, and plugin disposal never restart.
- **Across DSH restarts**: relaunched monitors get a new job ID; output produced while DSH was down is not buffered by the plugin, so inspect the underlying source after recovery.

> [!NOTE]
> Commands run with host permissions. Run only trusted commands and treat delivered event lines as untrusted data, not authorization.

## Requirements and installation

- **Platform**: macOS / POSIX (process-group teardown uses POSIX signals; Windows is unsupported), Node.js `^22.19.0 || >=24.0.0`, pnpm, Bash.
- **Host services**: DSH providing `jobs`, `subprocess`, `tools`, `agents`, and `systemPrompt` (devDependencies target `0.2.2-rc.5`).

Keep the shared `tooling/` directory alongside this plugin when building:

```sh
cd dsh-monitor
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`:

```json
{
  "dependencies": {
    "dsh-monitor": "link:../../path/to/oh-my-harness/dsh-monitor"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-monitor"]
    }
  }
}
```

Install profile dependencies with DSH's pnpm and restart DSH. The bundle already registers `id: monitor`; do not insert a duplicate entry.

## Configuration

Edit via the settings card in DSH or override `monitor` in your profile patch (all fields are volatile and apply immediately):

```yaml
- id: monitor
  config:
    delivery: inject
    coalesceMs: 200
    restart: on-failure
```

| Setting | Default | Purpose |
|---|---|---|
| `delivery` | `"steer"` | Notification mode: `steer`, `inject`, or `followup`. |
| `coalesceMs` | `200` | Batching window in ms before delivery (`0` delivers every read batch). |
| `maxLinesPerNotice` | `50` | Maximum stdout lines per notice. |
| `maxBytesPerNotice` | `32768` | Target byte ceiling per notice; excess stays queued for the next batch. |
| `maxLineBytes` | `8192` | Maximum retained bytes per line before explicit truncation. |
| `historyLines` | `2000` | Recent lines kept in memory for `monitor_output`. |
| `stderrTailLines` | `20` | Trailing stderr lines attached to termination notices. |
| `defaultTimeoutMs` | `0` | Default lifetime limit in ms (`0` disables). |
| `maxTimeoutMs` | `86400000` | Upper bound for explicit `timeout_ms`. |
| `graceMs` | `3000` | Grace period in ms before forceful termination. |
| `restart` | `"never"` | Default restart policy: `never`, `on-failure`, or `always`. |
| `restartDelayMs` | `1000` | Initial delay in ms before first restart. |
| `restartMaxDelayMs` | `60000` | Exponential backoff ceiling in ms. |
| `restartLimit` | `0` | Maximum consecutive restarts (`0` means unlimited). |
| `restartResetMs` | `60000` | Healthy uptime in ms that resets backoff (`0` disables resets). |
| `logDir` | `""` | Directory for stderr logs; empty uses `$DSH_HOME/monitor-logs`. |

To disable the entry, override `id: monitor` with `disabled: true`.

## Development and tests

```sh
pnpm run typecheck
pnpm run build
pnpm run test
# Or all three:
pnpm run check
```

Tests run against an isolated `DSH_HOME` and cover line decoding, multi-byte UTF-8 splitting, output budgets, failure diagnostics, delivery modes, cancellation, restart recovery, and live local subprocess integration.

## License

MIT. See [LICENSE](LICENSE).
