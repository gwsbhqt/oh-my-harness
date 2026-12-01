[中文](README.md) | English

# remote-host

[← oh-my-harness](../../README.en.md)

Execute commands, manage background jobs, copy and verify directory trees, capture remote screenshots, and forward a task-scoped HTTP proxy over system SSH on an explicitly selected destination. Missing remote tools or unreachable targets fail loudly instead of falling back to localhost.

## See it work

A read-only SSH execution whose receipt and digest were checked independently:

![Receipt of a read-only SSH operation with an independently checked digest](../../docs/assets/remote-host.png)

## Requirements and installation

macOS calling host with Python 3.10+ and system `ssh`. Unix destinations support the full command set (using pre-installed interpreters and tools); Windows SSH targets support explicit PowerShell payload execution only, with no desktop or browser automation.

- **Install CLI**: `uv tool install ./skills/remote-host` (the wheel bundles `_shared/agentkit`). Running from source requires the sibling `skills/_shared` directory and `scripts/remote-host` on `PATH`.
- **Agent discovery**: Expose this directory via the host's skill search path. Python kernels read [PYSKILL.md](PYSKILL.md) (`skills.remote_host`); CLI agents read [SKILL.md](SKILL.md).

```sh
remote-host hosts
remote-host -H example-target run 'uname -a'
```

```python
result = await skills.remote_host.run("uname -a", host="example-target", quiet=True)
```

`example-target` stands for an alias configured in your `~/.ssh/config` (`remote-host hosts` reads native SSH config and has no JSON mode).

## Execution modes and failure boundaries

- **Bounded runs vs managed jobs vs persistent shells**: Use `run` for bounded commands (payloads stream over `stdin` without local shell expansion). Use `job start/list/wait/follow/tail/kill` for long-running work so you hold a job ID and real exit status. Use `send` / `peek` / `reset` (requires remote `tmux`) only when shell state must persist across calls.
- **Transfers & verification**: `copy` stages and verifies file contents by default; `verify` and `manifest` compare trees or emit full manifests (`--quick` checks sizes only).
- **Unknown outcomes**: If a mutation times out or SSH drops (e.g., exit `255`), closing the local client does not prove remote work stopped. `Result.remote_unknown` and `Result.outcome` (`"unknown"` vs `"exited"`) expose this explicitly—inspect the destination or job before retrying.
- **Per-tool pins**: `use` persists default host/interpreter/cwd in `${XDG_STATE_HOME:-~/.local/state}/remote-host/pin.json`; each tool keeps its own machine selection.

## Proxy and configuration

- **LAN & reverse proxy**: Use `-P` / `run(proxy=True)` or `REMOTE_HOST_PROXY=host:port` when the remote host can reach your proxy directly. Across networks, `proxy-run` / `reverse_proxy()` opens a task-scoped SSH reverse tunnel bound strictly to remote loopback (requires remote `sh` and `lsof`, cleans up on exit, leaves SSH config untouched).
- **Network labels**: Optional diagnostic labels from `${XDG_CONFIG_HOME:-~/.config}/remote-host/networks.json` (e.g., `{"192.0.2.0/24": "example network"}`).

See [CLI reference](references/cli.md), [Python reference](references/python.md), [hosts and proxy](references/hosts-and-proxy.md), and [copy and verify](references/copy-verify.md). Payloads execute with the authenticated account's real permissions; this is not a sandbox.

## Tests and license

Run isolated unit tests from `skills/`:

```sh
uv run --project remote-host python -m unittest discover -s remote-host/tests -q
```

MIT. See [LICENSE](LICENSE).
