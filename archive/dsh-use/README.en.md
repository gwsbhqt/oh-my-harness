[中文](README.md) | English

# dsh-use

[← oh-my-harness](../README.en.md) · [Design essay: Controller and worker](../docs/design/controller-worker.en.md)

> Expose a running DeepSeek Harness (DSH) desktop instance over a private Unix socket so external agents can inspect sessions, dispatch bounded tasks with durable receipts, wait until work actually settles, answer questions, or route across SSH.

DSH's web server accepts only a one-time browser token injected at launch, and the `dsh` CLI starts a separate process—leaving external agents (Hermes, Claude Code, Codex, Antigravity) with no way to talk to the **live** instance. `dsh-use` runs inside DSH and exposes a local CLI, an async Python API (`skills.dsh_use`), and an MCP stdio server.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/controller-worker-dark.en.svg">
  <img alt="Controller dispatch, send receipt, worker execution, non-blocking wakeup, and independent verification flow" src="../docs/assets/controller-worker-light.en.svg">
</picture>

![Real session excerpt: lead dispatches, worker executes, lead verifies](../docs/assets/controller-worker.gif)

## Install

**macOS only** (app launch, restart, system notifications, and machine identification use macOS APIs; launching the desktop app over SSH requires an active graphical login). Requires Node.js `^22.19.0 || >=24.0.0`, pnpm, Python 3, and the DSH desktop app.

Keep the shared `tooling/` directory alongside this plugin when building:

```sh
cd dsh-use
pnpm install --frozen-lockfile
pnpm run check
```

Add the linked dependency and bundle to your DSH profile's `package.json`, and add `dsh-use/bin` to `PATH`:

```json
{
  "dependencies": {
    "dsh-use": "link:../../path/to/oh-my-harness/dsh-use"
  },
  "dsh": {
    "profile": {
      "bundles": ["dsh-use"]
    }
  }
}
```

Install profile dependencies with DSH's pnpm. Run `dsh-use doctor --json` before restarting DSH; code updates require a full DSH restart to clear Node's module cache.

For agents, expose `skills/dsh-use` (and optionally `skills/dsh-supervise`) in the agent's skill directory. Keep the full directory intact: it ships `SKILL.md` (CLI), `PYSKILL.md` (Python), references, and `src/dsh_use` (loaded as `skills.dsh_use`).

## Local use: inspect first, save receipts, wait until settled

Inspect read-only state first, dispatch bounded work with a completion notification, save the returned `sessionId` and `since` sequence, and wait for settled completion:

```sh
dsh-use health --json
dsh-use sessions --limit 3 --json
dsh-use pick fast --json
dsh-use new example-workspace --tier fast --json
dsh-use send WORKER_SESSION 'Revise the guide within scope and report checks run.' --notify LEAD_SESSION --json
dsh-use wait WORKER_SESSION --since RECEIPT_SEQ --settled --json
```

In a Python REPL with `skills.dsh_use` loaded (results preserve JSON, `exit_code`, `stdout`, and `stderr`; nonzero exits stay nonzero):

```python
await skills.dsh_use.health()
await skills.dsh_use.sessions(limit=3)
await skills.dsh_use.pick("fast")
```

Key semantics and exit codes:

- **Settled completion (`--settled`)**: waits until the turn ends, the session is idle with an empty queue, no background jobs owned by the session (including subagents) are running, no subagents are active, no goal will auto-continue, and that state holds continuously for 3 seconds.
- **Steering and interruption**: `send` queues for the next turn by default; `--now` injects into the active turn at the next step boundary (legacy `--steer`); `--interrupt` stops the current step first.
- **Cross-host Antigravity notices**: pass `--notify self` inside Antigravity (`ANTIGRAVITY_CONVERSATION_ID`) or `notify="agy:<conversation_id>"` so settled completion sends a minimal status notice back over `bridge.sock`.
- **Exit codes**: `0` success; `1` task failed/aborted or host error; `2` usage error, ambiguous session, or policy block; `10` waiting for user answer (`wait`/`chat`/`status`); `11` session idle with no new events since `--since`; `69` DSH not running or plugin unloaded; `124` wait timed out.

### Recovering from failed `new` / `send` / `chat` calls

A send receipt proves acceptance, not completion. When a send fails or the reply drops, inspect existing receipts and session history **before retrying `new` or resending**:

| What happened | Recovery fields | Next step |
|---|---|---|
| First message sent, delivery unknown | `send-unconfirmed` in `error.details`; exception during send in top-level `data` (both hold `sessionId`, `since`, `requestId`, `sent: null`) | Run `dsh-use receipt <sessionId> <requestId>` with both full IDs; once confirmed, run `wait --since <since>` |
| Session created, setup failed before send | Top-level `data` holds `created: true`, `sessionId`, `sent: false` | Run `dsh-use status <sessionId>` to inspect the existing session (first message not sent) |
| Host returned no usable session ID | Top-level `data` holds `created: null`, `sent: false` | Run `dsh-use sessions --include-blank` on the same host to check recent sessions |
| Existing-session `send` / `chat` threw before reply | Top-level `data` holds `sessionId`, `since`, `requestId`, `sent: null` (no `created`) | Check `receipt` to see if it entered the inbox or became a user message; `chat` does not auto-resend |

## Command surface

- **Lifecycle & checks**: `health`, `doctor`, `start`, `restart` (`--before`, `--detach`, `--notify`, `--kill`, `--quit-via`, `--install-app`), `upgrade`, `quit-check`, `restart-status`, `restart-watch`.
- **Sessions & dispatch**: `workspaces`, `sessions`, `status`, `read`, `last`, `receipt`, `new`, `send`, `chat`, `wait`, `wait-idle`, `answer`, `cancel`, `queue`, `cwd`, `goal`, `schedule`, `fork`, `archive`/`unarchive`, `rename`.
- **Models, quota & system**: `models`, `pick`, `model`, `quota`, `plugins`, `plugin install|remove|enable|disable`, `config`, `notify`, `notice`, `monitor`, `kill-jobs`, `web-url`, `open`, `tunnel close`, `api list|describe|call`.

Run `dsh-use help [command]` for full flags. Every command accepts `--json` (`{ok:true,status,data}` or `{ok:false,error:{code,message}}`).

## Configuration

Override `dsh-use` in your profile patch (`config` replaces the bundle's block in full, so keep both `machines` and `services` when customizing):

```yaml
- id: dsh-use
  config:
    machines: []
    services: []
    tiers:
      normal: [provider/main-model]
      fast: [provider/fast-model]
    quotaFromModelPrefix: []
    readOnly: false
```

| Setting | Default | Behavior |
|---|---|---|
| `readOnly` | `false` | Reject write commands (sends, session edits, plugin installs, config writes). |
| `denyNamespaces` | `[credentials, terminal, dynamicCordisRunner, account]` | Block these internal namespaces across all commands including `api call`. |
| `waitSliceMs` | `30000` | Max server wait slice (`1000–120000` ms); CLI polls across slices automatically. |
| `questionGraceMs` | `600000` | Grace window for `dsh-use answer` after all UI windows close (`0` disables, max `86400000` ms). |
| `tiers.normal` / `tiers.fast` | `[]` / `[]` | Ordered `provider/model` fallback lists when no optional tier/quota provider is installed. |
| `quotaFromModelPrefix` | `[]` | Provider names whose model ID prefix maps to the underlying quota source (e.g. `relay` maps `relay/vendor/model` to `vendor`). |
| `machines` | `[]` | Remote machine inventory for the settings page (`id`, `label`, `hostname`, unique `slot` `0–9`, optional `secondary`). |
| `services` | `[]` | Tunneled services on inventory machines (`id`, `label`, `port` `1–55526`, optional `on`, `check`, `open`, `actions`). |

Service command arguments expand `{base}`, `{port}`, `{localPort}`, and `{machine}` with fixed local tunnel ports at `port + 10000 + slot`; quoting supports bash, zsh, and fish. Without an optional quota integration, `quota` returns `quota-unavailable` and `pick` uses configured tier lists with a 10% reserve.

## Cross-machine routing

Remote routing requires OpenSSH aliases, noninteractive key auth, compatible `dsh-use` installs on both hosts, and the optional `agentkit/remote` package under `skills/_shared` (override with `DSH_USE_SHARED_ROOT`):

```sh
dsh-use -H alpha health --json
dsh-use hosts --json
dsh-use use alpha --json
dsh-use --local health --json
dsh-use use local --json
```

Without shared remote support, remote commands fail explicitly (never falling back to local execution). Cross-machine `send --notify self` records the remote receipt and watches completion on the originating machine; cross-machine `chat --notify self` is rejected before sending.

## MCP server (`dsh-use mcp`)

Point your MCP client at the absolute path to `bin/dsh-use` with argument `mcp` (local stdio only; ignores pinned remote targets). Designed for clients like Raycast with a narrow task-scoped toolset (no global restarts, plugin management, or arbitrary API writes):

- Discovery & read-only: `dsh_list_workspaces`, `dsh_list_sessions`, `dsh_read_session`, `dsh_attach_session`
- Idempotent task orchestration (requires `request_key`): `dsh_create_task`, `dsh_read_task`, `dsh_continue_task`, `dsh_answer_task`, `dsh_cancel_task`

See [the MCP client guide](skills/dsh-use/references/raycast.md) for tool contracts and failure recovery.

## Supervision (`dsh-supervise`)

The bundled [dsh-supervise skill](skills/dsh-supervise/SKILL.md) splits planning and acceptance (lead session) from execution (worker session). The lead writes a bounded brief with an independently achievable endpoint and pauses; `watchdog.py` supplements completion notices with stall, outage, recovery, and checker-error alerts (add `--host alpha` inside the watchdog command for remote workers):

```sh
dsh-use monitor LEAD_SESSION --cwd /path/to/project --label 'worker watchdog' --quiet \
  --command 'python3 -I /path/to/oh-my-harness/dsh-use/skills/dsh-supervise/scripts/watchdog.py --lead LEAD_SESSION --worker WORKER_SESSION'
```

Stop the returned monitor when supervision ends, and verify actual deliverables against the brief at acceptance.

## Security and boundaries

- The control server listens on `$DSH_HOME/dsh-use/dsh.sock` (`0700` dir, `0600` socket) with no TCP listener, trusting processes under the same OS user. `DSH_HOME`, `DSH_USE_SOCKET`, and `DSH_APP` only select local paths and app bundles.
- Settings-page tunnels bind to loopback only; opening `web-url` never leaks login tokens back to the settings UI.
- Logs record command names, timing, and outcomes without message bodies. Sending messages, changing config, cancelling work, and dispatching notifications remain subject to user authorization.

## Development and tests

```sh
pnpm run check
python3 -I skills/dsh-supervise/scripts/test_watchdog.py
```

Covers typechecking, build, Node tests, Python API tests, bash/zsh/fish quoting, and watchdog tests. See [AGENTS.md](AGENTS.md) for lifecycle invariants. Licensed under [MIT](LICENSE).
